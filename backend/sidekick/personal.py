"""Personal test mode: the owner runs a role in an interactive Claude Code session, by hand.

  uv run python -m sidekick.personal list
  uv run python -m sidekick.personal export <version_id> <research|cohort|reaction|interview>
         [--persona ID] [--message TEXT] [--scenario ID | --plan ID] [--out FILE]
  uv run python -m sidekick.personal import <version_id> <role> --file output.json [--persona ID] [--message TEXT]

`export` prints the structured role input. `import` validates the output against the SAME contract the
live provider uses and stores it on the same personal run: persona content is Simulasi AI; competitor
items are Data Aktual only because the contract demands a URL and access date. Nothing here reads any
Claude login, cookie or token, and nothing calls a network service.
"""
import argparse
import json
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from . import ops_review, refs
from . import review_core as rc
from . import feedback as fb
from . import store
from .config import CONFIG_REV
from .review_roles import validate_critic, validate_reporting
from .roles import (ContractError, MarketResearchInput, leak_terms, validate_cohort, validate_interview, validate_reaction,
                    validate_research)

ROLES = ("research", "cohort", "reaction", "interview", "reporting", "critic", "feedback")
ORIGIN = "Simulasi AI"


class PersonalError(Exception):
    pass


def _version(conn, version_id):
    v = conn.execute("SELECT * FROM product_versions WHERE id=%s", (version_id,)).fetchone()
    if not v:
        raise PersonalError("Versi tidak ditemukan di workspace lokal.")
    return v


def _run(conn, v) -> dict:
    """The version's personal run; create one only when no other run holds the version."""
    clash = store.origin_clash(conn, v["product_id"], ORIGIN)
    if clash:
        raise PersonalError(clash + " Mode tidak dicampur.")
    cur = conn.execute("SELECT * FROM analysis_runs WHERE version_id=%s AND is_current", (v["id"],)).fetchone()
    if cur and cur["mode"] == "personal":
        return cur
    if cur and cur["status"] != "gagal":
        raise PersonalError(f"Versi ini sudah dianalisis dengan mode {cur['mode']}; mode tidak dicampur.")
    lim = conn.execute("SELECT persona_limit FROM entitlements WHERE business_id=%s",
                       (v["business_id"],)).fetchone()["persona_limit"]
    if cur:
        conn.execute("UPDATE analysis_runs SET is_current=false WHERE id=%s", (cur["id"],))
    run = conn.execute(
        "INSERT INTO analysis_runs (business_id, product_id, version_id, phase, cache_key, status, mode, provider, "
        "config_rev, total_steps, created_by) VALUES (%s,%s,%s,%s,%s,'antre','personal','claude-code-pribadi',%s,%s,%s) "
        "RETURNING *", (v["business_id"], v["product_id"], v["id"], store.PHASE,
                        store.cache_key(str(v["id"]), v["content_hash"], "personal", None, CONFIG_REV, lim), CONFIG_REV, 2 + lim,
                        v["created_by"])).fetchone()
    store.mark_analysed(conn, v["id"])
    return run


def _limit(conn, v):
    return conn.execute("SELECT persona_limit FROM entitlements WHERE business_id=%s",
                        (v["business_id"],)).fetchone()["persona_limit"]


def _persona(conn, v, persona_id):
    if not persona_id:
        raise PersonalError("--persona wajib untuk peran ini.")
    p = conn.execute("SELECT * FROM personas WHERE id=%s AND product_id=%s", (persona_id, v["product_id"])).fetchone()
    if not p:
        raise PersonalError("Persona bukan bagian dari cohort produk ini.")
    return p


# ---- T4a roles: reporting and critic (same contracts, same storage and checks as live/fixture) --------
def _rec_run(conn, v, create: bool, scenario: str | None = None, plan: str | None = None) -> dict:
    """The version's personal chain, or that of one stored scenario/plan (T6a-4) when `scenario`/`plan` is given."""
    rc.close_stale(conn, v["id"])
    sub = None
    if scenario or plan:
        kind, sid = ("skenario", scenario) if scenario else ("rencana", plan)
        g = refs.resolve(conn, str(v["business_id"]), kind, sid)
        if not g or g["product_id"] != str(v["product_id"]) or g["version_id"] != str(v["id"]):
            raise PersonalError("Skenario/rencana tidak ditemukan pada versi ini.")
        if not g["current"]:
            raise PersonalError("Skenario/rencana ini sudah digantikan; tafsirkan yang terbaru.")
        sub = (kind, g)
    col = {"skenario": {"scenario_id": scenario}, "rencana": {"plan_id": plan}}[sub[0]] if sub else {}
    act = rc.active_run(conn, v["id"], **col)
    if act and act["mode"] != "personal":
        raise PersonalError("Ada rekomendasi lewat API yang sedang berjalan untuk versi ini.")
    if act:
        return act
    if not create:
        raise PersonalError("Belum ada rekomendasi pribadi aktif; ekspor peran reporting dahulu.")
    if sub:
        q = ops_review.insufficient(sub[0], sub[1]["raw"])
        if q:
            raise PersonalError("Bukti belum cukup untuk ditafsirkan. " + q)
        return rc.create_run(conn, v, mode="personal", provider="claude-code-pribadi", model=None, question=None,
                             uid=v["created_by"], status="menunggu_pemilik", **col)
    arun = rc.current_run(conn, v["id"])
    if not arun or arun["status"] not in ("selesai", "sebagian"):
        if not rc.actual_evidence(conn, v):
            raise PersonalError("Selesaikan analisis persona dan pesaing untuk versi ini terlebih dahulu.")
        arun = None
    rc.make_calculations(conn, v, arun)
    return rc.create_run(conn, v, mode="personal", provider="claude-code-pribadi", model=None, question=None,
                         uid=v["created_by"], status="menunggu_pemilik")


def _chain(conn, run):
    recs = conn.execute("SELECT * FROM recommendations WHERE rec_run_id=%s ORDER BY seq", (run["id"],)).fetchall()
    revs = {r["recommendation_id"]: r for r in conn.execute("SELECT * FROM reviews WHERE rec_run_id=%s", (run["id"],))}
    return recs, revs


def _reporting_step(conn, v, run):
    """(seq, kind): 1 draft, 2 the single revision, or an error naming what is waiting."""
    recs, revs = _chain(conn, run)
    if not recs:
        return 1
    last = recs[-1]
    if last["seq"] == 1 and last["id"] in revs and revs[last["id"]]["verdict"] == "Turunkan keyakinan":
        return 2
    raise PersonalError("Tidak ada langkah reporting yang menunggu" + ("; jalankan peran critic." if last["id"] not in revs else "."))


def _critic_target(conn, run):
    recs, revs = _chain(conn, run)
    pend = [r for r in recs if r["stage"] in ("draf", "revisi") and r["id"] not in revs]
    if not pend:
        raise PersonalError("Tidak ada draf yang menunggu pemeriksaan critic.")
    return pend[-1]


def export_review_role(conn, v, role: str, scenario=None, plan=None) -> dict:
    run = _rec_run(conn, v, role == "reporting", scenario, plan)
    if role == "reporting":
        if _reporting_step(conn, v, run) == 1:
            return rc.reporting_input(conn, v, run).model_dump(mode="json")
        recs, revs = _chain(conn, run)
        return rc.revision_input(conn, v, run, recs[0], revs[recs[0]["id"]]).model_dump(mode="json")
    rec = _critic_target(conn, run)
    return rc.critic_input(conn, v, run, rec, 1 if rec["seq"] == 1 else 2).model_dump(mode="json")


def import_review_role(conn, v, role: str, raw, scenario=None, plan=None) -> dict:
    run = _rec_run(conn, v, role == "reporting", scenario, plan)
    run = rc.lock_rec(conn, run["id"])
    if role == "reporting":
        seq = _reporting_step(conn, v, run)
        rc.save_draft(conn, run, validate_reporting(raw), seq)  # invented/foreign refs: ContractError, nothing stored
    else:
        rec = _critic_target(conn, run)
        rc.apply_review(conn, run, rec, 1 if rec["seq"] == 1 else 2, validate_critic(raw))
    cur = conn.execute("SELECT status, data_question, hold_reason FROM recommendation_runs WHERE id=%s", (run["id"],)).fetchone()
    return {"rec_run_id": str(run["id"]), "status": cur["status"], "mode": "personal", "role": role,
            "data_question": cur["data_question"], "hold_reason": cur["hold_reason"]}


def export_input(conn, version_id: str, role: str, persona_id: str | None = None, message: str | None = None,
                 scenario: str | None = None, plan: str | None = None) -> dict:
    v = _version(conn, version_id)
    if role == "feedback":
        inp = fb.build_input(conn, v)
        if inp is None:
            raise PersonalError("Tidak ada ulasan yang menunggu analisis.")
        return inp.model_dump(mode="json")
    if role in ("reporting", "critic"):
        return export_review_role(conn, v, role, scenario, plan)
    run = _run(conn, v)
    if role == "research":
        return MarketResearchInput(version=store.version_in(v)).model_dump()
    if role == "cohort":
        inp = store.cohort_input(conn, run, v, _limit(conn, v))
        if inp is None:
            raise PersonalError("Cohort sudah lengkap.")
        return inp.model_dump(exclude={"version"})
    p = _persona(conn, v, persona_id)
    if role == "reaction":
        return store.reaction_input(conn, run, v, p).model_dump()
    if role == "interview":
        from .roles import ChatTurn, InterviewInput
        rx = store.reaction_ok(conn, run["id"], p["id"])
        if not rx:
            raise PersonalError("Tanggapan awal persona belum ada; impor peran reaction dahulu.")
        if not message:
            raise PersonalError("--message wajib untuk interview.")
        conv = conn.execute("SELECT id FROM conversations WHERE product_id=%s AND version_id=%s AND mode='persona' "
                            "AND persona_id=%s", (v["product_id"], v["id"], p["id"])).fetchone()
        hist = [] if not conv else [ChatTurn(role=m["role"], content=m["content"]) for m in conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id=%s ORDER BY seq", (conv["id"],))]
        return InterviewInput(version=store.version_in(v), persona=store.persona_ref(conn, p),
                              initial_reaction={"attitude": rx["attitude"], "reason": rx["reason"], "quote": rx["quote"]},
                              competitors=store.competitor_refs(conn, run["id"]), history=hist,
                              message=message).model_dump()
    raise PersonalError("Peran tidak dikenal.")


def import_output(conn, version_id: str, role: str, raw, persona_id: str | None = None,
                  message: str | None = None, scenario: str | None = None, plan: str | None = None) -> dict:
    """Validate, then store on the personal run. Raises ContractError (nothing stored) on invalid output."""
    v = _version(conn, version_id)
    if role == "feedback":
        inp = fb.build_input(conn, v)
        if inp is None:
            raise PersonalError("Tidak ada ulasan yang menunggu analisis.")
        out = fb.validate_feedback(raw, {r["review_id"] for r in inp.reviews}, {h["hypothesis_id"] for h in inp.hypotheses})
        done = fb.apply(conn, v, out, mode="personal", provider="claude-code-pribadi", model=None, usage=None, uid=v["created_by"])
        return {**done, "mode": "personal", "role": role}
    if role in ("reporting", "critic"):
        return import_review_role(conn, v, role, raw, scenario, plan)
    run = _run(conn, v)
    run = conn.execute("SELECT * FROM analysis_runs WHERE id=%s FOR UPDATE", (run["id"],)).fetchone()
    lim = _limit(conn, v)
    if role == "research":
        if any(s["step"] == store.STEP_RESEARCH and s["status"] == "selesai" for s in run["steps"]):
            raise PersonalError("Riset sudah diimpor untuk versi ini.")
        out = validate_research(raw, require_snippet=True)  # the link is the owner's; the snippet makes it checkable
        store.store_offers(conn, run, out, "Data Aktual")  # URL + access date are enforced by the contract
        store.record_step(conn, run, store.STEP_RESEARCH, "selesai", out.unavailable_reason or out.limitations)
    elif role == "cohort":
        inp = store.cohort_input(conn, run, v, lim)
        if inp is None:
            raise PersonalError("Cohort sudah lengkap.")
        out = validate_cohort(raw, inp.count, leak_terms(v["name"]))
        store.add_personas(conn, run, out.personas, ORIGIN, lim)
        store.record_step(conn, run, store.STEP_COHORT, "selesai")
    elif role == "reaction":
        p = _persona(conn, v, persona_id)
        out = validate_reaction(raw, expected_persona=str(p["id"]),
                                cohort_ids={str(x["id"]) for x in store.personas_of(conn, v["product_id"])},
                                valid_evidence=store.valid_evidence_ids(conn, run["id"]))
        store.save_reaction(conn, run, p, ORIGIN, out)
    elif role == "interview":
        p = _persona(conn, v, persona_id)
        if not message:
            raise PersonalError("--message wajib untuk interview.")
        if not store.reaction_ok(conn, run["id"], p["id"]):
            raise PersonalError("Tanggapan awal persona belum ada.")
        out = validate_interview(raw, expected_persona=str(p["id"]),
                                 cohort_ids={str(x["id"]) for x in store.personas_of(conn, v["product_id"])},
                                 valid_evidence=store.valid_evidence_ids(conn, run["id"]))
        conv = store.get_conversation(conn, v["business_id"], v["product_id"], v["id"], p["id"])
        seq = conn.execute("SELECT coalesce(max(seq),0)+1 AS s FROM messages WHERE conversation_id=%s",
                           (conv["id"],)).fetchone()["s"]
        conn.execute("INSERT INTO messages (business_id, conversation_id, seq, role, content, run_id) "
                     "VALUES (%s,%s,%s,'owner',%s,%s)", (v["business_id"], conv["id"], seq, message, run["id"]))
        conn.execute("INSERT INTO messages (business_id, conversation_id, seq, role, content, evidence_ids, origin, run_id) "
                     "VALUES (%s,%s,%s,'persona',%s,%s::uuid[],%s,%s)",
                     (v["business_id"], conv["id"], seq + 1, out.reply, out.evidence_ids, ORIGIN, run["id"]))
    else:
        raise PersonalError("Peran tidak dikenal.")
    status = store.recompute(conn, run, lim)
    return {"run_id": str(run["id"]), "status": status, "mode": "personal", "role": role}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="sidekick.personal", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for name in ("export", "import"):
        sp = sub.add_parser(name)
        sp.add_argument("version_id")
        sp.add_argument("role", choices=ROLES)
        sp.add_argument("--persona")
        sp.add_argument("--message")
        sp.add_argument("--scenario", help="reporting/critic: tafsirkan skenario What-If tersimpan ini")
        sp.add_argument("--plan", help="reporting/critic: tafsirkan rencana tersimpan ini")
        sp.add_argument("--file" if name == "import" else "--out")
    a = ap.parse_args(argv)

    from .admin import admin_url_from_env
    url, close = admin_url_from_env()
    try:
        with psycopg.connect(url, row_factory=dict_row) as conn:
            if a.cmd == "list":
                for r in conn.execute(
                        "SELECT v.id, b.name AS business, b.is_demo, v.name, v.version_no FROM product_versions v "
                        "JOIN businesses b ON b.id=v.business_id ORDER BY v.created_at"):
                    print(r["id"], f"[{r['business']}{' / demo' if r['is_demo'] else ''}]", r["name"], f"v{r['version_no']}")
                return 0
            try:
                if a.cmd == "export":
                    text = json.dumps(export_input(conn, a.version_id, a.role, a.persona, a.message, a.scenario, a.plan),
                                      ensure_ascii=False, indent=2)
                    if a.out:
                        Path(a.out).write_text(text, encoding="utf-8")
                    else:
                        print(text)
                else:
                    raw = Path(a.file).read_text(encoding="utf-8") if a.file else sys.stdin.read()
                    print(json.dumps(import_output(conn, a.version_id, a.role, raw, a.persona, a.message, a.scenario, a.plan)))
            except ContractError as e:
                conn.rollback()
                print("DITOLAK, tidak disimpan:\n- " + "\n- ".join(e.problems), file=sys.stderr)
                return 2
            except PersonalError as e:
                conn.rollback()
                print(str(e), file=sys.stderr)
                return 2
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
        print("Skema basis data belum dimigrasi. Jalankan backend/start-dev.ps1 sekali, lalu ulangi.", file=sys.stderr)
        return 2
    finally:
        close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
