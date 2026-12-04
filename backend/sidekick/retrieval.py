"""Consultation retrieval over pgvector, scope first.

Order of operations (PRD section 6): the SQL filters business, product, version and "current run" BEFORE the
vector ordering, and negative evidence (rejections, refuting tests) is fetched by its own filtered query,
so top-k can never push a rejection out. Chunks are plain citable records of the active version.

shortcut: embeddings are a deterministic local feature-hash of word tokens (128 dims, signed), not a
semantic model. It matches shared words only (no synonyms, no Indonesian morphology). Upgrade to a real
embedding provider (server-side key, own usage accounting) when consultation questions use different words
than the evidence; only `embed` and the vector size in migration 0008 change.
"""
import hashlib
import json
import math
import re

from . import competitors

OPS_TYPES = ("skenario", "prakiraan", "rencana")   # stored What-If scenarios, forecasts and plans (product-scoped)
_OPS_Q = {"skenario": "SELECT id FROM whatif_scenarios", "prakiraan": "SELECT id FROM sales_forecasts",
          "rencana": "SELECT id FROM ops_plans"}
DIM = 128
NEGATIVE_LIMIT = 20
REVIEW_LIMIT = 60


def embed(text: str) -> list[float]:
    v = [0.0] * DIM
    for tok in re.findall(r"\w+", text.lower()):
        h = hashlib.blake2b(tok.encode(), digest_size=8).digest()
        n = int.from_bytes(h, "big")
        v[n % DIM] += 1.0 if (n >> 40) & 1 else -1.0
    norm = math.sqrt(sum(x * x for x in v))
    if norm == 0:
        v[0], norm = 1.0, 1.0
    return [x / norm for x in v]


def lit(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def ops_current(conn, v: dict) -> list[dict]:
    """The still-current scenarios, forecasts and plans of this product (newest 20 of each kind, checked by refs.resolve:
    a recalculated scenario, or a forecast/plan built on older data, is not retrievable)."""
    from . import refs
    b, out = str(v["business_id"]), []
    for t, q in _OPS_Q.items():
        for r in conn.execute(f"{q} WHERE product_id=%s AND business_id=%s ORDER BY created_at DESC, id DESC LIMIT 20",
                              (v["product_id"], v["business_id"])).fetchall():
            g = refs.resolve(conn, b, t, str(r["id"]))
            if g and g["current"]:
                out.append(g)
    return out


def current_ids(conn, v: dict) -> list:
    """Ids of the only calculations (latest per kind of the current run) and the criteria (newest) that may be
    retrieved or cited in new claims; older ones stay openable, marked superseded (refs.py)."""
    ids = [r["id"] for r in conn.execute(  # run-bound kinds of the current run, and run-less ones (tema)
        "SELECT DISTINCT ON (c.kind) c.id FROM calculations c LEFT JOIN analysis_runs r ON r.id=c.run_id "
        "WHERE c.version_id=%s AND (c.run_id IS NULL OR r.is_current) ORDER BY c.kind, c.created_at DESC, c.id", (v["id"],))]
    crit = conn.execute("SELECT id FROM owner_criteria WHERE version_id=%s ORDER BY recorded_at DESC, id LIMIT 1",
                        (v["id"],)).fetchone()
    tests = [r["id"] for r in conn.execute("SELECT id FROM real_tests WHERE version_id=%s AND content_hash=%s",
                                           (v["id"], v["content_hash"]))]  # tests of older content are not retrievable
    return [str(i) for i in ids + tests + ([crit["id"]] if crit else [])] + [str(g["id"]) for g in ops_current(conn, v)]  # one type: psycopg cannot dump a list of UUID and str


def candidates(conn, v: dict) -> list[dict]:
    """Every citable item of this business/product/version (current analysis run only for run-bound data)."""
    b, p, vid = v["business_id"], v["product_id"], v["id"]
    run = conn.execute("SELECT id FROM analysis_runs WHERE version_id=%s AND is_current", (vid,)).fetchone()
    rid = run["id"] if run else None
    out = []

    def add(t, i, pol, origin, run_id, content):
        out.append({"ref_type": t, "ref_id": i, "polarity": pol, "origin": origin, "run_id": run_id,
                    "content": content[:1500]})
    if rid:
        for o in conn.execute("SELECT e.id, e.origin, o.name, o.url, o.price, o.currency, o.size, o.unit, o.benefit, "
                              "e.snippet, o.business_name, o.product_name, o.kind, o.claims FROM evidence e "
                              "LEFT JOIN competitor_offers o ON o.evidence_id=e.id "
                              "WHERE e.run_id=%s AND e.business_id=%s", (rid, b)):
            add("pesaing", o["id"], "netral", o["origin"], rid,
                "Pesaing " + competitors.card_text(o) if o["business_name"] else
                f"Pesaing {o['name']} harga {o['price']} {o['currency']} {o['size'] or ''} {o['unit'] or ''} "
                f"{o['benefit'] or ''} {o['snippet'] or ''}")
        for x in conn.execute("SELECT x.id, x.origin, x.attitude, x.reason, x.quote, p.profile FROM persona_reactions x "
                              "JOIN personas p ON p.id=x.persona_id WHERE x.run_id=%s AND x.business_id=%s "
                              "AND x.status='ok'", (rid, b)):
            add("reaksi", x["id"], "negatif" if x["attitude"] == "Menolak" else "netral", x["origin"], rid,
                f"Persona {x['profile'].get('label', '')} {x['attitude']}: {x['reason']} {x['quote'] or ''}")
    for c in conn.execute("SELECT id, kind, origin, result, run_id FROM calculations WHERE id = ANY(%s::uuid[]) "
                          "AND (run_id IS NULL OR run_id=%s) AND business_id=%s", (current_ids(conn, v), rid, b)):
        add("hitungan", c["id"], "netral", c["origin"], c["run_id"],
            f"Hitungan {c['kind']} {json.dumps(c['result'], ensure_ascii=False)}")
    # interview messages carry the run they were spoken in; those of a superseded run are not retrieved
    for m in conn.execute("SELECT m.id, m.origin, m.content, m.run_id FROM messages m JOIN conversations c "
                          "ON c.id=m.conversation_id LEFT JOIN analysis_runs r ON r.id=m.run_id "
                          "WHERE c.version_id=%s AND c.business_id=%s AND m.role='persona' "
                          "AND (m.run_id IS NULL OR r.is_current)", (vid, b)):
        add("pesan", m["id"], "netral", m["origin"], m["run_id"], f"Wawancara persona: {m['content']}")
    for h in conn.execute("SELECT h.id, h.statement FROM hypotheses h WHERE h.version_id=%s AND h.business_id=%s "
                            "AND (NOT EXISTS (SELECT 1 FROM hypothesis_messages hm WHERE hm.hypothesis_id=h.id) OR EXISTS ("
                            " SELECT 1 FROM hypothesis_messages hm JOIN messages m ON m.id=hm.message_id"
                            " LEFT JOIN analysis_runs mr ON mr.id=m.run_id"
                            " WHERE hm.hypothesis_id=h.id AND (m.run_id IS NULL OR mr.is_current)))", (vid, b)):
        add("hipotesis", h["id"], "netral", None, None, f"Hipotesis: {h['statement']}")
    crit = conn.execute("SELECT * FROM owner_criteria WHERE version_id=%s ORDER BY recorded_at DESC, id LIMIT 1",
                        (vid,)).fetchone()
    if crit:
        add("kriteria", crit["id"], "netral", None, None,
            f"Kriteria pemilik minimal {crit['min_participants']} peserta, {crit['min_interested_share']} tertarik")
    for t in conn.execute("SELECT * FROM real_tests WHERE version_id=%s AND business_id=%s AND content_hash=%s",
                          (vid, b, v["content_hash"])):
        refuting = t["interested"] * 2 < t["participants"]  # stable, criteria-independent: under half interested
        add("uji_nyata", t["id"], "negatif" if refuting else "mendukung", t["origin"], None,
            f"Uji pasar {t['origin']}: {t['interested']} dari {t['participants']} tertarik {t['notes'] or ''}")
    for g in ops_current(conn, v):   # operations results belong to the product; no run, so never "superseded by a run"
        add(g["type"], g["id"], "netral", None if g["type"] == "skenario" else g["origin"], None, f"{g['label']}: {g['text']}")
    # reviews belong to the product: every version can cite them. Newest REVIEW_LIMIT only; counts come from `tema`.
    for r in conn.execute("SELECT id, origin, role, body, reason_not_buying FROM customer_reviews WHERE product_id=%s "
                          "AND business_id=%s ORDER BY reviewed_on DESC, id LIMIT %s", (p, b, REVIEW_LIMIT)):
        add("ulasan", r["id"], "negatif" if r["reason_not_buying"] else "netral", r["origin"], None,
            f"Ulasan {r['role']}: {r['body']} {('Alasan batal membeli: ' + r['reason_not_buying']) if r['reason_not_buying'] else ''}")
    return out


def sync(conn, v: dict) -> int:
    """Insert chunks for records not chunked yet (append-only; a record's text never changes)."""
    n = 0
    for c in candidates(conn, v):
        r = conn.execute(
            "INSERT INTO retrieval_chunks (business_id, product_id, version_id, run_id, ref_type, ref_id, polarity, "
            "origin, content, embedding) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector) "
            "ON CONFLICT (ref_type, ref_id, version_id) DO NOTHING",
            (v["business_id"], v["product_id"], v["id"], c["run_id"], c["ref_type"], c["ref_id"], c["polarity"],
             c["origin"], c["content"], lit(embed(c["content"]))))
        n += r.rowcount
    return n


_COLS = "c.ref_type, c.ref_id, c.polarity, c.origin, c.content, (c.embedding <=> %(q)s::vector) AS distance"
# the scope predicates come first; the ordering is applied to the already-filtered rows only
_SCOPE = ("FROM retrieval_chunks c LEFT JOIN analysis_runs r ON r.id=c.run_id "
          "WHERE c.business_id=%(b)s AND c.product_id=%(p)s AND c.version_id=%(v)s "
          "AND (c.run_id IS NULL OR r.is_current) "
          "AND (c.ref_type NOT IN ('hitungan', 'kriteria', 'skenario', 'prakiraan', 'rencana', 'uji_nyata') "
          "OR c.ref_id = ANY(%(cur)s::uuid[]))")


def search(conn, v: dict, question: str, k: int = 6) -> list[dict]:
    """Top-k by similarity plus ALL negative evidence (capped), de-duplicated, best match first."""
    args = {"b": v["business_id"], "p": v["product_id"], "v": v["id"], "q": lit(embed(question)),
            "cur": current_ids(conn, v)}
    top = conn.execute(f"SELECT {_COLS} {_SCOPE} ORDER BY c.embedding <=> %(q)s::vector LIMIT {int(k)}", args).fetchall()
    neg = conn.execute(f"SELECT {_COLS} {_SCOPE} AND c.polarity='negatif' ORDER BY c.embedding <=> %(q)s::vector "
                       f"LIMIT {NEGATIVE_LIMIT}", args).fetchall()
    seen, out = set(), []
    for row in top + neg:
        key = (row["ref_type"], str(row["ref_id"]))
        if key not in seen:
            seen.add(key)
            out.append({**row, "ref_id": str(row["ref_id"])})
    return sorted(out, key=lambda r: r["distance"])
