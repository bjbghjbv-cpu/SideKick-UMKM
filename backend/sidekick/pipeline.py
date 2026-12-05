"""LangGraph for this phase: research -> cohort -> simulation -> finalize.

Each node reads its inputs from the DB, calls the provider OUTSIDE any transaction, validates the answer
against sidekick.roles, then writes in a short transaction that first locks the run row. A run that is
no longer current raises Superseded and its late result is dropped. Steps already stored are skipped,
so re-running (retry) repeats only what failed.
"""
import logging
import time
from typing import TypedDict

from langgraph.graph import END, StateGraph

from . import competitors, store
from .db import tx
from .providers import Provider, ProviderError
from .roles import (ContractError, MarketResearchInput, leak_terms, validate_cohort, validate_reaction,
                    validate_research)


log = logging.getLogger("sidekick.pipeline")

RUN_DEADLINE_S = 240  # below the 300 s Vercel limit: stop between steps and fail cleanly, never get killed mid-write
DEADLINE_MSG = ("Analisis melewati batas waktu server dan dihentikan sebelum selesai. Hasil yang sudah selesai tetap "
                "tersimpan; coba lagi agar hanya langkah yang belum selesai diulang.")


class State(TypedDict, total=False):
    stop: bool


def _fail_reason(e: Exception) -> str:
    if isinstance(e, ContractError):
        return "Keluaran model tidak memenuhi kontrak dan ditolak: " + "; ".join(e.problems[:3])
    return e.reason if isinstance(e, ProviderError) else "Galat tak terduga pada langkah ini."


class Runner:
    def __init__(self, pool, uid: str, run_id: str, provider: Provider, max_offers: int = 8):
        self.pool, self.uid, self.run_id, self.p, self.max_offers = pool, uid, run_id, provider, max_offers
        self.t0 = time.monotonic()

    def _over(self) -> bool:
        return time.monotonic() - self.t0 >= RUN_DEADLINE_S

    def _deadline(self) -> None:
        """Record the stop; status is derived from the real stored steps (partial is never 'selesai')."""
        try:
            with tx(self.pool, self.uid) as c:
                run = store.lock_run(c, self.run_id)
                store.record_step(c, run, "sistem", "gagal", DEADLINE_MSG)
                lim = c.execute("SELECT persona_limit FROM entitlements WHERE business_id=%s",
                                (run["business_id"],)).fetchone()["persona_limit"]
                store.recompute(c, run, lim)
        except store.Superseded:
            pass

    # -- loading -----------------------------------------------------------------------------
    def _ctx(self, conn):
        run = conn.execute("SELECT * FROM analysis_runs WHERE id=%s", (self.run_id,)).fetchone()
        # the run's own snapshot: an edit made while it works never changes what this run's agents are told
        v = store.run_version(run, conn.execute("SELECT * FROM product_versions WHERE id=%s", (run["version_id"],)).fetchone())
        lim = conn.execute("SELECT persona_limit FROM entitlements WHERE business_id=%s",
                           (run["business_id"],)).fetchone()["persona_limit"]
        return run, v, lim

    def _done(self, run, step):
        return any(s["step"] == step and s["status"] == "selesai" for s in run["steps"])

    # -- nodes -------------------------------------------------------------------------------
    def research(self, state: State) -> State:
        with tx(self.pool, self.uid) as c:
            run, v, _ = self._ctx(c)
            if run["is_current"] is False:
                return {"stop": True}
            if self._done(run, store.STEP_RESEARCH):
                return {}
            scope = (run["research"] or {}).get("scope") or "area"  # "wide" after the owner asked to widen the area
            inp = MarketResearchInput(version=store.version_in(v), max_offers=self.max_offers, scope=scope)
        err, out, res = None, None, None
        try:
            res = self.p.research(inp)
            if res.meta is not None:  # F03-a: page-verified cards; the failure kind travels in meta
                out = competitors.verify(res.data, res.sources or {}, inp.version, res.meta)
            else:
                out = validate_research(res.data, self.max_offers, res.allowed_urls, sources=res.sources)
        except (ProviderError, ContractError) as e:
            err = _fail_reason(e)
        try:
            with tx(self.pool, self.uid) as c:
                run = store.lock_run(c, self.run_id)
                store.add_usage(c, run, res.usage if res else None)
                if self._done(run, store.STEP_RESEARCH):  # another worker (stale resume) finished it first
                    return {}
                if out is None:
                    if res is not None and res.meta is not None:
                        store.set_research(c, run, {"status": "extract_failed", "message": err, "scope": inp.scope,
                                                    "queries": res.meta.get("queries", [])})
                    store.record_step(c, run, store.STEP_RESEARCH, "gagal", err)
                elif isinstance(out, competitors.Outcome):
                    store.store_competitors(c, run, out, self.p.competitor_origin)
                    store.set_research(c, run, {"status": out.status, "message": out.message,
                                                "suggestion": out.suggestion, "queries": out.queries,
                                                "rejected": out.rejected, "critic": out.critic, "notes": out.notes,
                                                "search": out.search, "diag": out.diag, "scope": inp.scope})
                    failed = out.status in ("search_failed", "fetch_failed")  # retryable: persona steps stay as they are
                    store.record_step(c, run, store.STEP_RESEARCH, "gagal" if failed else "selesai",
                                      " ".join(x for x in (out.message, *out.notes[:2]) if x) or None)
                else:
                    store.store_offers(c, run, out, self.p.competitor_origin)
                    # no comparable source is a finished research with a stated limitation, not a failure
                    detail = " ".join(x for x in (out.unavailable_reason or out.limitations,
                                                  out.rejected and "Ditolak: " + "; ".join(out.rejected)) if x)
                    store.record_step(c, run, store.STEP_RESEARCH, "selesai", detail or None)
        except store.Superseded:
            return {"stop": True}
        return {}

    def cohort(self, state: State) -> State:
        with tx(self.pool, self.uid) as c:
            run, v, lim = self._ctx(c)
            if not run["is_current"]:
                return {"stop": True}
            clash = store.origin_clash(c, run["product_id"], self.p.persona_origin)
            if clash:  # defence in depth: the API already refuses to start such a run
                run = store.lock_run(c, self.run_id)
                store.record_step(c, run, store.STEP_COHORT, "gagal", clash)
                store.recompute(c, run, lim)
                return {"stop": True}
            inp = store.cohort_input(c, run, v, lim)
            terms = leak_terms(v["name"])
            if inp is None:
                if not self._done(run, store.STEP_COHORT):
                    run = store.lock_run(c, self.run_id)
                    store.record_step(c, run, store.STEP_COHORT, "selesai")
                return {}
        err, out, res = None, None, None
        try:
            res = self.p.form_cohort(inp)
            out = validate_cohort(res.data, inp.count, terms)
        except (ProviderError, ContractError) as e:
            err = _fail_reason(e)
        try:
            with tx(self.pool, self.uid) as c:
                run = store.lock_run(c, self.run_id)
                store.add_usage(c, run, res.usage if res else None)
                if self._done(run, store.STEP_COHORT):
                    return {}
                if out is None:
                    store.record_step(c, run, store.STEP_COHORT, "gagal", err)
                else:
                    lim = c.execute("SELECT persona_limit FROM entitlements WHERE business_id=%s",
                                    (run["business_id"],)).fetchone()["persona_limit"]
                    store.add_personas(c, run, out.personas, self.p.persona_origin, lim)  # locked + recounted
                    store.record_step(c, run, store.STEP_COHORT, "selesai")
        except store.Superseded:
            return {"stop": True}
        return {}

    def react_one(self, persona_id: str) -> bool:
        """One persona, one call. Returns False if superseded. Other personas are never touched."""
        with tx(self.pool, self.uid) as c:
            run, v, _ = self._ctx(c)
            if not run["is_current"]:
                return False
            persona = c.execute("SELECT * FROM personas WHERE id=%s AND product_id=%s",
                                (persona_id, run["product_id"])).fetchone()
            inp = store.reaction_input(c, run, v, persona)
            cohort_ids = {str(p["id"]) for p in store.personas_of(c, run["product_id"])}
            valid_ev = store.valid_evidence_ids(c, run["id"])
        err, out, res = None, None, None
        try:
            res = self.p.react(inp)
            out = validate_reaction(res.data, expected_persona=persona_id, cohort_ids=cohort_ids,
                                    valid_evidence=valid_ev)
        except (ProviderError, ContractError) as e:
            err = _fail_reason(e)
        try:
            with tx(self.pool, self.uid) as c:
                run = store.lock_run(c, self.run_id)
                store.add_usage(c, run, res.usage if res else None)
                store.save_reaction(c, run, persona, self.p.persona_origin, out, err)
        except store.Superseded:
            return False
        return True

    def simulate(self, state: State) -> State:
        with tx(self.pool, self.uid) as c:
            run, _, _ = self._ctx(c)
            if not run["is_current"]:
                return {"stop": True}
            ok = {str(r["persona_id"]) for r in c.execute(
                "SELECT persona_id FROM persona_reactions WHERE version_id=%s AND run_id=%s AND status='ok'",
                (run["version_id"], run["id"]))}
            todo = [str(p["id"]) for p in store.personas_of(c, run["product_id"]) if str(p["id"]) not in ok]
        for pid in todo:
            if self._over():
                self._deadline()
                return {"stop": True}
            if not self.react_one(pid):
                return {"stop": True}
        return {}

    def finalize(self, state: State) -> State:
        try:
            with tx(self.pool, self.uid) as c:
                run = store.lock_run(c, self.run_id)
                lim = c.execute("SELECT persona_limit FROM entitlements WHERE business_id=%s",
                                (run["business_id"],)).fetchone()["persona_limit"]
                store.recompute(c, run, lim)
        except store.Superseded:
            pass
        return {}

    def _stop_on_deadline(self) -> bool:
        if not self._over():
            return False
        self._deadline()
        return True

    # -- graph -------------------------------------------------------------------------------
    def graph(self):
        g = StateGraph(State)
        for name, fn in (("riset", self.research), ("kohort", self.cohort), ("simulasi", self.simulate),
                         ("selesai", self.finalize)):
            g.add_node(name, fn)
        g.set_entry_point("riset")
        for a, b in (("riset", "kohort"), ("kohort", "simulasi"), ("simulasi", "selesai")):
            g.add_conditional_edges(a, lambda s, b=b: END if s.get("stop") or self._stop_on_deadline() else b)
        g.add_edge("selesai", END)
        return g.compile()

    def execute(self) -> None:
        try:
            self.graph().invoke({})
        except Exception:
            log.exception("analysis run %s crashed", self.run_id)
            self.execute_failed()

    def execute_failed(self) -> None:  # never leave a run stuck in 'berjalan'
        try:
            with tx(self.pool, self.uid) as c:
                run = store.lock_run(c, self.run_id)
                store.record_step(c, run, "sistem", "gagal", "Galat tak terduga; coba lagi.")
                lim = c.execute("SELECT persona_limit FROM entitlements WHERE business_id=%s",
                                (run["business_id"],)).fetchone()["persona_limit"]
                store.recompute(c, run, lim)
        except Exception:
            pass

    def retry_persona(self, persona_id: str) -> None:
        try:
            if self.react_one(persona_id):
                self.finalize({})
        except Exception:
            self.execute_failed()
