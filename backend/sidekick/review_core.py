"""T4a core: calculations, readiness evaluation, deterministic Critic checks, recommendation chain storage.

Used by the LangGraph runner (live/fixture), the personal CLI import and the HTTP routes: one write path.
Every function runs inside the caller's transaction (acting user already set for RLS).
"""
import itertools
import json
import logging
import re
from datetime import date, datetime, timezone
from decimal import Decimal

from . import competitors, feedback, ops_review, pricing, refs, retrieval, store
from .contracts import (CriticVerdict, Industry, Origin, OwnerCriteria, ProductVersion, Readiness, RealWorldTest,
                        Review, Stage)
from .readiness import assess
from .review_roles import (Claim, CriticInput, CriticOutput, ReportingInput, ReportingOutput,
                           ReportingRevisionInput, RefOut)
from .themes import ThemeCounts, main_complaint_supported

log = logging.getLogger("sidekick.review")
RANK = {Readiness.REVISI: 0, Readiness.UJI_TERBATAS: 1, Readiness.DILUNCURKAN: 2}
VRANK = {CriticVerdict.TERKONFIRMASI: 0, CriticVerdict.TURUNKAN: 1, CriticVerdict.PERLU_DATA: 2}
STALE_REC = 10 * 60  # seconds: a worker that died in 'berjalan' stops blocking the version after this
PERSONAL_STALE = 24 * 3600  # an abandoned personal chain (waiting for the owner) is closed after a day


def lower(a: Readiness, b: Readiness | None) -> Readiness:
    return a if b is None or RANK[a] <= RANK[b] else b


def jdump(o) -> str:
    return json.dumps(o, ensure_ascii=False, default=str)


def version_model(v: dict) -> ProductVersion:
    return ProductVersion(business_id=str(v["business_id"]), product_id=str(v["product_id"]),
                          version_id=str(v["id"]), stage=Stage(v["stage"]), industry=Industry(v["industry"]),
                          name=v["name"], description=v["description"], price=v["price"], currency=v["currency"],
                          unit=v["unit"], target=v["target"])


# ---- text shown to the owner: never UUIDs, JSON, field names or "quote mismatch" (U2) -------------
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_TECH = re.compile(r"kutipan|json|uuid|claim_id|persona_ringkasan|field|kontrak|hitungan_|schema|extra inputs", re.I)


def user_text(s):
    """The text with UUIDs and JSON-like fragments removed. Technical diagnosis belongs in the log."""
    if not isinstance(s, str):
        return s
    s = _UUID.sub("", s)
    prev = None
    while prev != s:   # innermost objects first, then arrays that held quoted values
        prev = s
        s = re.sub(r"\{[^{}]*\}", "", s)
        s = re.sub(r"\[[^\[\]]*[\"{][^\[\]]*\]", "", s)
    s = re.sub(r'"[\w ]+"\s*:\s*[^\s,;]+', "", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s+([.,;:?!])", r"", s)
    return re.sub(r"[ 	]{2,}", " ", s).strip()


def business_question(conn, v: dict) -> str:
    """One question about business information the owner can actually give (never about the system's internals)."""
    f = readiness_facts(conn, v)
    if not f["criteria"]:
        return ("Berapa calon pembeli yang akan kamu ajak bicara, dan berapa persen dari mereka yang harus tertarik "
                "agar uji pasar versi ini dianggap lolos?")
    if not f["tests"]:
        return "Berapa calon pembeli nyata yang sudah kamu tanyai tentang versi ini, dan berapa di antaranya yang tertarik?"
    return "Bukti nyata apa lagi (hasil penjualan, ulasan pembeli, atau biaya produksi) yang bisa kamu tambahkan untuk versi ini?"


def safe_question(conn, v: dict, q: str | None) -> str:
    q = user_text(q or "")
    return business_question(conn, v) if len(q) < 15 or _TECH.search(q) else q[:400]


def _persona_calc(conn, v: dict):
    return conn.execute("SELECT c.id, c.result FROM calculations c JOIN analysis_runs r ON r.id=c.run_id WHERE c.version_id=%s "
                        "AND r.is_current AND c.kind='persona_ringkasan' ORDER BY c.created_at DESC, c.id LIMIT 1",
                        (v["id"],)).fetchone()


_ATT = {"tertarik": "Tertarik", "ragu": "Ragu", "menolak": "Menolak"}


def normalise_draft(conn, v: dict, out: ReportingOutput, run: dict | None = None) -> list[str]:
    """Backend-owned facts in a draft (U2): persona counts come from the stored reactions of the current run, a count
    claim always cites the count calculation (never quotes it), quotes are the ORIGINAL source text, owner-facing
    text carries no UUID/JSON. Returns notes for what was changed (also written to the log)."""
    notes: list[str] = []
    b = str(v["business_id"])

    def clean(t):
        c = user_text(t)
        return c if c else t
    out.summary = clean(out.summary)
    for a in out.actions:
        if not isinstance(a, str):   # a structured action: owner text is clean, quotes are the ORIGINAL source text
            a.what, a.why, a.measure = clean(a.what), clean(a.why), clean(a.measure)
            for r in a.refs:
                g = r.type != "hitungan" and r.quote and refs.resolve(conn, b, r.type, r.id)
                r.quote = None if r.type == "hitungan" else r.quote
                if g and refs.ws(r.quote) not in refs.ws(g["text"]):
                    r.quote = refs.ws(g["text"])[:400]
                    notes.append("Kutipan disesuaikan dengan teks asli sumber.")
    out.actions = [clean(x) if isinstance(x, str) else x for x in out.actions]
    out.assumptions = [clean(x) for x in out.assumptions]
    pcalc = None if (run and ops_review.subject(run)) else _persona_calc(conn, v)
    pc = pcalc and pcalc["result"]
    for c in out.claims:
        c.text = clean(c.text)
        c.support_note = c.support_note and clean(c.support_note)
        for r in c.refs:
            if r.type == "hitungan":
                r.quote = None   # a count is verified against the stored data, not quoted
            elif r.quote:
                g = refs.resolve(conn, b, r.type, r.id)
                if g and refs.ws(r.quote) not in refs.ws(g["text"]):
                    log.info("claim %s: quote of %s %s replaced by the original text", c.claim_id, r.type, r.id)
                    r.quote = refs.ws(g["text"])[:400]
                    notes.append("Kutipan disesuaikan dengan teks asli sumber.")
        if not pc or not pc["dinilai"]:
            continue
        att = c.persona_count.attitude if c.persona_count else None
        m = re.search(r"(\d+)\s+dari\s+(\d+)\s+persona\s+(tertarik|ragu|menolak)", c.text, re.I)
        att = att or (_ATT[m[3].lower()] if m else None)
        if not att:
            continue
        n, tot = pc["counts"].get(att, 0), pc["dinilai"]
        if c.persona_count and (c.persona_count.n, c.persona_count.of) != (n, tot):
            log.info("claim %s: persona count %s/%s corrected to %s/%s", c.claim_id, c.persona_count.n, c.persona_count.of, n, tot)
            notes.append("Angka persona disesuaikan dengan data sistem.")
        if c.persona_count:
            c.persona_count = c.persona_count.model_copy(update={"n": n, "of": tot})
        if m and (int(m[1]), int(m[2])) != (n, tot):
            c.text = c.text[:m.start()] + f"{n} dari {tot} persona {m[3]}" + c.text[m.end():]
            notes.append("Angka persona disesuaikan dengan data sistem.")
        if not any(r.type == "hitungan" and r.id == str(pcalc["id"]) for r in c.refs):
            c.refs.append(RefOut(type="hitungan", id=str(pcalc["id"])))
    if notes:
        out.assumptions = out.assumptions + list(dict.fromkeys(notes))
    return list(dict.fromkeys(notes))


# ---- calculations (deterministic; what Reporting/Critic may cite as 'hitungan') -----------------
def current_run(conn, version_id):
    return conn.execute("SELECT * FROM analysis_runs WHERE version_id=%s AND is_current", (version_id,)).fetchone()


def _criteria(conn, vid):
    return conn.execute("SELECT * FROM owner_criteria WHERE version_id=%s ORDER BY recorded_at DESC, id LIMIT 1",
                        (vid,)).fetchone()


def actual_evidence(conn, v: dict) -> bool:
    """A product that is already sold can be reviewed on stored actual evidence (reviews or sales) alone."""
    return v["stage"] == "Sudah dijual" and bool(conn.execute(
        "SELECT (EXISTS (SELECT 1 FROM customer_reviews WHERE product_id=%s) OR "
        "EXISTS (SELECT 1 FROM transactions WHERE product_id=%s)) AS x", (v["product_id"], v["product_id"])).fetchone()["x"])


def make_calculations(conn, v: dict, run: dict | None) -> None:
    """Persona summary, price comparison and real-test summary of the CURRENT analysis run (none for a sold
    product reviewed on actual evidence), and a refreshed `tema`. A result that equals the latest stored one of its
    kind is not stored again."""
    b, p, vid = v["business_id"], v["product_id"], v["id"]
    if conn.execute("SELECT 1 FROM customer_reviews WHERE product_id=%s LIMIT 1", (p,)).fetchone():
        feedback.write_tema(conn, v)   # a tema older than the data revision must not be cited
    if run is None:
        return
    rx = store.reactions_of(conn, run["id"])
    ok = [r for r in rx if r["status"] == "ok"]
    summ = {"total": len(store.personas_of(conn, p)), "dinilai": len(ok),
            "counts": {k: sum(1 for r in ok if r["attitude"] == k) for k in ("Tertarik", "Ragu", "Menolak")},
            "gagal": sum(1 for r in rx if r["status"] != "ok")}
    comps = store.competitors(conn, run["id"])
    own = pricing.parse_unit(v["unit"])
    cmp = pricing.compare([competitors.to_offer(c["name"], c["price"], c["currency"], c["size"], c["unit"])
                           for c in comps if c["price"] is not None], own[1] if own else v["unit"],
                          v["currency"]) if comps else None
    price = {"harga_produk": str(v["price"]), "satuan": v["unit"], "jumlah_pembanding": len(comps),
             "rendah": cmp and cmp.low and str(cmp.low.quantize(Decimal("0.01"))),
             "tinggi": cmp and cmp.high and str(cmp.high.quantize(Decimal("0.01"))),
             "indikatif": cmp.indicative if cmp else None, "catatan": cmp.note if cmp else "Tanpa pembanding."}
    crit = _criteria(conn, vid)
    demo = conn.execute("SELECT is_demo FROM businesses WHERE id=%s", (b,)).fetchone()["is_demo"]
    # an ordinary business labels this Data Aktual, so it counts Data Aktual tests only; a demo business has Data Demo only
    tests = [t for t in conn.execute("SELECT * FROM real_tests WHERE version_id=%s AND content_hash=%s "
                                     "ORDER BY recorded_at, id", (vid, v["content_hash"])).fetchall()
             if demo or t["origin"] == "Data Aktual"]
    real = {"kriteria": crit and {"id": str(crit["id"]), "min_peserta": crit["min_participants"],
                                  "min_tertarik": str(crit["min_interested_share"])},
            "uji": [{"id": str(t["id"]), "asal": t["origin"], "peserta": t["participants"],
                     "tertarik": t["interested"],
                     "memenuhi": bool(crit and t["participants"] >= crit["min_participants"]
                                      and t["interested"] >= crit["min_interested_share"] * t["participants"])}
                    for t in tests]}
    origin = "Data Demo" if demo else "Simulasi AI"
    results = [("persona_ringkasan", summ, origin),
               ("banding_harga", price, "Data Aktual" if comps and origin != "Data Demo" else origin)]
    if tests:  # no counted test: nothing is stored (and nothing is labelled Data Aktual)
        results.append(("uji_nyata", real, "Data Demo" if demo else "Data Aktual"))
    for kind, res, org in results:
        last = conn.execute("SELECT result FROM calculations WHERE run_id=%s AND kind=%s ORDER BY created_at DESC, id "
                            "LIMIT 1", (run["id"], kind)).fetchone()
        if last and last["result"] == json.loads(jdump(res)):
            continue
        conn.execute("INSERT INTO calculations (business_id, product_id, version_id, run_id, kind, origin, result) "
                     "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)", (b, p, vid, run["id"], kind, org, jdump(res)))


def current_calcs(conn, v: dict) -> list[dict]:
    """Latest calculation per kind: of the current analysis run, or run-less (tema)."""
    rows = conn.execute("SELECT DISTINCT ON (c.kind) c.id, c.kind, c.origin, c.result FROM calculations c "
                        "LEFT JOIN analysis_runs r ON r.id=c.run_id WHERE c.version_id=%s AND (c.run_id IS NULL OR r.is_current) "
                        "ORDER BY c.kind, c.created_at DESC, c.id", (v["id"],)).fetchall()
    return [{"type": "hitungan", "id": str(r["id"]), "kind": r["kind"], "origin": r["origin"], "result": r["result"]}
            for r in rows]


# ---- readiness ----------------------------------------------------------------------------------
def readiness_facts(conn, v: dict) -> dict:
    vid = v["id"]
    run = current_run(conn, vid)
    ok = conn.execute("SELECT attitude FROM persona_reactions WHERE run_id=%s AND status='ok'",
                      (run["id"],)).fetchall() if run else []
    rev = conn.execute("SELECT * FROM reviews WHERE version_id=%s AND status='selesai' AND rec_run_id IN "
                       f"(SELECT id FROM recommendation_runs WHERE content_hash=%s AND {ops_review.NOT_OPS}) "
                       "ORDER BY completed_at DESC, id LIMIT 1", (vid, v["content_hash"])).fetchone()
    hyp = conn.execute("SELECT count(*) AS n FROM hypotheses WHERE version_id=%s", (vid,)).fetchone()["n"]
    return {"reactions": ok, "review": rev, "hypotheses": hyp, "criteria": _criteria(conn, vid),
            "tests": conn.execute("SELECT * FROM real_tests WHERE version_id=%s AND content_hash=%s "
                                  "ORDER BY recorded_at, id", (vid, v["content_hash"])).fetchall()}


def stale_evidence(conn, v: dict) -> list[str]:
    """Which kinds of stored evidence were made for earlier content of this version (kept, readable, not counted)."""
    h, vid, out = v["content_hash"], v["id"], []
    if not current_run(conn, vid) and conn.execute("SELECT 1 FROM analysis_runs WHERE version_id=%s AND content_hash<>%s",
                                                   (vid, h)).fetchone():
        out.append("tanggapan persona dan pesaing")
    if conn.execute("SELECT 1 FROM real_tests WHERE version_id=%s AND content_hash<>%s", (vid, h)).fetchone():
        out.append("uji pasar")
    if conn.execute("SELECT 1 FROM recommendation_runs WHERE version_id=%s AND content_hash<>%s AND status='diterbitkan'",
                    (vid, h)).fetchone():
        out.append("rekomendasi dan tinjauan")
    return out


def evaluate_readiness(conn, v: dict, trigger: str, persist: bool = True, assume_review: bool = False) -> dict:
    """Status from stored facts only (works with no model, no keys). Judgment calls are in docs/CHECKPOINT.md:
    concept_ready, 'latest real test governs', recorded_at (server clock) is the time that counts for tests and
    reviews. The criteria rule (recorded no later than the approving review) lives in readiness.assess."""
    f = readiness_facts(conn, v)
    ver = version_model(v)
    now = conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"]  # the DB clock stamps criteria/tests/reviews
    rev = f["review"]
    objections = (rev["objections"] if rev else []) or []
    important = [o for o in objections if o.get("important")]
    profile_ok = all(str(v[k]).strip() for k in ("name", "description", "industry", "unit", "target"))
    attitudes = [r["attitude"] for r in f["reactions"]]
    testable = bool(f["hypotheses"] or objections or any(a in ("Ragu", "Menolak") for a in attitudes))
    notes = []
    if not profile_ok:
        notes.append("Profil produk belum lengkap.")
    if not attitudes:
        notes.append("Belum ada tanggapan persona pada versi ini.")
    if important:
        notes.append("Ada keberatan penting yang ditegaskan Critic dan belum selesai: " + important[0]["text"][:120])
    if attitudes and not testable:
        notes.append("Belum ada hipotesis atau keberatan yang dapat diuji.")
    concept_ready = profile_ok and bool(attitudes) and not important and testable

    crit_row = f["criteria"]
    criteria = crit_row and OwnerCriteria(version_id=str(crit_row["version_id"]), recorded_at=crit_row["recorded_at"],
                                          min_participants=crit_row["min_participants"],
                                          min_interested_share=crit_row["min_interested_share"])
    extra = []
    aktual = [t for t in f["tests"] if t["origin"] == "Data Aktual"]
    use = [t for t in f["tests"] if t["origin"] != "Data Aktual"]
    if aktual:
        latest = max(aktual, key=lambda t: (t["recorded_at"], str(t["id"])))
        use.append(latest)
        if len(aktual) > 1:
            extra.append("Uji nyata terbaru yang menentukan; uji yang lebih lama tidak menaikkan status.")
    tests = [RealWorldTest(test_id=str(t["id"]), version_id=str(t["version_id"]), origin=Origin(t["origin"]),
                           observed_at=t["recorded_at"],  # recorded_at, never the back-datable observed_on
                           participants=t["participants"], interested=t["interested"]) for t in use]
    review = rev and Review(version_id=str(rev["version_id"]), verdict=CriticVerdict(rev["verdict"]),
                            completed_at=rev["completed_at"])
    if assume_review:  # ceiling for the models: what an approving review right now could still unlock
        review = Review(version_id=str(v["id"]), verdict=CriticVerdict.TERKONFIRMASI, completed_at=now)
    a = assess(ver, now, concept_ready=concept_ready, criteria=criteria, tests=tests, review=review)
    computed = a.status
    pub = conn.execute("SELECT model_status FROM recommendations WHERE version_id=%s AND stage='diterbitkan' AND rec_run_id IN "
                       f"(SELECT id FROM recommendation_runs WHERE content_hash=%s AND {ops_review.NOT_OPS}) "
                       "ORDER BY created_at DESC, id LIMIT 1", (v["id"], v["content_hash"])).fetchone()
    opinion = Readiness(pub["model_status"]) if pub and pub["model_status"] else None
    status = lower(computed, opinion)
    old = stale_evidence(conn, v)
    if old:
        notes.insert(0, "Hasil lama (" + ", ".join(old) + ") dibuat untuk isi versi sebelumnya dan tidak dihitung; "
                        "uji ulang untuk isi sekarang.")
    reasons = notes + extra + a.reasons
    if status != computed:
        reasons.append(f"Model menurunkan status dari {computed.value} ke {status.value}.")
    out = {"version_id": str(v["id"]), "status": status.value, "computed_status": computed.value,
           "model_opinion": opinion.value if opinion else None, "reasons": reasons, "missing": a.missing,
           "concept_ready": concept_ready, "concept_notes": notes, "trigger": trigger,
           "needs_retest": bool(old), "needs_retest_reason": notes[0] if old else None,
           "cap_note": "Dukungan simulasi saja membatasi status pada Siap Uji Pasar Terbatas."
           if computed != Readiness.DILUNCURKAN else None,
           "basis": {"tanggapan_persona": len(attitudes), "hipotesis": f["hypotheses"],
                     "uji_nyata_dihitung": sum(1 for t in tests if t.origin == Origin.DATA_AKTUAL),
                     "ada_kriteria": criteria is not None,
                     "tinjauan_terakhir": rev and rev["verdict"]},
           "assessed_at": now}
    prev = conn.execute("SELECT * FROM readiness_assessments WHERE version_id=%s ORDER BY assessed_at DESC, id LIMIT 1",
                        (v["id"],)).fetchone()
    out["previous_status"] = prev and prev["status"]
    same = prev and (prev["status"], prev["computed_status"], prev["model_opinion"], prev["missing"],
                     prev["reasons"]) == (status.value, computed.value, out["model_opinion"], a.missing,
                                          json.loads(jdump(reasons)))
    out["downgrade_reason"] = None
    if prev and RANK[Readiness(prev["status"])] > RANK[status]:
        out["downgrade_reason"] = (f"Turun dari {prev['status']} ke {status.value} setelah {trigger}: "
                                   + "; ".join((a.missing + reasons)[:3]))
    if same:  # unchanged since the stored assessment: keep ITS trigger, previous status and downgrade reason
        out["previous_status"], out["downgrade_reason"], out["trigger"] = (prev["previous_status"],
                                                                          prev["downgrade_reason"], prev["trigger"])
    if persist and not same:
        conn.execute("INSERT INTO readiness_assessments (business_id, product_id, version_id, status, computed_status, "
                     "model_opinion, reasons, missing, trigger, previous_status, downgrade_reason) "
                     "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s)",
                     (v["business_id"], v["product_id"], v["id"], status.value, computed.value, out["model_opinion"],
                      jdump(reasons), jdump(a.missing), trigger, out["previous_status"], out["downgrade_reason"]))
    return out


# ---- deterministic checks (can only tighten) ---------------------------------------------------
def _subset_sums(counts: dict) -> set[int]:
    vals = list(counts.values())
    return {sum(c) for r in range(len(vals) + 1) for c in itertools.combinations(vals, r)}


def deterministic_checks(conn, v: dict, draft: ReportingOutput, ceiling: Readiness, run: dict | None = None) -> list[dict]:
    out = []
    b = str(v["business_id"])
    persona_calc = conn.execute(
        "SELECT result FROM calculations c JOIN analysis_runs r ON r.id=c.run_id WHERE c.version_id=%s AND r.is_current "
        "AND c.kind='persona_ringkasan' ORDER BY c.created_at DESC, c.id LIMIT 1", (v["id"],)).fetchone()

    def fail(check, cid, detail, **kw):
        out.append({"check": check, "claim_id": cid, "ok": False, "detail": detail, **kw})

    if RANK[draft.status] > RANK[ceiling]:
        fail("batas_status", None, f"Draf menyatakan {draft.status.value}, melebihi batas bukti "
                                   f"{ceiling.value}; dibatasi ke {ceiling.value}.")
    if draft.status == Readiness.DILUNCURKAN:  # the launch claim must stand on the qualifying test and the criteria
        crit = _criteria(conn, v["id"])
        seen = {(r.type, r.id): refs.resolve(conn, b, r.type, r.id) for c in draft.claims for r in c.refs}
        has_crit = bool(crit) and ("kriteria", str(crit["id"])) in seen
        has_test = bool(crit) and any(
            g and t == "uji_nyata" and g["version_id"] == str(v["id"]) and g["raw"]["origin"] == "Data Aktual"
            and g["raw"]["participants"] >= crit["min_participants"]
            and g["raw"]["interested"] >= crit["min_interested_share"] * g["raw"]["participants"]
            for (t, _), g in seen.items())
        if not (has_crit and has_test):
            fail("citasi_peluncuran", None, "Status Siap Diluncurkan wajib merujuk uji nyata Data Aktual yang memenuhi "
                 "kriteria dan kriteria pemilik yang berlaku (rujukan uji_nyata dan kriteria); dibatasi ke Siap Uji "
                 "Pasar Terbatas.")
    for c in draft.claims:
        got = {(r.type, r.id): refs.resolve(conn, b, r.type, r.id) for r in c.refs}
        for r in c.refs:  # quote equality against the ORIGINAL text
            if r.quote and (g := got[(r.type, r.id)]) and refs.ws(r.quote) not in refs.ws(g["text"]):
                fail("kutipan", c.claim_id, f"Kutipan \"{r.quote[:80]}\" tidak sama dengan teks asli {r.type} {r.id}.")
        calcs = {g["raw"]["kind"]: g["raw"]["result"] for g in got.values() if g and g["type"] == "hitungan"}
        pc = calcs.get("persona_ringkasan") or (persona_calc and persona_calc["result"])
        if c.persona_count:
            if "persona_ringkasan" not in calcs:
                fail("hitungan_persona", c.claim_id, "Jumlah persona disebut tanpa merujuk hitungan persona_ringkasan.")
            elif (calcs["persona_ringkasan"]["counts"].get(c.persona_count.attitude) != c.persona_count.n
                  or calcs["persona_ringkasan"]["dinilai"] != c.persona_count.of):
                s = calcs["persona_ringkasan"]
                fail("hitungan_persona", c.claim_id,
                     f"{c.persona_count.n} dari {c.persona_count.of} {c.persona_count.attitude} tidak cocok dengan "
                     f"hitungan: {s['counts'].get(c.persona_count.attitude)} dari {s['dinilai']}.")
        for m in re.finditer(r"(\d+)\s+dari\s+(\d+)\s+persona", c.text):
            n, tot = int(m[1]), int(m[2])
            if pc is None or tot != pc["dinilai"] or n not in _subset_sums(pc["counts"]):
                fail("hitungan_teks", c.claim_id, f"\"{m[0]}\" tidak cocok dengan hitungan persona"
                     + (f" ({pc['dinilai']} persona dinilai)." if pc else " (tidak ada hitungan)."))
        theme_res = calcs.get("tema")
        if theme_res is not None and feedback.themes_stale(conn, v["product_id"], theme_res):
            n = len(feedback.unanalysed(conn, v["product_id"], None))
            fail("tema_usang", c.claim_id, f"Hitungan tema dibuat pada revisi data {theme_res.get('data_revision') or 0}, "
                 f"sedangkan data sudah berubah; {n} ulasan belum dianalisis. Hitung ulang sebelum mengutipnya.")
        if c.period and theme_res and [str(x) for x in c.period] != theme_res["period"]:
            fail("periode", c.claim_id, f"Periode klaim {c.period[0]}..{c.period[1]} berbeda dari hitungan "
                                        f"{theme_res['period'][0]}..{theme_res['period'][1]}.")
        if c.kind == "keluhan_utama":
            if not theme_res:
                fail("keluhan_utama", c.claim_id, "Keluhan utama disebut tanpa hitungan tema yang dirujuk.")
            else:
                tc = ThemeCounts(period=tuple(date.fromisoformat(x) for x in theme_res["period"]),
                                 **{k: theme_res[k] for k in ("unique_total", "duplicates_dropped", "by_role",
                                                              "role_totals", "totals")})
                okk, why = main_complaint_supported(tc, c.theme)
                if not okk:
                    top = max(tc.totals, key=tc.totals.get)
                    fail("keluhan_utama", c.claim_id, why, corrected_text=(
                        f"Tema '{c.theme}' belum terbukti sebagai keluhan utama ({tc.totals.get(c.theme, 0)} dari "
                        f"{tc.unique_total} ulasan unik, periode {tc.period[0]} s.d. {tc.period[1]}); tema terbanyak: "
                        f"'{top}' ({tc.totals[top]}). '{c.theme}' dicatat sebagai tema minor."))
    if run and ops_review.subject(run):  # scenario/plan interpretation: stored numbers, subject and staleness
        out += ops_review.checks(conn, run, draft.claims)
    if not any(not o["ok"] for o in out):
        out.append({"check": "semua", "claim_id": None, "ok": True,
                    "detail": "Kutipan, hitungan, periode, versi dan batas status lolos."})
    return out


# ---- recommendation chain storage ---------------------------------------------------------------
def lock_rec(conn, rec_run_id) -> dict:
    r = conn.execute("SELECT * FROM recommendation_runs WHERE id=%s FOR UPDATE", (rec_run_id,)).fetchone()
    if not r or r["status"] not in ("berjalan", "menunggu_pemilik"):
        raise store.Superseded()
    return r


def add_rec_usage(conn, run: dict, usage: dict | None) -> None:
    if not usage:
        return
    total = dict(run["usage"] or {})
    for k, val in usage.items():
        if isinstance(val, (int, float)):
            total[k] = total.get(k, 0) + val
    conn.execute("UPDATE recommendation_runs SET usage=%s::jsonb WHERE id=%s", (jdump(total), run["id"]))
    run["usage"] = total


def set_run(conn, run: dict, status: str, hold: str | None = None, question: str | None = None) -> None:
    if status in ("ditahan", "gagal") and hold:
        log.warning("recommendation run %s %s: %s", run["id"], status, hold)   # full diagnosis stays in the log
    conn.execute("UPDATE recommendation_runs SET status=%s, hold_reason=%s, data_question=%s, updated_at=now(), "
                 "finished_at=CASE WHEN %s IN ('diterbitkan','ditahan','perlu_data','gagal') THEN now() END WHERE id=%s",
                 (status, hold, question, status, run["id"]))
    run["status"] = status


def save_rec(conn, run: dict, seq: int, stage: str, summary: str, claims: list[dict], status: Readiness | None,
             actions: list = (), assumptions: list[str] = ()) -> dict:
    acts = [a if isinstance(a, (str, dict)) else a.model_dump(mode="json") for a in actions]
    rec = conn.execute(
        "INSERT INTO recommendations (business_id, product_id, version_id, rec_run_id, seq, stage, summary, claims, "
        "model_status, actions, assumptions) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb,%s::jsonb) RETURNING *",
        (run["business_id"], run["product_id"], run["version_id"], run["id"], seq, stage, summary, jdump(claims),
         status and status.value, jdump(acts), jdump(list(assumptions)))).fetchone()
    # refs of a structured action are stored (and go stale) like claim refs
    for c in claims + [{"claim_id": f"langkah{i}", "refs": a["refs"]} for i, a in enumerate(acts) if isinstance(a, dict)]:
        for r in c.get("refs", []):
            conn.execute("INSERT INTO recommendation_refs (business_id, product_id, version_id, recommendation_id, "
                         "claim_id, ref_type, ref_id, quote) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                         (run["business_id"], run["product_id"], run["version_id"], rec["id"], c["claim_id"],
                          r["type"], r["id"], r.get("quote")))
    return rec


def draft_problems(conn, run: dict, out: ReportingOutput) -> list[str]:
    allrefs = [r for c in out.claims for r in c.refs] + [r for a in out.actions if not isinstance(a, str) for r in a.refs]
    return refs.validate_refs(conn, str(run["business_id"]), str(run["product_id"]), str(run["version_id"]), allrefs)


def save_draft(conn, run: dict, out: ReportingOutput, seq: int) -> dict:
    """seq 1 = draft, seq 2 = the single revision. Raises ContractError (nothing stored) on invented/foreign refs."""
    from .roles import ContractError
    v = conn.execute("SELECT * FROM product_versions WHERE id=%s", (run["version_id"],)).fetchone()
    normalise_draft(conn, v, out, run)
    problems = draft_problems(conn, run, out)
    if problems:
        raise ContractError(problems)
    return save_rec(conn, run, seq, "draf" if seq == 1 else "revisi", out.summary,
                    [c.model_dump(mode="json", exclude={"correction", "lowered", "original_text", "reason"}) for c in out.claims], out.status,
                    out.actions, out.assumptions)


def _rec_out(rec: dict) -> ReportingOutput:
    return ReportingOutput(summary=rec["summary"], status=Readiness(rec["model_status"] or "Revisi Dulu"),
                           claims=[Claim.model_validate(c) for c in rec["claims"]],
                           actions=rec["actions"], assumptions=rec["assumptions"])


def _mark_corrected(conn, run: dict, claims: list[dict], verdict_lowers: bool) -> list[dict]:
    """Published claims keep the LATEST (revised, re-checked) wording in `text`. A claim the Critic ever corrected
    or flagged also carries `original_text` (the first draft), `correction` and the visible `reason`. `lowered` only
    when the final review still flagged/corrected it, or the final verdict lowered confidence."""
    corr: dict[str, str] = {}
    why: dict[str, str] = {}
    final: set[str] = set()
    for rv in conn.execute("SELECT findings, deterministic, corrected_claims FROM reviews WHERE rec_run_id=%s AND "
                           "status='selesai' ORDER BY attempt", (run["id"],)):
        final = set()
        for cc in rv["corrected_claims"]:
            corr[cc["claim_id"]] = cc["text"]
            final.add(cc["claim_id"])
        for f in rv["findings"]:
            if not f["ok"]:
                corr.setdefault(f["claim_id"], f.get("issue") or "Critic menandai klaim ini tidak sesuai dengan sumber asli.")
                why[f["claim_id"]] = f.get("issue") or "Critic menandai klaim ini tidak sesuai dengan sumber asli."
                final.add(f["claim_id"])
        for d in rv["deterministic"]:
            if not d["ok"] and d.get("claim_id"):
                why[d["claim_id"]] = d["detail"]
                final.add(d["claim_id"])
    first = conn.execute("SELECT claims FROM recommendations WHERE rec_run_id=%s AND seq=1", (run["id"],)).fetchone()
    orig = {c["claim_id"]: c["text"] for c in first["claims"]} if first else {}
    out = []
    for c in claims:
        cid = c["claim_id"]
        if cid not in corr:
            out.append(c)
            continue
        out.append({**c, "original_text": orig.get(cid, c["text"]), "correction": corr[cid],
                    "reason": why.get(cid) or "Critic mengoreksi klaim ini berdasarkan sumber asli.",
                    "lowered": cid in final or verdict_lowers})
    return out


def apply_review(conn, run: dict, rec: dict, attempt: int, out: CriticOutput | None, failure: str | None = None,
                 usage: dict | None = None) -> str:
    """Store one review and decide the next step. Returns 'revise' | 'selesai' (published or stopped) | 'hold'.
    The model verdict is stored separately from the final one; Python checks can only tighten it."""
    v = conn.execute("SELECT * FROM product_versions WHERE id=%s", (run["version_id"],)).fetchone()
    add_rec_usage(conn, run, usage)
    if run["content_hash"] != v["content_hash"]:   # the content changed under the chain (not via the API): never publish for the new content
        set_run(conn, run, "ditahan", "Isi versi diubah saat pemeriksaan berjalan; hasil tidak diterbitkan. Jalankan ulang.")
        return "hold"
    if out is not None:  # objection refs are checked like claim refs
        probs = refs.validate_refs(conn, str(run["business_id"]), str(run["product_id"]), str(run["version_id"]),
                                   [o.ref for o in out.objections if o.ref])
        if probs:
            failure, out = "Kritik tidak memenuhi kontrak: " + "; ".join(probs[:3]), None
    if out is None:
        conn.execute(
            "INSERT INTO reviews (business_id, product_id, version_id, rec_run_id, recommendation_id, attempt, status, "
            "failure_reason) VALUES (%s,%s,%s,%s,%s,%s,'gagal',%s)",
            (run["business_id"], run["product_id"], run["version_id"], run["id"], rec["id"], attempt, failure))
        set_run(conn, run, "ditahan", "Pemeriksaan Critic gagal, rekomendasi ditahan (tidak diterbitkan): " + failure)
        return "hold"
    draft = _rec_out(rec)
    ceiling = Readiness.REVISI if ops_review.subject(run) else Readiness(
        evaluate_readiness(conn, v, "pemeriksaan", persist=False, assume_review=True)["computed_status"])
    checks = deterministic_checks(conn, v, draft, ceiling, run)
    bad = [c for c in checks if not c["ok"]]
    verdict = out.verdict
    if bad and VRANK[verdict] < VRANK[CriticVerdict.TURUNKAN]:
        verdict = CriticVerdict.TURUNKAN
    flagged = [f for f in out.findings if not f.ok]
    contradicts = verdict == CriticVerdict.TERKONFIRMASI and bool(flagged or out.corrected_claims)
    if contradicts:  # "confirmed" next to a failed finding or a correction is not a confirmation
        verdict = CriticVerdict.TURUNKAN
    corrected = [c.model_dump(mode="json") for c in out.corrected_claims]
    have = {c["claim_id"] for c in corrected}
    corrected += [{"claim_id": c["claim_id"], "text": c["corrected_text"]} for c in bad
                  if c.get("corrected_text") and c["claim_id"] not in have]
    reasons = [user_text(r) for r in out.reasons] + [user_text(c["detail"]) for c in bad]
    if contradicts:
        reasons.append("Critic menyatakan Terkonfirmasi tetapi menandai temuan atau koreksi; diperlakukan sebagai "
                       "Turunkan keyakinan.")
    cited = list(dict.fromkeys(f"{r.type}:{r.id}" for c in draft.claims for r in c.refs))
    question = out.data_question
    nxt = "publish"
    claim_bad = {c["claim_id"] for c in bad if c.get("claim_id")}   # claim-level failures: numbers/sources that cannot be verified
    drop: set[str] = set()
    if verdict == CriticVerdict.PERLU_DATA:
        nxt = "stop"
        question = safe_question(conn, v, question)   # only business information the owner can give
    elif attempt == 2 and bad and ops_review.subject(run):   # scenario/plan interpretation: stored numbers must match
        verdict, nxt = CriticVerdict.PERLU_DATA, "stop"
        question = safe_question(conn, v, user_text(f"Angka mana pada hasil hitung tersimpan yang perlu dijelaskan? {bad[0]['detail']}"))
    elif attempt == 2 and claim_bad:   # the failing claims are left out (technical detail stays in the log)
        drop = claim_bad
        log.warning("recommendation run %s: claims left out after the re-check: %s", run["id"],
                    "; ".join(c["detail"] for c in bad if c.get("claim_id"))[:600])
    elif verdict == CriticVerdict.TURUNKAN and attempt == 1:
        nxt = "revise"
    final_status = lower(lower(lower(draft.status, out.status), ceiling),
                         Readiness.UJI_TERBATAS if verdict != CriticVerdict.TERKONFIRMASI else None)
    conn.execute(
        "INSERT INTO reviews (business_id, product_id, version_id, rec_run_id, recommendation_id, attempt, status, "
        "verdict, model_verdict, reasons, findings, deterministic, corrected_claims, objections, evidence_refs, "
        "data_question, model_status) VALUES (%s,%s,%s,%s,%s,%s,'selesai',%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,"
        "%s::jsonb,%s::jsonb,%s::jsonb,%s,%s)",
        (run["business_id"], run["product_id"], run["version_id"], run["id"], rec["id"], attempt, verdict.value,
         out.verdict.value, jdump(reasons), jdump([f.model_dump() for f in out.findings]), jdump(checks),
         jdump(corrected), jdump([o.model_dump(mode="json") for o in out.objections]), jdump(cited), question,
         final_status.value))
    if nxt == "revise":
        return "revise"
    if nxt == "stop":
        set_run(conn, run, "perlu_data", "Bukti belum cukup untuk menerbitkan rekomendasi.",
                question)
        return "selesai"
    kept = [c for c in rec["claims"] if c["claim_id"] not in drop]
    if not kept:   # nothing verifiable is left: a technical hold, the owner retries
        set_run(conn, run, "ditahan", "Pemeriksaan otomatis belum dapat memastikan angka pada draf: " + "; ".join(
            c["detail"] for c in bad if c.get("claim_id"))[:600])
        return "hold"
    assumptions = list(draft.assumptions) + ([f"{len(drop)} klaim dikeluarkan karena angkanya tidak dapat diverifikasi dari data sistem."]
                                             if drop else [])
    save_rec(conn, run, rec["seq"] + 1, "diterbitkan", draft.summary, _mark_corrected(conn, run, kept, verdict != CriticVerdict.TERKONFIRMASI),
             final_status, draft.actions, assumptions)
    set_run(conn, run, "diterbitkan")
    return "selesai"


# ---- U2: the next steps (1-3 proposed experiments, from the stored evidence of the active version) --------------
PLAN_LABEL = "Usulan eksperimen berdasarkan bukti versi ini, bukan fakta dan bukan perintah. Kamu yang memutuskan."


def _plain(s: str) -> bool:
    return 12 <= len(s) <= 240 and not _TECH.search(s) and user_text(s) == s


def _top_reason(rx: list[dict]) -> tuple[dict, int, int, bool] | None:
    """The most frequent reason among doubting/rejecting personas (else among the interested ones): (first reaction
    with that reason, how many share it, how many doubt/reject in total, is_objection). Counted from stored reactions."""
    bad = [r for r in rx if r["attitude"] in ("Menolak", "Ragu")]
    pool = bad or rx
    if not pool:
        return None
    key = lambda r: refs.ws(user_text(r["reason"] or "")).lower()
    n = {}
    for r in pool:
        n[key(r)] = n.get(key(r), 0) + 1
    top = min(pool, key=lambda r: (-n[key(r)], r["attitude"] != "Menolak", r["position"]))
    return top, n[key(top)], len(bad), bool(bad)


def _structured_steps(conn, v: dict, pub) -> list[dict]:
    """Structured Reporting actions of the published recommendation of this content, with refs that are still valid."""
    from .review_roles import RefOut
    out = []
    for i, a in enumerate(pub["actions"] if pub else []):
        if not isinstance(a, dict) or not _plain(str(a.get("what") or "")):
            continue
        rr = [RefOut(**r) for r in a.get("refs") or []]
        if not rr or refs.validate_refs(conn, str(v["business_id"]), str(v["product_id"]), str(v["id"]), rr):
            continue
        g = refs.resolve(conn, str(v["business_id"]), rr[0].type, rr[0].id)
        out.append({"step_id": f"saran_{i}", "what": user_text(a["what"]), "why": user_text(a["why"]),
                    "measure": user_text(a["measure"]), "source": "reporting",
                    "action": {"kind": "evidence", "label": "Lihat bukti"},
                    "evidence": {"type": rr[0].type, "id": rr[0].id, "label": g.get("label") or "Bukti"}})
    return out


def action_plan(conn, v: dict) -> dict:
    """1-3 proposed experiments from the stored evidence of THIS version. First the evidence-based step (a valid
    structured Reporting action, else the most frequent persona objection from the stored reactions); then what is
    still missing (criteria, real test); plain Reporting strings fill what is left. Each step: what, why (evidence
    cited), measure and the action that opens the right screen. Works with no recommendation at all."""
    f = readiness_facts(conn, v)
    run = current_run(conn, v["id"])
    demo = conn.execute("SELECT is_demo FROM businesses WHERE id=%s", (v["business_id"],)).fetchone()["is_demo"]
    rx = [r for r in store.reactions_of(conn, run["id"]) if r["status"] == "ok"] if run else []
    top = _top_reason(rx)
    origin = (rx[0]["origin"] if rx else None) or "Simulasi AI"
    crit, tests = f["criteria"], [t for t in f["tests"] if demo or t["origin"] == "Data Aktual"]
    cap = "Simulasi AI saja tidak menggantikan uji nyata dan tidak cukup untuk Siap Diluncurkan."
    evid = {"type": "reaksi", "id": str(top[0]["id"]), "label": "Tanggapan persona"} if top else None
    obj = ""
    if top and top[3]:
        obj = f"{top[2]} dari {len(rx)} persona ragu atau menolak ({origin})."

    def step(sid, what, why, measure, kind, label, ev=None, source="kesiapan"):
        return {"step_id": sid, "what": what, "why": why, "measure": measure, "source": source,
                "action": {"kind": kind, "label": label}, "evidence": ev}
    lead: list[dict] = []
    gaps: list[dict] = []
    pub = conn.execute(
        "SELECT x.actions FROM recommendations x JOIN recommendation_runs r ON r.id=x.rec_run_id WHERE x.version_id=%s "
        f"AND x.stage='diterbitkan' AND r.content_hash=%s AND {ops_review.NOT_OPS} ORDER BY x.created_at DESC, x.id LIMIT 1",
        (v["id"], v["content_hash"])).fetchone()
    lead += _structured_steps(conn, v, pub)[:2]
    if top and not lead:
        r, shared, _, objection = top
        reason = user_text(r["reason"] or "")[:160].rstrip(" .")
        if objection:
            lead.append(step("keberatan", f"Usulan eksperimen: tawarkan jawaban atas keberatan \"{reason}\" ke beberapa calon pembeli "
                             "sungguhan (ubah harga, takaran, atau penawaran), lalu catat tanggapan mereka.",
                             f"{shared} dari {len(rx)} persona ({origin}) menyebut alasan serupa: \"{reason}\". Ini usulan eksperimen "
                             "dari tanggapan simulasi, bukan fakta pasar.",
                             "Berapa calon pembeli yang tidak lagi ragu setelah keberatan itu dijawab, dibandingkan dengan sikap persona saat analisis ulang.",
                             "evidence", "Lihat bukti", evid))
        else:
            lead.append(step("alasan_minat", f"Usulan eksperimen: periksa ke calon pembeli sungguhan apakah alasan \"{reason}\" juga benar bagi mereka.",
                             f"{shared} dari {len(rx)} persona ({origin}) tertarik dengan alasan serupa: \"{reason}\". "
                             "Ini tanggapan simulasi, bukan fakta pasar.",
                             "Berapa calon pembeli yang menyebut alasan yang sama saat ditanya langsung.", "evidence", "Lihat bukti", evid))
    if not run and not actual_evidence(conn, v):
        gaps.append(step("analisis", "Jalankan analisis persona dan pesaing untuk isi versi ini.",
                         "Belum ada tanggapan persona atau pesaing untuk isi versi ini, jadi belum ada bukti yang bisa dibaca.",
                         "Tanggapan persona dan pembanding muncul di layar analisis.", "analysis", "Ke analisis"))
    if not crit:
        gaps.append(step("kriteria", "Tetapkan kriteria uji: berapa calon pembeli yang diajak bicara dan berapa persen yang harus tertarik.",
                         "Tanpa kriteria tertulis, hasil uji tidak bisa dinilai lolos atau belum.",
                         "Kriteria tercatat (minimal peserta dan persentase tertarik) dan dipakai menilai uji nyata.", "real_test",
                         "Catat kriteria", evid))
    if not tests:
        goal = (f" Targetmu: minimal {crit['min_participants']} peserta dengan {float(crit['min_interested_share']) * 100:g}% tertarik."
                if crit else "")
        gaps.append(step("uji_nyata", "Catat uji nyata: tanyakan ke sejumlah calon pembeli sungguhan apakah mereka tertarik pada versi ini, lalu catat hasilnya.",
                         (obj + " " + cap).strip(), "Jumlah peserta dan jumlah yang tertarik, dibandingkan dengan kriteria." + goal,
                         "real_test", "Catat uji nyata", evid))
    elif crit and not all(t["participants"] >= crit["min_participants"] and t["interested"] >= crit["min_interested_share"] * t["participants"]
                          for t in tests[-1:]):
        t = tests[-1]
        gaps.append(step("uji_ulang", "Perbaiki versi, lalu ulangi uji nyata dengan kriteria yang sama.",
                         f"Uji nyata terakhir: {t['interested']} dari {t['participants']} peserta tertarik, belum memenuhi kriteria. " + obj,
                         "Hasil uji nyata berikutnya dibandingkan dengan kriteria yang sama.", "edit_version", "Edit versi ini", evid))
    steps = lead[:1] + gaps[:2] + lead[1:]
    for i, a in enumerate(pub["actions"] if pub else []):
        a = user_text(a) if isinstance(a, str) else ""
        if len(steps) < 3 and _plain(a) and not re.search(r"uji nyata|kriteria", a, re.I):
            steps.append(step(f"saran_{i}", a, ("Disarankan Reporting Agent dari bukti versi ini. " + obj).strip(),
                              "Catat hasilnya sebagai uji nyata atau lihat perubahan sikap persona pada analisis ulang.", "evidence",
                              "Lihat bukti", evid, "reporting"))
    return {"version_id": str(v["id"]), "label": PLAN_LABEL, "steps": steps[:3], "needs_retest": bool(stale_evidence(conn, v))}


# ---- inputs for providers / the personal export ------------------------------------------------
def _facts(conn, v: dict) -> list[dict]:
    out = []
    for c in retrieval.candidates(conn, v):
        if c["ref_type"] != "hitungan":  # the ORIGINAL text, so a quote can be checked against it
            g = refs.resolve(conn, str(v["business_id"]), c["ref_type"], str(c["ref_id"]))
            out.append({"type": c["ref_type"], "id": str(c["ref_id"]), "origin": c["origin"] or g["origin"],
                        "polarity": c["polarity"], "text": g["text"]})
    return out


def _common(conn, v: dict, run: dict | None = None) -> dict:
    if run and ops_review.subject(run):
        return ops_review.common(conn, v, run)
    crit = _criteria(conn, v["id"])
    ceiling = evaluate_readiness(conn, v, "pemeriksaan", persist=False, assume_review=True)["computed_status"]
    return {"version": store.version_in(v).model_dump(), "facts": _facts(conn, v), "calculations": current_calcs(conn, v),
            "criteria": crit and {"id": str(crit["id"]), "min_participants": crit["min_participants"],
                                  "min_interested_share": str(crit["min_interested_share"]),
                                  "recorded_at": crit["recorded_at"].isoformat()},
            "readiness_ceiling": ceiling}


def reporting_input(conn, v: dict, run: dict) -> ReportingInput:
    return ReportingInput(question=run["question"], **_common(conn, v, run))


def revision_input(conn, v: dict, run: dict, draft: dict, review: dict) -> ReportingRevisionInput:
    return ReportingRevisionInput(question=run["question"], draft={"summary": draft["summary"], "status": draft["model_status"],
                                                                   "claims": draft["claims"], "actions": draft["actions"],
                                                                   "assumptions": draft["assumptions"]},
                                  review={k: review[k] for k in ("verdict", "reasons", "findings", "deterministic",
                                                                 "corrected_claims", "objections", "data_question")},
                                  **_common(conn, v, run))


def critic_input(conn, v: dict, run: dict, rec: dict, attempt: int) -> CriticInput:
    b = str(v["business_id"])
    seen, sources = set(), []
    for c in rec["claims"]:
        for r in c.get("refs", []):
            if (r["type"], r["id"]) not in seen:
                seen.add((r["type"], r["id"]))
                g = refs.resolve(conn, b, r["type"], r["id"])
                if g:
                    sources.append({"type": g["type"], "id": g["id"], "origin": g["origin"], "date": str(g["date"]),
                                    "text": g["text"]})
    cm = _common(conn, v, run)
    return CriticInput(subject=cm.get("subject"), version=cm["version"], draft={"summary": rec["summary"], "status": rec["model_status"],
                                                     "claims": rec["claims"], "actions": rec["actions"],
                                                     "assumptions": rec["assumptions"]},
                       sources=sources, calculations=cm["calculations"], criteria=cm["criteria"],
                       readiness_ceiling=cm["readiness_ceiling"], attempt=attempt)


# ---- starting a chain ---------------------------------------------------------------------------
def active_run(conn, version_id, scenario_id=None, plan_id=None):
    """The running chain of this version, or of this scenario/plan when given (a version chain has neither)."""
    return conn.execute("SELECT * FROM recommendation_runs WHERE version_id=%s AND scenario_id IS NOT DISTINCT FROM %s::uuid "
                        "AND plan_id IS NOT DISTINCT FROM %s::uuid AND status IN ('berjalan','menunggu_pemilik')",
                        (version_id, scenario_id, plan_id)).fetchone()


def close_stale(conn, version_id) -> None:
    """A worker that died in 'berjalan' (or an abandoned personal chain) no longer blocks the version."""
    conn.execute(
        "UPDATE recommendation_runs SET status='gagal', hold_reason=%s, finished_at=now(), updated_at=now() "
        "WHERE version_id=%s AND ((status='berjalan' AND updated_at < now() - make_interval(secs => %s)) "
        "OR (status='menunggu_pemilik' AND updated_at < now() - make_interval(secs => %s)))",
        ("Proses berhenti sebelum selesai; mulai ulang untuk mencoba lagi.", version_id, STALE_REC, PERSONAL_STALE))


def create_run(conn, v: dict, *, mode: str, provider: str | None, model: str | None, question: str | None,
               uid, key=None, idem=None, status="berjalan", hold: str | None = None, scenario_id=None, plan_id=None) -> dict:
    return conn.execute(
        "INSERT INTO recommendation_runs (business_id, product_id, version_id, question, idempotency_key, "
        "idempotency_hash, mode, provider, model, status, hold_reason, finished_at, created_by, scenario_id, plan_id) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s='gagal' THEN now() END,%s,%s,%s) RETURNING *",
        (v["business_id"], v["product_id"], v["id"], question, key, idem, mode, provider, model, status, hold,
         status, uid, scenario_id, plan_id)).fetchone()


def _user_message(run: dict) -> str | None:
    """What the owner reads for a held/failed attempt. Details are in the log; the owner can retry."""
    if run["status"] == "ditahan" or (run["status"] == "gagal" and run["provider"]):
        return "Percobaan ini belum selesai karena gangguan teknis pada pemeriksaan. Tidak ada yang hilang; coba lagi."
    return run["status"] == "gagal" and user_text(run["hold_reason"] or "") or None


def rec_out(conn, run: dict, notice: str | None = None) -> dict:
    recs = conn.execute("SELECT * FROM recommendations WHERE rec_run_id=%s ORDER BY seq", (run["id"],)).fetchall()
    revs = conn.execute("SELECT * FROM reviews WHERE rec_run_id=%s ORDER BY attempt", (run["id"],)).fetchall()
    pub = next((r for r in recs if r["stage"] == "diterbitkan"), None)
    sub = ops_review.subject(run)
    g = sub and refs.resolve(conn, str(run["business_id"]), sub["type"], sub["id"])
    child = sub and sub["type"] == "skenario" and conn.execute("SELECT id FROM whatif_scenarios WHERE parent_id=%s", (sub["id"],)).fetchone()
    return {
        "subject": sub, "stale": bool(g) and not g["current"], "superseded_by": child and str(child["id"]),   # a recalculated scenario or a plan on older data: the interpretation is kept, marked stale
        "plan_id": run["plan_id"] and str(run["plan_id"]),
        "rec_run_id": str(run["id"]), "scenario_id": run["scenario_id"] and str(run["scenario_id"]), "business_id": str(run["business_id"]), "product_id": str(run["product_id"]),
        "version_id": str(run["version_id"]), "status": run["status"], "mode": run["mode"],
        **store.stale_info(run["content_hash"], store.version_hash(conn, run["version_id"])),
        "provider": run["provider"], "model": run["model"], "question": run["question"], "notice": notice,
        "hold_reason": run["hold_reason"] and user_text(run["hold_reason"]),
        "user_message": _user_message(run), "data_question": run["data_question"] and user_text(run["data_question"]), "usage": run["usage"],
        "created_at": run["created_at"], "finished_at": run["finished_at"],
        "published": bool(pub),
        "recommendations": [{"recommendation_id": str(r["id"]), "seq": r["seq"], "stage": r["stage"],
                             "summary": r["summary"], "claims": r["claims"], "model_status": None if sub else r["model_status"],
                             "actions": r["actions"], "assumptions": r["assumptions"],
                             "created_at": r["created_at"],
                             "reviewed": r["stage"] == "diterbitkan"} for r in recs],
        "reviews": [{"review_id": str(r["id"]), "attempt": r["attempt"], "status": r["status"],
                     "verdict": r["verdict"], "model_verdict": r["model_verdict"], "reasons": [user_text(x) for x in r["reasons"]],
                     "findings": [{**f, "issue": user_text(f.get("issue"))} for f in r["findings"]],
                     "deterministic": [{**d, "detail": user_text(d.get("detail"))} for d in r["deterministic"]],
                     "corrected_claims": r["corrected_claims"], "objections": r["objections"],
                     "data_question": r["data_question"] and user_text(r["data_question"]), "model_status": None if sub else r["model_status"],
                     "failure_reason": r["failure_reason"] and user_text(r["failure_reason"]), "completed_at": r["completed_at"]} for r in revs],
    }


# ---- retest comparison --------------------------------------------------------------------------
def _side(conn, v: dict | None):
    if not v:
        return None
    run = store.latest_run(conn, v["id"])  # old evidence stays comparable, flagged when it is not for the current content
    rx = {str(r["persona_id"]): r for r in store.reactions_of(conn, run["id"]) if r["status"] == "ok"} if run else {}
    return {"run": run, "rx": rx, "stale": bool(run and run["content_hash"] != v["content_hash"])}


PROFILE_FIELDS = ("name", "description", "industry", "price", "currency", "unit", "target", "region", "stage")


def compare_versions(conn, p: str, v_old: dict, v_new: dict) -> dict:
    a, b = _side(conn, v_old), _side(conn, v_new)
    diffs = [{"field": f, "old": str(v_old[f]), "new": str(v_new[f])} for f in PROFILE_FIELDS
             if str(v_old[f]) != str(v_new[f])]
    items = []
    for pe in store.personas_of(conn, p):  # same persona_id on both sides: one cohort per product
        pid = str(pe["id"])
        o, n = a["rx"].get(pid), b["rx"].get(pid)

        def side(r):
            return r and {"attitude": r["attitude"], "reason": r["reason"], "origin": r["origin"],
                          "reaction_id": str(r["id"])}
        missing = None if o and n else ("keduanya" if not o and not n else "lama" if not o else "baru")
        att = bool(o and n and o["attitude"] != n["attitude"])
        why = bool(o and n and o["reason"] != n["reason"])
        items.append({"persona_id": pid, "position": pe["position"], "profile": pe["profile"], "old": side(o),
                      "new": side(n), "missing": missing, "attitude_changed": att, "reason_changed": why,
                      "changed": att or why,
                      "unchanged_rejection": bool(o and n and o["attitude"] == n["attitude"] == "Menolak" and not why)})
    return {"product_id": p, "from_version": v_old["version_no"], "to_version": v_new["version_no"],
            "profile_differences": diffs, "personas": items,
            "needs_retest": {"lama": a["stale"], "baru": b["stale"]},
            "origins": {"lama": sorted({r["origin"] for r in a["rx"].values()}),
                        "baru": sorted({r["origin"] for r in b["rx"].values()})},
            "summary": {"changed": sum(1 for i in items if i["changed"]),
                        "unchanged_rejections": sum(1 for i in items if i["unchanged_rejection"]),
                        "missing": sum(1 for i in items if i["missing"])}}
