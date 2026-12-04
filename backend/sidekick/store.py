"""Persistence for analysis runs, evidence, personas, reactions and chat quota (connection-level helpers).

Every function runs inside the caller's transaction; the acting user is already set for RLS.
Single write path: the live/fixture pipeline and the personal import both use these functions.
"""
import hashlib
import json
import re
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from . import competitors as comp
from .roles import (BuyerContext, CohortInput, CompetitorRef, MarketResearchOutput, PersonaProfile, PersonaRef,
                    ReactionInput, ReactionOutput, VersionIn, leak_terms)

PHASE = "riset_simulasi"
STEP_RESEARCH, STEP_COHORT = "riset", "kohort"
_USAGE_NUM = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
              "tavily_credits",
              "prompt_tokens", "completion_tokens", "total_tokens", "prompt_cache_hit_tokens", "search_calls", "fetch_calls")


class Superseded(Exception):
    """The run is no longer the current one for its version; its late result is discarded."""


def version_in(v: dict) -> VersionIn:
    return VersionIn(version_id=str(v["id"]), name=v["name"], description=v["description"],
                     industry=v["industry"], price=str(v["price"]), currency=v["currency"], unit=v["unit"],
                     target=v["target"], region=v.get("region"))


SNAP_FIELDS = ("name", "description", "industry", "price", "currency", "unit", "target", "region")
RETEST_REASON = ("Isi versi diubah setelah hasil ini dibuat; hasil lama tidak memvalidasi isi sekarang. "
                 "Uji ulang agar berlaku.")


def run_version(run: dict, live: dict) -> dict:
    """The version as the run was started for it (its stored snapshot), not as it may have been edited since."""
    snap = run["input_snapshot"]
    return {**live, **{k: snap[k] for k in SNAP_FIELDS if k in snap}}


def stale_info(result_hash: str, version_hash: str) -> dict:
    stale = result_hash != version_hash
    return {"needs_retest": stale, "needs_retest_reason": RETEST_REASON if stale else None,
            "content_hash": result_hash}


def version_hash(conn, version_id) -> str:
    return conn.execute("SELECT content_hash FROM product_versions WHERE id=%s", (version_id,)).fetchone()["content_hash"]


def latest_run(conn, version_id) -> dict | None:
    """The current run; else the newest one (old evidence stays readable, flagged by `stale_info`)."""
    return conn.execute("SELECT * FROM analysis_runs WHERE version_id=%s ORDER BY is_current DESC, created_at DESC, id "
                        "LIMIT 1", (version_id,)).fetchone()


def cache_key(version_id: str, content_hash: str, mode: str, model: str | None, config_rev: str,
              persona_limit: int) -> str:
    # an edit changes the content hash, so the same version id with new content is a new analysis.
    raw = json.dumps([str(version_id), content_hash, PHASE, mode, model, config_rev, persona_limit])
    return hashlib.sha256(raw.encode()).hexdigest()


def lock_run(conn, run_id) -> dict:
    """Row-lock the run and refuse late writers: only the current run may write results."""
    r = conn.execute("SELECT * FROM analysis_runs WHERE id=%s FOR UPDATE", (run_id,)).fetchone()
    if not r or not r["is_current"]:
        raise Superseded()
    return r


def record_step(conn, run: dict, name: str, status: str, detail: str | None = None) -> None:
    steps = [s for s in run["steps"] if s["step"] != name]
    steps.append({"step": name, "status": status, "at": datetime.now(timezone.utc).isoformat(), "detail": detail})
    conn.execute("UPDATE analysis_runs SET steps=%s::jsonb, updated_at=now() WHERE id=%s",
                 (json.dumps(steps), run["id"]))
    run["steps"] = steps


def add_usage(conn, run: dict, usage: dict | None) -> None:
    """Sum only what providers actually reported; stays NULL when nothing was reported."""
    if not usage:
        return
    total = dict(run["usage"] or {})
    if isinstance(usage.get("model"), str) and usage["model"]:  # the model the provider actually reported
        conn.execute("UPDATE analysis_runs SET model=%s WHERE id=%s", (usage["model"], run["id"]))
        run["model"] = usage["model"]
    for k in _USAGE_NUM:
        if isinstance(usage.get(k), (int, float)):
            total[k] = total.get(k, 0) + usage[k]
    conn.execute("UPDATE analysis_runs SET usage=%s::jsonb WHERE id=%s", (json.dumps(total), run["id"]))
    run["usage"] = total


def mark_analysed(conn, version_id) -> None:
    conn.execute("UPDATE product_versions SET analysed_at=now() WHERE id=%s AND analysed_at IS NULL", (version_id,))


# ---- evidence and competitors ----------------------------------------------------------------
def store_offers(conn, run: dict, out: MarketResearchOutput, origin: str) -> None:
    for i, o in enumerate(out.offers):
        ev = conn.execute(
            "INSERT INTO evidence (business_id, product_id, version_id, run_id, origin, kind, source_ref, observed_at, "
            "snippet) VALUES (%s,%s,%s,%s,%s,'pesaing',%s,%s,%s) RETURNING id",
            (run["business_id"], run["product_id"], run["version_id"], run["id"], origin, o.url, o.accessed_at,
             o.snippet)).fetchone()["id"]
        conn.execute(
            "INSERT INTO competitor_offers (business_id, product_id, version_id, run_id, evidence_id, name, url, "
            "accessed_at, price, currency, size, unit, benefit, position) VALUES "
            "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (run["business_id"], run["product_id"], run["version_id"], run["id"], ev, o.name, o.url, o.accessed_at,
             o.price, o.currency, o.size, o.unit, o.benefit, i))


def store_competitors(conn, run: dict, out, origin: str) -> None:
    """F03-a cards: one evidence row per card (primary URL), claims with quote + Critic status kept on the card."""
    for i, c in enumerate(out.cards):
        sup = comp.supported(c.claims)
        first = next((x["quote"] for x in sup if x["field"] == "produk"), None)
        ev = conn.execute(
            "INSERT INTO evidence (business_id, product_id, version_id, run_id, origin, kind, source_ref, observed_at, "
            "snippet) VALUES (%s,%s,%s,%s,%s,'pesaing',%s,%s,%s) RETURNING id",
            (run["business_id"], run["product_id"], run["version_id"], run["id"], origin, c.url, c.checked_at,
             first)).fetchone()["id"]
        p = c.price or {}
        conn.execute(
            "INSERT INTO competitor_offers (business_id, product_id, version_id, run_id, evidence_id, name, url, "
            "accessed_at, price, currency, size, unit, benefit, position, business_name, product_name, kind, "
            "relevance_reason, location, region_match, note, urls, claims) VALUES "
            "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)",
            (run["business_id"], run["product_id"], run["version_id"], run["id"], ev, c.business_name, c.url,
             c.checked_at, p.get("amount"), p.get("currency") or "IDR", p.get("size"), p.get("unit"),
             next((x["text"] for x in sup if x["field"] == "fitur"), None), i, c.business_name, c.product_name,
             c.kind, c.relevance_reason, c.location, c.region_match, c.note, json.dumps(c.urls),
             json.dumps(c.claims, ensure_ascii=False)))


def set_research(conn, run: dict, info: dict) -> None:
    conn.execute("UPDATE analysis_runs SET research=%s::jsonb WHERE id=%s", (json.dumps(info, ensure_ascii=False), run["id"]))
    run["research"] = info


def competitors(conn, run_id) -> list[dict]:
    return conn.execute("SELECT * FROM competitor_offers WHERE run_id=%s ORDER BY position", (run_id,)).fetchall()


def competitor_refs(conn, run_id) -> list[CompetitorRef]:
    return [CompetitorRef(evidence_id=str(c["evidence_id"]), name=c["name"], url=c["url"],
                          price=None if c["price"] is None else str(c["price"]),
                          currency=c["currency"], size=None if c["size"] is None else str(c["size"]),
                          unit=c["unit"], benefit=c["benefit"], product_name=c["product_name"], kind=c["kind"],
                          claims=[{"field": x["field"], "quote": x["quote"]} for x in comp.supported(c["claims"])])
            for c in competitors(conn, run_id)]


VERIFICATION = {
    "diperiksa_sistem": "URL dari hasil pencarian; cuplikan dan harga dicocokkan sistem",
    "dicatat_pemilik": "tautan dicatat pemilik, belum diperiksa sistem",
    "data_demo": "Data Demo: contoh tetap, bukan pencarian",
}


def verification_of(mode: str) -> dict:
    code = {"live": "diperiksa_sistem", "personal": "dicatat_pemilik", "fixture": "data_demo"}[mode]
    return {"verification": code, "verification_label": VERIFICATION[code]}


def valid_evidence_ids(conn, run_id) -> set[str]:
    """Citable evidence = what THIS run produced (never another run's, hence never another mode's)."""
    return {str(r["id"]) for r in conn.execute("SELECT id FROM evidence WHERE run_id=%s", (run_id,))}


# ---- cohort and personas ---------------------------------------------------------------------
def personas_of(conn, product_id) -> list[dict]:
    return conn.execute("SELECT * FROM personas WHERE product_id=%s ORDER BY position", (product_id,)).fetchall()


def persona_origins(conn, product_id) -> set[str]:
    return {r["origin"] for r in conn.execute("SELECT DISTINCT origin FROM personas WHERE product_id=%s", (product_id,))}


def origin_clash(conn, product_id, origin: str) -> str | None:
    """Simulasi AI and Data Demo personas never share one cohort (so never one run's results)."""
    have = persona_origins(conn, product_id)
    if have and have != {origin}:
        return (f"Cohort produk ini berasal dari {' / '.join(sorted(have))}; hasil {origin} tidak dicampur "
                "ke dalamnya.")
    return None


def add_personas(conn, run: dict, profiles: list[PersonaProfile], origin: str, limit: int) -> int:
    """Insert at most what the persona limit still allows. The per-product lock plus the recount make two
    analyses (two versions, two workers) of one product produce ONE cohort. Returns how many were added."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("cohort:" + str(run["product_id"]),))
    profiles = profiles[:max(limit - len(personas_of(conn, run["product_id"])), 0)]
    if not profiles:
        return 0
    conn.execute("INSERT INTO cohorts (business_id, product_id) VALUES (%s,%s) ON CONFLICT (product_id) DO NOTHING",
                 (run["business_id"], run["product_id"]))
    cid = conn.execute("SELECT id FROM cohorts WHERE product_id=%s", (run["product_id"],)).fetchone()["id"]
    start = len(personas_of(conn, run["product_id"]))
    for i, p in enumerate(profiles):
        conn.execute("INSERT INTO personas (business_id, product_id, cohort_id, position, origin, profile) "
                     "VALUES (%s,%s,%s,%s,%s,%s::jsonb)",
                     (run["business_id"], run["product_id"], cid, start + i, origin,
                      p.model_dump_json(exclude_none=True)))
    return len(profiles)


def cohort_input(conn, run: dict, version: dict, limit: int) -> CohortInput | None:
    existing = personas_of(conn, run["product_id"])
    need = limit - len(existing)
    if need <= 0:
        return None
    return CohortInput(version=version_in(version), count=need,
                       buyer=BuyerContext(industry=version["industry"], target=version["target"],
                                          region=version.get("region")),
                       existing_labels=[p["profile"].get("label", "") for p in existing])


def scrub_profile(profile: dict, names: list[str]) -> dict:
    """Old personas may already hold product text: cut the "Konteks: {...}" block and every sentence naming any version
    of the product (also deleted ones). shortcut: sentence split on . ; ! ? newline, a paraphrase of the product stays."""
    terms = [t for n in names for t in leak_terms(n)]
    out = {}
    for k, v in profile.items():
        if isinstance(v, str):
            v = re.sub(r"Konteks:.*", "", v, flags=re.S | re.I)
            parts = re.split(r"(?<=[.;!?])\s+|\n+", v)
            v = " ".join(x for x in parts if x.strip() and not any(t in x.lower() for t in terms))
        out[k] = v
    return out


def persona_ref(conn, p: dict) -> PersonaRef:
    names = [r["name"] for r in conn.execute("SELECT name FROM product_versions WHERE product_id=%s", (p["product_id"],))]
    return PersonaRef(persona_id=str(p["id"]), profile=scrub_profile(p["profile"], names))


# ---- reactions -------------------------------------------------------------------------------
def reaction_input(conn, run: dict, version: dict, persona: dict) -> ReactionInput:
    return ReactionInput(version=version_in(version), persona=persona_ref(conn, persona),
                         competitors=competitor_refs(conn, run["id"]))


def save_reaction(conn, run: dict, persona: dict, origin: str, out: ReactionOutput | None = None,
                  error: str | None = None) -> None:
    status = "ok" if out else "gagal"
    vals = (status, out and out.attitude.value, out and out.reason, out and out.quote, out and out.assumption,
            [] if not out else [e for e in out.evidence_ids], error)
    conn.execute(
        "INSERT INTO persona_reactions (business_id, product_id, version_id, persona_id, run_id, origin, status, "
        "attitude, reason, quote, assumption, evidence_ids, failure_reason) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::uuid[],%s) "
        "ON CONFLICT (run_id, persona_id) DO UPDATE SET status=EXCLUDED.status, "  # retry of THIS run only
        "attitude=EXCLUDED.attitude, reason=EXCLUDED.reason, quote=EXCLUDED.quote, "
        "assumption=EXCLUDED.assumption, evidence_ids=EXCLUDED.evidence_ids, "
        "failure_reason=EXCLUDED.failure_reason, updated_at=now() WHERE persona_reactions.status <> 'ok'",
        (run["business_id"], run["product_id"], run["version_id"], persona["id"], run["id"], origin) + vals)
    record_step(conn, run, f"persona:{persona['id']}", status_step(status), error)


def status_step(reaction_status: str) -> str:
    return "selesai" if reaction_status == "ok" else "gagal"


def reactions_of(conn, run_id) -> list[dict]:
    return conn.execute(
        "SELECT r.*, p.position, p.profile FROM persona_reactions r JOIN personas p ON p.id=r.persona_id "
        "WHERE r.run_id=%s ORDER BY p.position", (run_id,)).fetchall()


def reaction_ok(conn, run_id, persona_id) -> dict | None:
    return conn.execute("SELECT * FROM persona_reactions WHERE run_id=%s AND persona_id=%s AND status='ok'",
                        (run_id, persona_id)).fetchone()


# ---- status ----------------------------------------------------------------------------------
def recompute(conn, run: dict, persona_limit: int, finished: bool = True) -> str:
    """Status derived from real stored steps only. `finished`=False keeps 'berjalan' while a worker is active."""
    done = {s["step"]: s for s in run["steps"]}
    pers = personas_of(conn, run["product_id"])
    cohort_ok = len(pers) >= persona_limit
    ok_ids = {str(r["persona_id"]) for r in conn.execute(
        "SELECT persona_id FROM persona_reactions WHERE run_id=%s AND status='ok'", (run["id"],))}
    research_ok = done.get(STEP_RESEARCH, {}).get("status") == "selesai"
    completed = research_ok + cohort_ok * 1 + len(ok_ids & {str(p["id"]) for p in pers})
    total = run["total_steps"]
    fails = [s["detail"] for s in run["steps"] if s["status"] == "gagal" and s.get("detail")]
    if completed >= total:
        status, reason = "selesai", None
    elif not finished:
        status, reason = "berjalan", None
    elif run["mode"] == "personal":  # waits for the owner's import; nothing "failed"
        status, reason = ("sebagian" if completed else "antre"), None
    elif completed == 0:
        status, reason = "gagal", (fails[0] if fails else "Analisis tidak menghasilkan langkah selesai.")
    else:
        status, reason = "sebagian", (fails[0] if fails else None)
    conn.execute("UPDATE analysis_runs SET status=%s, failure_reason=%s, updated_at=now(), finished_at=%s WHERE id=%s",
                 (status, reason, datetime.now(timezone.utc) if status in ("selesai", "sebagian", "gagal") else None,
                  run["id"]))
    run["status"], run["failure_reason"] = status, reason
    return status


def run_out(conn, run: dict, notice: str | None = None) -> dict:
    steps = run["steps"]
    return {
        "run_id": str(run["id"]), "business_id": str(run["business_id"]), "product_id": str(run["product_id"]),
        "version_id": str(run["version_id"]), "phase": run["phase"], "status": run["status"],
        "mode": run["mode"], "provider": run["provider"], "model": run["model"], "agent": run["agent"],
        "is_current": run["is_current"], "notice": notice, "failure_reason": run["failure_reason"],
        **stale_info(run["content_hash"], version_hash(conn, run["version_id"])),
        "input_snapshot": run["input_snapshot"],
        "completed_steps": sum(1 for s in steps if s["status"] == "selesai"),
        "total_steps": run["total_steps"], "steps": steps, "usage": run["usage"],
        "created_at": run["created_at"], "updated_at": run["updated_at"],
        "can_retry": run["mode"] != "personal" and run["status"] in ("sebagian", "gagal"),
        "retry_action": None if run["status"] not in ("sebagian", "gagal") else (
            "Impor hasil lewat sidekick.personal." if run["mode"] == "personal"
            else "Coba lagi: hanya langkah yang gagal diulang."),
    }


# ---- chat quota ------------------------------------------------------------------------------
def local_day(tz: str, now: datetime | None = None):
    z = ZoneInfo(tz)
    n = (now or datetime.now(timezone.utc)).astimezone(z)
    reset = datetime.combine(n.date() + timedelta(days=1), time.min, tzinfo=z)
    return n.date(), reset


def reserve_chat(conn, business_id, limit: int | None, tz: str, now: datetime | None = None):
    """Atomically take one unit BEFORE any model call. Returns (True, reset) or (False, reset).

    The conditional upsert is a single statement, so concurrent senders serialise on the row and
    can never push `used` past the limit.
    """
    day, reset = local_day(tz, now)
    if limit is None:
        return True, reset
    row = conn.execute(
        "INSERT INTO chat_usage (business_id, usage_date, used) SELECT %s::uuid,%s::date,1 WHERE %s::int > 0 "
        "ON CONFLICT (business_id, usage_date) DO UPDATE SET used = chat_usage.used + 1 "
        "WHERE chat_usage.used < %s::int RETURNING used", (business_id, day, limit, limit)).fetchone()
    return row is not None, reset


def release_chat(conn, business_id, tz: str, reserved_day=None) -> None:
    """Give the unit back when the provider call failed. Same local day as the reservation."""
    day = reserved_day or local_day(tz)[0]
    conn.execute("UPDATE chat_usage SET used = used - 1 WHERE business_id=%s AND usage_date=%s AND used > 0",
                 (business_id, day))


def get_conversation(conn, business_id, product_id, version_id, persona_id) -> dict:
    conn.execute("INSERT INTO conversations (business_id, product_id, version_id, mode, persona_id) "
                 "VALUES (%s,%s,%s,'persona',%s) ON CONFLICT (product_id, version_id, mode, persona_id) DO NOTHING",
                 (business_id, product_id, version_id, persona_id))
    return conn.execute("SELECT * FROM conversations WHERE product_id=%s AND version_id=%s AND mode='persona' "
                        "AND persona_id=%s", (product_id, version_id, persona_id)).fetchone()
