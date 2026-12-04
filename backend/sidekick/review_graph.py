"""LangGraph for T4a: Reporting drafts -> Critic checks (separate call, original sources) -> at most ONE
Reporting revision -> one re-check -> publish, or stop with one specific data question.

Model calls happen OUTSIDE transactions; each node then writes in a short transaction that first locks the
chain row (a chain closed meanwhile, e.g. as stale, drops the late result). A failed Critic call holds the
recommendation: nothing is published.
"""
import logging
from typing import TypedDict

from langgraph.graph import END, StateGraph

from . import review_core as rc
from . import store
from .db import tx
from .providers import Provider, ProviderError
from .review_roles import validate_critic, validate_reporting
from .roles import ContractError

log = logging.getLogger("sidekick.review")


class State(TypedDict, total=False):
    next: str


def _why(e: Exception) -> str:
    if isinstance(e, ContractError):
        return "Keluaran model tidak memenuhi kontrak dan ditolak: " + "; ".join(e.problems[:3])
    return e.reason if isinstance(e, ProviderError) else "Galat tak terduga."


class RecRunner:
    def __init__(self, pool, uid: str, rec_run_id: str, provider: Provider):
        self.pool, self.uid, self.rid, self.p = pool, uid, rec_run_id, provider

    def _ctx(self, conn):
        run = rc.lock_rec(conn, self.rid)
        return run, conn.execute("SELECT * FROM product_versions WHERE id=%s", (run["version_id"],)).fetchone()

    def _latest(self, conn):
        return conn.execute("SELECT * FROM recommendations WHERE rec_run_id=%s ORDER BY seq DESC LIMIT 1",
                            (self.rid,)).fetchone()

    def _write_report(self, call, make_input, seq: int) -> State:
        with tx(self.pool, self.uid) as c:
            run, v = self._ctx(c)
            inp = make_input(c, v, run)
        err, out, res = None, None, None
        try:
            res = call(inp)
            out = validate_reporting(res.data, str(run["version_id"]))
        except (ProviderError, ContractError) as e:
            err = _why(e)
        try:
            with tx(self.pool, self.uid) as c:
                run = rc.lock_rec(c, self.rid)
                rc.add_rec_usage(c, run, res.usage if res else None)
                if out is not None:
                    try:
                        rc.save_draft(c, run, out, seq)
                    except ContractError as e:  # invented, foreign or superseded refs: nothing is stored
                        err = _why(e)
                if err:
                    rc.set_run(c, run, "ditahan", ("Draf" if seq == 1 else "Revisi") + " tidak dapat diterima: " + err)
                    return {"next": "end"}
        except store.Superseded:
            return {"next": "end"}
        return {"next": "ok"}

    def draft(self, state: State) -> State:
        return self._write_report(self.p.report, rc.reporting_input, 1)

    def revise(self, state: State) -> State:
        def make(c, v, run):
            d = c.execute("SELECT * FROM recommendations WHERE rec_run_id=%s AND seq=1", (self.rid,)).fetchone()
            rv = c.execute("SELECT * FROM reviews WHERE rec_run_id=%s AND attempt=1", (self.rid,)).fetchone()
            return rc.revision_input(c, v, run, d, rv)
        return self._write_report(self.p.revise, make, 2)

    def critic(self, attempt: int):
        def node(state: State) -> State:
            with tx(self.pool, self.uid) as c:
                run, v = self._ctx(c)
                rec = self._latest(c)
                inp = rc.critic_input(c, v, run, rec, attempt)
            err, out, res = None, None, None
            try:
                res = self.p.critique(inp)
                out = validate_critic(res.data, str(run["version_id"]))
            except (ProviderError, ContractError) as e:
                err = _why(e)
            try:
                with tx(self.pool, self.uid) as c:
                    run = rc.lock_rec(c, self.rid)
                    nxt = rc.apply_review(c, run, rec, attempt, out, err, res.usage if res else None)
            except store.Superseded:
                return {"next": "end"}
            return {"next": nxt}
        return node

    def graph(self):
        g = StateGraph(State)
        for n, fn in (("draf", self.draft), ("kritik1", self.critic(1)), ("revisi", self.revise),
                      ("kritik2", self.critic(2))):
            g.add_node(n, fn)
        g.set_entry_point("draf")
        g.add_conditional_edges("draf", lambda s: "kritik1" if s["next"] == "ok" else END)
        g.add_conditional_edges("kritik1", lambda s: "revisi" if s["next"] == "revise" else END)
        g.add_conditional_edges("revisi", lambda s: "kritik2" if s["next"] == "ok" else END)
        g.add_edge("kritik2", END)
        return g.compile()

    def execute(self) -> None:
        try:
            self.graph().invoke({})
        except store.Superseded:
            pass
        except Exception:
            log.exception("recommendation run %s crashed", self.rid)
            try:  # never leave a chain stuck in 'berjalan'
                with tx(self.pool, self.uid) as c:
                    run = rc.lock_rec(c, self.rid)
                    rc.set_run(c, run, "gagal", "Galat tak terduga; mulai ulang untuk mencoba lagi.")
            except Exception:
                pass
