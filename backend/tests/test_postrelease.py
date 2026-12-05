"""T5a: F08 release record + imports, F09 reviews/themes/form. U04 (real review rows), U06, U08 (import part).

Real local Postgres through the real HTTP app. The Customer Feedback / Reporting / Critic answers are controlled
responses (httpx.MockTransport): no network, keys or paid calls.
"""
import csv
import io
import json
import threading
import uuid
from datetime import date, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import PRODUCT, register
from helpers_ai import SETTINGS
from helpers_review import ReviewNet, calc, good_draft
from sidekick import feedback, ingest
from sidekick.app import create_app
from sidekick.config import Settings
from test_analysis import COFFEE, base, demo_workspace, product, sql, start
from test_review import critic_says, rec

TODAY = date.today()
SUP = {**PRODUCT, "stage": "Sudah dijual", "name": "Sup labu beku", "description": "Sup labu beku siap panas",
       "industry": "F&B", "price": "32000", "unit": "per kemasan", "target": "Keluarga pekerja"}


def day(n):
    return str(TODAY - timedelta(days=n))


@pytest.fixture
def net():
    return ReviewNet()


@pytest.fixture
def live(db, tmp_path, net):
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": net.provider})
    with TestClient(app) as c:
        c.app_ = app
        yield c


@pytest.fixture
def bare(db, tmp_path):
    app = create_app(db.app_url, [], tmp_path / "o", settings=Settings())
    with TestClient(app) as c:
        yield c


def pb(a, pid):
    return f"/businesses/{a['bid']}/products/{pid}"


def csv_bytes(head, rows, delim=","):
    out = io.StringIO()
    w = csv.writer(out, delimiter=delim)
    w.writerow(head)
    w.writerows(rows)
    return out.getvalue().encode("utf-8")


def imp(c, a, pid, data, kind="transaksi", confirm=True, fmt="csv"):
    r = c.post(f"{pb(a, pid)}/imports/{'confirm' if confirm else 'preview'}?kind={kind}&format={fmt}", content=data,
               headers={**a["h"], "Content-Type": "application/octet-stream"})
    return r


def manual(c, a, pid, rows, kind="ulasan", confirm=True):
    return c.post(f"{pb(a, pid)}/imports/{'confirm' if confirm else 'preview'}?kind={kind}", json={"rows": rows}, headers=a["h"])


def count(db, table, pid):
    return sql(db, f"SELECT count(*) FROM {table} WHERE product_id=%s", pid)[0][0]


def tx_file(rows):
    return csv_bytes(["id_transaksi", "tanggal", "varian", "jumlah", "satuan", "harga_satuan"], rows)


KEYWORDS = {"segel": "segel", "bocor": "segel", "mahal": "harga", "harga": "harga", "kemasan": "kemasan",
            "kirim": "pengiriman", "terlambat": "pengiriman"}


def tag_by_keywords(payload, impact="tinggi", hyps=None):
    items = []
    for r in payload["reviews"]:
        low = f"{r['text']} {r['reason_not_buying'] or ''}".lower()
        themes = sorted({t for k, t in KEYWORDS.items() if k in low})
        items.append({"review_id": r["review_id"], "themes": [{"theme": t, "impact": impact if t == "segel" else "tidak diketahui",
                                                                 "reason": f"Teks menyebut {t}"} for t in themes]})
    return json.dumps({"items": items, "hypotheses": hyps(payload) if hyps else []})


def analyze(c, a, pid, **kw):
    return c.post(f"{pb(a, pid)}/reviews/analyze", headers=a["h"], **kw)


def themes(c, a, pid, **q):
    r = c.get(f"{pb(a, pid)}/themes", params=q, headers=a["h"])
    assert r.status_code == 200, r.text
    return r.json()


# ======================================================================================================
# 1. structure: variants, release, RLS
# ======================================================================================================
def test_variant_identity_survives_a_new_version(live, db):
    a = register(live)
    pid = product(live, a, {**COFFEE, "variants": [{"name": "Besar"}, {"name": "Kecil"}]})
    r = live.put(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"], json={
        **COFFEE, "price": "52000", "base_version": 1, "variants": [{"name": "  besar "}, {"name": "Jumbo"}]})
    assert r.status_code == 200, r.text
    rows = sql(db, "SELECT v.version_no, x.name, x.product_variant_id "
               "FROM variants x JOIN product_versions v ON v.id=x.version_id WHERE v.product_id=%s ORDER BY 1, 2", pid)
    by = {(n, name.strip().lower()): vid for n, name, vid in rows}
    assert by[(1, "besar")] == by[(2, "besar")]          # same identity across versions even with different spelling
    assert by[(1, "kecil")] != by[(2, "jumbo")]
    assert len({v for v in by.values()}) == 3


def test_sold_product_starts_with_its_v1_and_a_prerelease_product_keeps_its_ids_when_marked(live, db):
    a = register(live)
    sold = product(live, a, SUP)
    rel = live.get(f"{pb(a, sold)}/release", headers=a["h"]).json()
    assert rel["released"] and rel["release"]["version_no"] == 1 and rel["release"]["how"] == "awal"
    b = register(live)
    pid = product(live, b, COFFEE)  # prerelease
    assert live.get(f"{pb(b, pid)}/release", headers=b["h"]).json()["released"] is False
    # a test and a hypothesis exist before the release
    t = live.post(f"{pb(b, pid)}/versions/1/real-tests", headers=b["h"], json={
        "observed_on": day(0), "participants": 10, "interested": 6, "origin": "Data Aktual"})
    assert t.status_code == 201
    assert start(live, b, pid).status_code == 202
    add_hyp(db, pid, "Kemasan tahan bocor")
    hyp_before = sql(db, "SELECT id FROM hypotheses WHERE product_id=%s", pid)
    r = live.post(f"{pb(b, pid)}/release", json={"version_no": 1}, headers=b["h"])
    assert r.status_code == 200 and r.json()["release"]["how"] == "ditandai" and r.json()["release"]["version_no"] == 1
    assert live.post(f"{pb(b, pid)}/release", json={"version_no": 1}, headers=b["h"]).status_code == 200  # idempotent
    assert count_rows(db, "product_releases", pid) == 1
    assert sql(db, "SELECT id FROM hypotheses WHERE product_id=%s", pid) == hyp_before
    assert count_rows(db, "real_tests", pid) == 1
    assert sql(db, "SELECT count(*) FROM products WHERE id=%s", pid)[0][0] == 1  # still the same product id
    assert live.post(f"{pb(b, pid)}/release", json={"version_no": 9}, headers=b["h"]).status_code == 404


def add_hyp(db, pid, text):
    sql(db, "INSERT INTO hypotheses (business_id, product_id, version_id, run_id, statement, created_by) "
            "SELECT v.business_id, v.product_id, v.id, r.id, %s, v.created_by FROM product_versions v "
            "JOIN analysis_runs r ON r.version_id=v.id AND r.is_current WHERE v.product_id=%s", text, pid)


def count_rows(db, table, pid):
    return sql(db, f"SELECT count(*) FROM {table} WHERE product_id=%s", pid)[0][0]


NEW_TABLES = ["product_variants", "product_releases", "product_data_revisions", "data_imports", "import_rows",
              "transactions", "stock_snapshots", "confirmed_supply", "review_form_links", "customer_reviews",
              "review_themes", "review_analyses", "review_analysis_items", "review_theme_assignments", "hypothesis_matches"]


def test_every_new_table_has_rls_forced_and_the_api_role_cannot_delete_or_rewrite_evidence(db):
    rows = dict(sql(db, "SELECT relname, relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname = ANY(%s)", NEW_TABLES))
    assert set(rows) == set(NEW_TABLES) and all(rows.values())
    for t in NEW_TABLES:
        g = {p for (p,) in sql(db, "SELECT privilege_type FROM information_schema.role_table_grants WHERE grantee='sidekick_app' "
                                   "AND table_name=%s", t)}
        assert "DELETE" not in g and "TRUNCATE" not in g, t
        assert "UPDATE" not in g, t  # only column-level UPDATE grants (revision counter, link revocation, theme cost)
    cols = {(t, c) for t, c in sql(db, "SELECT table_name, column_name FROM information_schema.column_privileges "
                                       "WHERE grantee='sidekick_app' AND privilege_type='UPDATE' AND table_name = ANY(%s)", NEW_TABLES)}
    assert cols <= {("product_data_revisions", "revision"), ("product_data_revisions", "updated_at"),
                    ("review_form_links", "revoked_at"), ("review_themes", "cost"), ("review_themes", "cost_currency")}


# ======================================================================================================
# 2. import: preview, errors, confirm, duplicates, limits
# ======================================================================================================
def test_preview_writes_nothing_and_reports_row_level_errors_with_numbers(live, db):
    a = register(live)
    pid = product(live, a, {**SUP, "variants": [{"name": "Isi 2"}]})
    data = tx_file([
        ["T1", "2026-12-01", "", "10", "kemasan", "32000"],             # row 2 ok
        ["T2", "31/02/2026", "", "5", "kemasan", "32000"],              # row 3 date that does not exist
        ["T3", "2026-12-01", "", "abc", "kemasan", "32000"],            # row 4 number
        ["T4", "2026-12-01", "Isi 9", "5", "kemasan", "32000"],         # row 5 unknown variant
        ["T5", "2026-12-01", "", "5", "liter", "32000"],                # row 6 unit
        ["T6", "2999-01-01", "", "5", "kemasan", "32000"],              # row 7 future
        ["T7", "01/12/2026", "isi 2", "1.234,5", "kemasan", "Rp32.000"],  # row 8 ok: Indonesian number, variant case-insens.
        ["T8", "2026-12-01", "", "-3", "kemasan", "32000"],             # row 9 negative
        ["T1", "2026-12-01", "", "10", "kemasan", "32000"],             # row 10 repeats an id in the file
        ["T9", "2026-12-01", "", "0", "kemasan", "32000"],              # row 11 unconfirmed zero
    ])
    r = imp(live, a, pid, data, confirm=False)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["written"] is False and (j["accepted"], j["duplicate"], j["rejected"]) == (2, 1, 7), j
    bad = {x["row"]: x["reason"] for x in j["rows"] if x["status"] == "ditolak"}
    assert set(bad) == {3, 4, 5, 6, 7, 9, 11}
    assert "tidak ada di kalender" in bad[3] and "bukan angka" in bad[4] and "Varian" in bad[5]
    assert "Satuan" in bad[6] and "masa depan" in bad[7] and "negatif" in bad[9] and "nol_terkonfirmasi" in bad[11]
    assert {x["row"] for x in j["rows"] if x["status"] == "duplikat"} == {10}
    for t in ("transactions", "data_imports"):
        assert count_rows(db, t, pid) == 0, t  # a preview never writes
    assert sql(db, "SELECT count(*) FROM product_data_revisions WHERE product_id=%s", pid)[0][0] == 0


def test_indonesian_numbers_and_dates_parse(db):
    from decimal import Decimal
    cases = {"1.234,5": "1234.5", "1.234": "1234", "12,5": "12.5", "1,234.5": "1234.5", "1.234.567": "1234567", "0,75": "0.75",
             "Rp32.000": "32000", "7": "7", "3.5": "3.5", "1,234,567": "1234567"}
    for s, want in cases.items():
        assert ingest.parse_number(s) == Decimal(want), s
    for bad in ("abc", "1.2.3,4,5x", ""):
        with pytest.raises(ValueError):
            ingest.parse_number(bad)
    today = date(2026, 12, 3)
    assert ingest.parse_date("3 Desember 2026", today) == date(2026, 12, 3)
    assert ingest.parse_date("03-12-2026", today) == date(2026, 12, 3)
    with pytest.raises(ValueError):
        ingest.parse_date("2026-12-04", today)


def test_confirm_counts_and_the_same_file_twice_leaves_unique_transactions_unchanged(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    data = tx_file([["T1", day(3), "", "10", "kemasan", "32000"], ["T2", day(2), "", "12", "kemasan", "32000"],
                    ["T3", "bukan tanggal", "", "1", "kemasan", "32000"]])
    r = imp(live, a, pid, data)
    assert r.status_code == 200 and (r.json()["accepted"], r.json()["duplicate"], r.json()["rejected"]) == (2, 0, 1)
    assert count(db, "transactions", pid) == 2
    r2 = imp(live, a, pid, data)
    assert (r2.json()["accepted"], r2.json()["duplicate"], r2.json()["rejected"]) == (0, 2, 1)
    assert count(db, "transactions", pid) == 2
    hist = live.get(f"{pb(a, pid)}/imports", headers=a["h"]).json()["imports"]
    assert [(h["accepted"], h["duplicate"]) for h in hist] == [(0, 2), (2, 0)]
    one = live.get(f"{pb(a, pid)}/imports/{r.json()['import_id']}", headers=a["h"]).json()
    assert {x["row"]: x["status"] for x in one["rows"]} == {2: "diterima", 3: "diterima", 4: "ditolak"}
    assert sql(db, "SELECT count(DISTINCT file_hash) FROM data_imports WHERE product_id=%s", pid)[0][0] == 1


def test_overlapping_files_and_identical_sales_without_ids(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    same = [day(5), "", "3", "kemasan", "32000"]
    f1 = tx_file([["", *same], ["", *same], ["", day(4), "", "7", "kemasan", "32000"]])   # two identical sales are both real
    assert imp(live, a, pid, f1).json()["accepted"] == 3 and count(db, "transactions", pid) == 3
    assert imp(live, a, pid, f1).json()["duplicate"] == 3 and count(db, "transactions", pid) == 3
    f2 = tx_file([["", *same], ["", day(4), "", "7", "kemasan", "32000"], ["", day(1), "", "9", "kemasan", "32000"]])  # overlaps f1
    r = imp(live, a, pid, f2).json()
    assert (r["accepted"], r["duplicate"]) == (1, 2) and count(db, "transactions", pid) == 4
    f3 = tx_file([["", *same], ["", *same], ["", *same]])  # a third identical sale: genuinely new
    assert imp(live, a, pid, f3).json()["accepted"] == 1 and count(db, "transactions", pid) == 5


def test_concurrent_double_confirm_is_safe(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    data = tx_file([[f"C{i}", day(2), "", "4", "kemasan", "32000"] for i in range(40)])
    out = []

    def go():
        out.append(imp(live, a, pid, data).json())
    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(o["accepted"] for o in out) == [0, 0, 0, 40] and sorted(o["duplicate"] for o in out) == [0, 40, 40, 40]
    assert count(db, "transactions", pid) == 40


def test_excel_import_rejects_formulas_and_text_formula_injection_is_neutralised(live, db):
    from openpyxl import Workbook
    a = register(live)
    pid = product(live, a, SUP)
    wb = Workbook()
    ws = wb.active
    ws.append(["id_transaksi", "tanggal", "jumlah", "satuan"])
    ws.append(["X1", date.today() - timedelta(days=2), 5, "kemasan"])        # real date cell, numeric cell
    ws.append(["X2", date.today() - timedelta(days=2), "=1+1", "kemasan"])    # formula in a number column
    ws.append(["X3", date.today() - timedelta(days=2), "1.250,5", "kemasan"])
    out = io.BytesIO()
    wb.save(out)
    r = imp(live, a, pid, out.getvalue(), fmt="xlsx").json()
    assert (r["accepted"], r["rejected"]) == (2, 1) and [x["row"] for x in r["rows"] if x["status"] == "ditolak"] == [3]
    assert "rumus" in next(x["reason"] for x in r["rows"] if x["row"] == 3)
    # review text that a spreadsheet would run as a formula is stored with a leading apostrophe
    rv = manual(live, a, pid, [{"id_ulasan": "F1", "tanggal": day(1), "ulasan": "=HYPERLINK(\"http://x\")"},
                               {"id_ulasan": "F2", "tanggal": day(1), "ulasan": "-2+3 enak sekali"},
                               {"id_ulasan": "F3", "tanggal": day(1), "ulasan": "biasa saja", "sumber": "=cmd|' /C calc'!A0"}])
    assert rv.json()["accepted"] == 3
    rows = {s: (b, src) for s, b, src in sql(db, "SELECT source_id, body, source FROM customer_reviews WHERE product_id=%s", pid)}
    assert rows["F1"][0].startswith("'") and rows["F2"][0].startswith("'-2") and rows["F3"][1].startswith("'")


def test_limits_and_unreadable_files_are_refused_with_a_message(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    big = b"tanggal,jumlah\n" + b"2026-01-01,1\n" * 200_000
    r = imp(live, a, pid, big)
    assert r.status_code == 413 and "terlalu besar" in r.json()["message"]
    many = csv_bytes(["tanggal", "jumlah"], [[day(1), "1"]] * (ingest.MAX_ROWS + 1))
    assert imp(live, a, pid, many).status_code == 422
    r = imp(live, a, pid, csv_bytes(["foo", "bar"], [["1", "2"]]))
    assert r.status_code == 422 and "Kolom 'tanggal' tidak ada" in r.json()["message"]
    assert imp(live, a, pid, b"bukan xlsx", fmt="xlsx").status_code == 422
    assert imp(live, a, pid, b"\xff\xfe\x00bad", fmt="csv").status_code == 422
    assert imp(live, a, pid, b"", fmt="csv").status_code == 422
    assert imp(live, a, pid, tx_file([]), kind="bukan_jenis").status_code == 422
    assert manual(live, a, pid, [], kind="ulasan").status_code == 422
    assert count(db, "transactions", pid) == 0


def test_downloadable_examples_round_trip_through_preview(live):
    a = register(live)
    pid = product(live, a, SUP)
    for kind in ("transaksi", "ulasan"):
        for fmt in ("csv", "xlsx"):
            r = live.get(f"{pb(a, pid)}/import-template", params={"kind": kind, "format": fmt}, headers=a["h"])
            assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
            j = imp(live, a, pid, r.content, kind=kind, confirm=False, fmt=fmt)
            assert j.status_code == 200, (kind, fmt, j.text)
            # the example rows carry dates in the past; every row must be readable (no example row is rejected for format)
            assert j.json()["rejected"] == 0, (kind, fmt, j.json())


def test_semicolon_csv_with_indonesian_decimals(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    data = "tanggal;jumlah;harga\n01/12/2026;1.234,5;32.000\n".encode()
    r = imp(live, a, pid, data).json()
    assert r["accepted"] == 1
    assert sql(db, "SELECT units, unit_price FROM transactions WHERE product_id=%s", pid)[0] == (pytest.approx(1234.5), 32000)


# ======================================================================================================
# 3. masking, dedupe, review keys
# ======================================================================================================
def test_masking_strips_emails_phones_handles_urls_and_name_columns_and_keeps_the_row_reference(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    raw = ("Hubungi saya budi@contoh.id atau 0812-3456-7890 / +62 812 3456 7890, IG @budi_s, lihat https://x.id/foto "
           "dan www.toko.com/a. Salam, Budi Santoso. Segelnya bocor.")
    r = manual(live, a, pid, [{"id_ulasan": "M1", "tanggal": day(1), "ulasan": raw, "nama": "Budi Santoso", "email": "budi@contoh.id",
                               "telepon": "081234567890"}])
    assert r.json()["accepted"] == 1
    body, row_ref, imp_id = sql(db, "SELECT body, row_ref, import_id FROM customer_reviews WHERE product_id=%s", pid)[0]
    for leak in ("budi@", "0812", "812 3456", "@budi", "https", "x.id", "www.", "Budi", "Santoso", "081234567890"):
        assert leak.lower() not in body.lower(), (leak, body)
    assert "Segelnya bocor" in body and "[email]" in body and "[telepon]" in body and "[akun]" in body and "[tautan]" in body
    assert row_ref == f"{imp_id}#2"  # the original row stays reachable
    dump = " ".join(str(x) for t in ("customer_reviews", "import_rows", "data_imports")
                    for row in sql(db, f"SELECT * FROM {t} WHERE business_id=%s", a["bid"]) for x in row)
    assert "Budi" not in dump and "budi@" not in dump and "0812" not in dump


def test_dedupe_by_source_id_and_import_ref_but_similar_text_is_listed_not_merged(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    r1 = manual(live, a, pid, [{"id_ulasan": "A1", "sumber": "tokopedia", "tanggal": day(3), "ulasan": "Segel kemasan bocor waktu sampai"}])
    assert r1.json()["accepted"] == 1
    # same (source, id): duplicate; same id in ANOTHER source: a different review
    r2 = manual(live, a, pid, [{"id_ulasan": "A1", "sumber": "tokopedia", "tanggal": day(3), "ulasan": "teks diedit"},
                               {"id_ulasan": "A1", "sumber": "shopee", "tanggal": day(3), "ulasan": "Segel kemasan bocor waktu sampai"}])
    assert (r2.json()["accepted"], r2.json()["duplicate"]) == (1, 1) and count(db, "customer_reviews", pid) == 2
    # rows without an id: the same file again is the same import reference; identical text elsewhere is another buyer
    f = csv_bytes(["tanggal", "ulasan"], [[day(2), "Pengiriman terlambat dua hari"]])
    assert imp(live, a, pid, f, kind="ulasan").json()["accepted"] == 1
    assert imp(live, a, pid, f, kind="ulasan").json()["duplicate"] == 1
    f2 = csv_bytes(["tanggal", "ulasan"], [[day(2), "Pengiriman terlambat dua hari"]])  # identical bytes: same hash/ref -> duplicate
    assert imp(live, a, pid, f2, kind="ulasan").json()["duplicate"] == 1
    other = csv_bytes(["id_ulasan", "tanggal", "ulasan"], [["Z9", day(2), "Pengiriman terlambat dua hari!"]])
    assert imp(live, a, pid, other, kind="ulasan").json()["accepted"] == 1
    assert count(db, "customer_reviews", pid) == 4
    sim = live.get(f"{pb(a, pid)}/reviews/similar", headers=a["h"]).json()["pairs"]
    texts = {(p["a"]["text"], p["b"]["text"]) for p in sim}
    assert ("Segel kemasan bocor waktu sampai", "Segel kemasan bocor waktu sampai") in texts
    assert any(p["similarity"] >= 0.9 and "Pengiriman" in p["a"]["text"] for p in sim)
    assert count(db, "customer_reviews", pid) == 4  # listing never merges


def test_review_text_and_reason_limits(live):
    a = register(live)
    pid = product(live, a, SUP)
    r = manual(live, a, pid, [{"id_ulasan": "L1", "tanggal": day(1), "ulasan": "x" * 2001}, {"id_ulasan": "L2", "tanggal": day(1)},
                              {"id_ulasan": "L3", "tanggal": day(1), "ulasan": "ok", "peran": "tetangga"}])
    assert r.json()["rejected"] == 3
    reasons = [x["reason"] for x in r.json()["rows"]]
    assert any("terlalu panjang" in x for x in reasons) and any("sama-sama kosong" in x for x in reasons) and any("Peran" in x for x in reasons)


# ======================================================================================================
# 4. public form
# ======================================================================================================
def make_link(c, a, pid):
    r = c.post(f"{pb(a, pid)}/review-links", json={"label": "Meja kasir"}, headers=a["h"])
    assert r.status_code == 201, r.text
    return r.json()


def test_form_link_gets_a_small_escaped_form_and_stores_masked_data_aktual_reviews(live, db):
    a = register(live)
    pid = product(live, a, {**SUP, "name": "Sup <b>labu</b> & jagung"})
    lk = make_link(live, a, pid)
    g = live.get(lk["path"])
    assert g.status_code == 200 and g.headers["content-type"].startswith("text/html")
    assert "&lt;b&gt;labu&lt;/b&gt; &amp; jagung" in g.text and "<b>labu</b>" not in g.text and "<form" in g.text
    assert "frame-ancestors" not in g.headers["content-security-policy"] and "default-src 'none'" in g.headers["content-security-policy"]
    p = live.post(lk["path"], content="peran=calon+pembeli&ulasan=Segel+bocor.+Telp+0812-3456-7890&alasan=Mahal+%3Cscript%3E",
                  headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert p.status_code == 200 and "Terima kasih" in p.text
    row = sql(db, "SELECT role, body, reason_not_buying, origin, source, reviewed_on, row_ref FROM customer_reviews WHERE product_id=%s", pid)[0]
    assert row[0] == "calon pembeli" and "0812" not in row[1] and "[telepon]" in row[1]
    assert row[2] == "Mahal <script>"  # stored as text; every output escapes (JSON API, HTML form never echoes it)
    assert row[3] == "Data Aktual" and row[4] == "formulir" and row[6].startswith("formulir:")
    assert sql(db, "SELECT revision FROM product_data_revisions WHERE product_id=%s", pid)[0][0] == 1
    links = live.get(f"{pb(a, pid)}/review-links", headers=a["h"]).json()["links"]
    assert links[0]["submissions"] == 1 and "token" not in json.dumps(links)


def test_form_in_a_demo_business_stores_data_demo(live, db):
    a = register(live)
    bid = demo_workspace(db, live, a)
    pid = product(live, a, {**SUP, "stage": "Prarilis"}, bid=bid)
    h = a["h"]
    lk = live.post(f"/businesses/{bid}/products/{pid}/review-links", json={}, headers=h).json()
    assert live.post(lk["path"], content="peran=pelanggan&ulasan=Enak", headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 200
    assert sql(db, "SELECT origin FROM customer_reviews WHERE product_id=%s", pid) == [("Data Demo",)]


def test_form_token_can_only_submit_it_cannot_read_and_revocation_closes_it(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    lk = make_link(live, a, pid)
    tok = lk["token"]
    # the token is not a session: no data route accepts it
    for path in (pb(a, pid) + "/reviews", pb(a, pid) + "/themes", f"/businesses/{a['bid']}", pb(a, pid) + "/sources"):
        assert live.get(path, headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    # in the database the API role without a user sees nothing, and cannot write around the function
    with psycopg.connect(db.app_url) as c:
        assert c.execute("SELECT count(*) FROM customer_reviews").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM review_form_links").fetchone()[0] == 0
        with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.RaiseException)):
            c.execute("INSERT INTO customer_reviews (business_id, product_id, source, source_id, role, reviewed_on, body, origin, row_ref) "
                      "VALUES (%s,%s,'x','y','pelanggan',current_date,'z','Data Aktual','r')", (a["bid"], pid))
        c.rollback()
    live.post(lk["path"], content="ulasan=ok", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert count(db, "customer_reviews", pid) == 1
    assert live.post(f"{pb(a, pid)}/review-links/{lk['link_id']}/revoke", headers=a["h"]).status_code == 200
    assert live.post(f"{pb(a, pid)}/review-links/{lk['link_id']}/revoke", headers=a["h"]).status_code == 200  # idempotent
    assert live.get(lk["path"]).status_code == 404
    assert live.post(lk["path"], content="ulasan=ok", headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 404
    assert live.get("/f/token-yang-tidak-ada").status_code == 404
    assert count(db, "customer_reviews", pid) == 1
    with psycopg.connect(db.admin_url, autocommit=True) as c:  # a revoked link cannot be revived
        with pytest.raises(psycopg.errors.RaiseException):
            c.execute("UPDATE review_form_links SET revoked_at=NULL WHERE id=%s", (lk["link_id"],))


def test_form_is_rate_limited_size_limited_and_spam_safe(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    lk = make_link(live, a, pid)
    fh = {"Content-Type": "application/x-www-form-urlencoded"}
    big = live.post(lk["path"], content="ulasan=" + "a" * 9000, headers=fh)
    assert big.status_code == 413
    assert live.post(lk["path"], content="ulasan=" + "a" * 1001, headers=fh).status_code == 422
    assert live.post(lk["path"], content="ulasan=", headers=fh).status_code == 422
    assert live.post(lk["path"], content="ulasan=bagus&website=http://spam.example", headers=fh).status_code == 200  # honeypot: not stored
    assert count(db, "customer_reviews", pid) == 0
    codes = [live.post(lk["path"], content=f"ulasan=enak+{i}", headers=fh).status_code for i in range(8)]
    assert codes.count(200) + codes.count(429) == 8 and 429 in codes
    stored = count(db, "customer_reviews", pid)
    assert 1 <= stored <= 5
    # the database caps one link too, whatever the process does
    with psycopg.connect(db.app_url) as c:
        h = __import__("hashlib").sha256(lk["token"].encode()).hexdigest()
        res = [c.execute("SELECT submit_review_form(%s,'pelanggan','spam',NULL,current_date)", (h,)).fetchone()[0] for _ in range(35)]
        c.commit()
    assert "terlalu_banyak" in res and res.count("ok") <= 30


# ======================================================================================================
# 5. Customer Feedback Agent, themes, U06, U04, U08
# ======================================================================================================
def test_u06_one_review_with_two_themes_imported_twice_plus_a_reason_reconciles_to_two_unique_inputs(live, net, db):
    a = register(live)
    pid = product(live, a, SUP)
    row = {"id_ulasan": "U6-1", "sumber": "marketplace", "tanggal": day(4), "peran": "pelanggan",
           "ulasan": "Kemasan penyok dan pengiriman terlambat"}
    assert manual(live, a, pid, [row]).json()["accepted"] == 1
    assert manual(live, a, pid, [row]).json()["duplicate"] == 1                       # imported again with the same origin id
    rr = manual(live, a, pid, [{"id_ulasan": "U6-2", "sumber": "formulir", "tanggal": day(2), "peran": "calon pembeli",
                                "alasan_batal": "Harga mahal"}])
    assert rr.json().get("accepted") == 1, rr.text   # a reason for not buying
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    r = analyze(live, a, pid)
    assert r.status_code == 200 and r.json()["covered"] == 2, r.text
    t = themes(live, a, pid)
    assert t["unique_total"] == 2 and t["duplicates_dropped"] == 0
    assert t["totals"] == {"kemasan": 1, "pengiriman": 1, "harga": 1}                   # one review counts once per theme
    assert t["role_totals"] == {"pelanggan": 1, "calon pembeli": 1}
    assert t["by_role"] == {"pelanggan": {"kemasan": 1, "pengiriman": 1}, "calon pembeli": {"harga": 1}}
    assert sum(t["role_totals"].values()) == t["unique_total"] == count(db, "customer_reviews", pid)
    assert t["period"] == [day(4), day(2)] and t["unanalysed_in_period"] == 0
    # per-period: narrowing the period narrows every count
    narrow = themes(live, a, pid, start=day(2), end=day(2))
    assert narrow["unique_total"] == 1 and narrow["totals"] == {"harga": 1} and narrow["role_totals"] == {"calon pembeli": 1}
    role_filter = live.get(f"{pb(a, pid)}/reviews", params={"role": "calon pembeli"}, headers=a["h"]).json()
    assert role_filter["total"] == 1 and role_filter["reviews"][0]["themes"][0]["theme"] == "harga"
    assert net.calls["feedback"] == 1                                                    # themes work with no hypothesis


def test_analysis_contract_failures_unconfigured_provider_and_unanalysed_reviews_stay_visible(live, net, bare, db):
    a = register(live)
    pid = product(live, a, SUP)
    manual(live, a, pid, [{"id_ulasan": "C1", "tanggal": day(2), "ulasan": "Segel bocor"}])
    # unknown review id: nothing stored, an honest 502, the review stays visible and unanalysed
    net.hooks["feedback"] = lambda p: json.dumps({"items": [{"review_id": str(uuid.uuid4()), "themes": []}]})
    r = analyze(live, a, pid)
    assert r.status_code == 502 and r.json()["code"] == "contract_error"
    t = themes(live, a, pid)
    assert t["unique_total"] == 0 and t["reviews_in_period"] == 1 and t["unanalysed_in_period"] == 1
    assert t["analysis"]["status"] == "gagal" and "kontrak" in t["analysis"]["failure_reason"]
    rv = live.get(f"{pb(a, pid)}/reviews", headers=a["h"]).json()["reviews"]
    assert rv[0]["analysed"] is False and rv[0]["text"] == "Segel bocor"
    # a theme listed twice for one review counts once
    net.hooks["feedback"] = lambda p: json.dumps({"items": [{"review_id": p["reviews"][0]["review_id"], "themes": [
        {"theme": "Segel", "impact": "tinggi", "reason": "a"}, {"theme": " segel ", "impact": "rendah", "reason": "b"}]}]})
    assert analyze(live, a, pid).status_code == 200
    assert themes(live, a, pid)["totals"] == {"segel": 1}
    # no provider configured: honest state, reviews unaffected
    b = register(bare)
    bpid = product(bare, b, SUP)
    manual(bare, b, bpid, [{"id_ulasan": "C1", "tanggal": day(2), "ulasan": "Segel bocor"}])
    r = analyze(bare, b, bpid)
    assert r.status_code == 503 and r.json()["code"] == "provider_unavailable" and "belum dikonfigurasi" in r.json()["message"]
    tb = themes(bare, b, bpid)
    assert tb["provider"]["available"] is False and tb["reviews_in_period"] == 1 and tb["unanalysed_in_period"] == 1
    assert analyze(live, a, pid).json()["status"] == "tidak_ada"                          # nothing left to analyse


def test_unknown_impact_is_marked_and_context_is_requested(live, net):
    a = register(live)
    pid = product(live, a, SUP)
    manual(live, a, pid, [{"id_ulasan": "I1", "tanggal": day(2), "ulasan": "Pengiriman terlambat"}])
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    r = analyze(live, a, pid).json()
    assert "Dampak belum diketahui" in r["context_request"]
    pr = themes(live, a, pid)["priorities"][0]
    assert pr["theme"] == "pengiriman" and pr["impact"] == "tidak diketahui" and pr["impact_unknown"] == 1


def test_hypothesis_states_with_evidence_both_ways_and_python_only_lowers(live, net, db):
    a = register(live)
    pid = product(live, a, SUP)
    assert start(live, a, pid).status_code == 202
    add_hyp(db, pid, "Segel kemasan sering bocor")
    manual(live, a, pid, [{"id_ulasan": f"H{i}", "tanggal": day(3), "ulasan": f"Segel bocor ke-{i}"} for i in range(4)]
           + [{"id_ulasan": "H9", "tanggal": day(3), "ulasan": "Segel aman, tidak bocor"}])

    def hyps(verdict, sup_n, con_n):
        def f(p):
            ids = [r["review_id"] for r in p["reviews"]]
            return [{"hypothesis_id": p["hypotheses"][0]["hypothesis_id"], "verdict": verdict, "supporting": ids[:sup_n],
                     "contradicting": ids[sup_n:sup_n + con_n], "note": "dari ulasan"}]
        return f
    net.hooks["feedback"] = lambda p: tag_by_keywords(p, hyps=hyps("Didukung", 4, 1))
    assert analyze(live, a, pid).status_code == 200
    h = themes(live, a, pid)["hypotheses"][0]
    assert h["verdict"] == "Didukung" and len(h["supporting"]) == 4 and len(h["contradicting"]) == 1  # evidence both ways
    assert h["stale"] is False and h["supporting"][0]["quote"]
    # new reviews arrive: the hypothesis review is marked stale until the next analysis
    manual(live, a, pid, [{"id_ulasan": "H10", "tanggal": day(1), "ulasan": "Segel bocor lagi"}])
    assert themes(live, a, pid)["hypotheses"][0]["stale"] is True
    # evidence aggregates over batches (T5a-fix 3): one more supporting review joins the earlier 4 vs 1
    net.hooks["feedback"] = lambda p: tag_by_keywords(p, hyps=hyps("Didukung", 1, 0))
    analyze(live, a, pid)
    h = themes(live, a, pid)["hypotheses"][0]
    assert h["verdict"] == "Didukung" and (len(h["supporting"]), len(h["contradicting"])) == (5, 1)
    # the model says Didukung: Python only lowers it, per product so the batches do not mix
    for sup_n, con_n, want in ((1, 0, "Bukti Belum Cukup"), (3, 3, "Dipertanyakan"), (3, 0, "Didukung")):
        b = register(live)
        bp = product(live, b, SUP)
        assert start(live, b, bp).status_code == 202
        add_hyp(db, bp, "Segel kemasan sering bocor")
        manual(live, b, bp, [{"id_ulasan": f"N{i}", "tanggal": day(1), "ulasan": "Segel x"} for i in range(max(6, sup_n + con_n))])
        net.hooks["feedback"] = lambda p, s=sup_n, c=con_n: tag_by_keywords(p, hyps=hyps("Didukung", s, c))
        analyze(live, b, bp)
        assert themes(live, b, bp)["hypotheses"][0]["verdict"] == want, (sup_n, con_n)


def test_new_reviews_make_old_priorities_stale_and_keep_them_with_timestamps(live, net):
    a = register(live)
    pid = product(live, a, SUP)
    manual(live, a, pid, [{"id_ulasan": "S1", "tanggal": day(3), "ulasan": "Segel bocor"}])
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    analyze(live, a, pid)
    t1 = themes(live, a, pid)
    assert t1["stale"] is False and t1["calculation"]["stale"] is False
    old = t1["calculation"]["calculation_id"]
    manual(live, a, pid, [{"id_ulasan": "S2", "tanggal": day(1), "ulasan": "Kemasan penyok"}])
    t2 = themes(live, a, pid)
    assert t2["stale"] is True and t2["unanalysed_in_period"] == 1 and t2["calculation"]["calculation_id"] == old
    analyze(live, a, pid)
    t3 = themes(live, a, pid)
    assert t3["stale"] is False and t3["calculation"]["calculation_id"] != old
    hist = live.get(f"{pb(a, pid)}/themes/history", headers=a["h"]).json()["calculations"]
    assert len(hist) == 2 and [h["current"] for h in hist] == [True, False] and hist[1]["calculation_id"] == old
    assert hist[0]["computed_at"] > hist[1]["computed_at"]
    ref = live.get(f"/businesses/{a['bid']}/refs/hitungan/{old}", headers=a["h"]).json()
    assert ref["superseded"] is True and ref["kind"] == "tema"


def test_priorities_list_frequency_impact_cost_and_quotes(live, net):
    a = register(live)
    pid = product(live, a, SUP)
    manual(live, a, pid, [{"id_ulasan": f"P{i}", "tanggal": day(3), "ulasan": "Segel bocor"} for i in range(3)]
           + [{"id_ulasan": "P9", "tanggal": day(3), "ulasan": "Harga mahal"}])
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    analyze(live, a, pid)
    t = themes(live, a, pid)
    assert [x["theme"] for x in t["priorities"]] == ["segel", "harga"]
    seg = t["priorities"][0]
    assert seg["unique_reviews"] == 3 and seg["impact"] == "tinggi" and seg["cost"] is None and len(seg["quotes"]) == 3
    assert seg["critic"] is None  # no published claim about it yet
    assert live.patch(f"{pb(a, pid)}/themes/{seg['theme_id']}", json={"cost": 150000}, headers=a["h"]).json()["cost"] == "150000.00"
    assert themes(live, a, pid)["priorities"][0]["cost"] == "150000.00"
    assert live.patch(f"{pb(a, pid)}/themes/{uuid.uuid4()}", json={"cost": 1}, headers=a["h"]).status_code == 404


def seed_nine(live, a, pid):
    rows = [{"id_ulasan": "E1", "sumber": "marketplace", "tanggal": day(20), "peran": "pelanggan", "ulasan": "Harga agak mahal buat saya"}]
    rows += [{"id_ulasan": f"E{i}", "sumber": "marketplace", "tanggal": day(20 - i), "peran": "pelanggan",
              "ulasan": f"Segel kemasan bocor, kuah tumpah (kejadian {i})"} for i in range(2, 10)]
    r = manual(live, a, pid, rows)
    assert r.json()["accepted"] == 9, r.text
    return rows


def test_u04_price_main_complaint_is_corrected_from_real_review_rows(live, net, db):
    a = register(live)
    pid = product(live, a, COFFEE)
    assert start(live, a, pid).status_code == 202            # persona/competitor analysis (controlled responses)
    seed_nine(live, a, pid)
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    assert analyze(live, a, pid).status_code == 200
    t = themes(live, a, pid)
    assert t["unique_total"] == 9 and t["totals"] == {"harga": 1, "segel": 8, "kemasan": 8}
    start_d, end_d = t["period"]
    seen = {}

    def draft(p):
        tm = calc(p, "tema")
        assert tm and tm["result"]["totals"]["segel"] == 8
        facts = [f for f in p["facts"] if f["type"] == "ulasan"]
        price_review = next(f for f in facts if "Harga" in f["text"])
        seal_review = next(f for f in facts if "Segel" in f["text"])
        seen["price"], seen["seal"] = price_review["id"], seal_review["id"]
        d = good_draft(p)
        d["claims"].append({"claim_id": "k2", "kind": "keluhan_utama", "theme": "harga", "period": [start_d, end_d],
                            "text": "Harga adalah keluhan utama pelanggan.",
                            "refs": [{"type": "hitungan", "id": tm["id"]}, {"type": "ulasan", "id": price_review["id"], "quote": "Harga agak mahal"}]})
        d["claims"].append({"claim_id": "k3", "text": "Segel bocor sering dilaporkan.", "kind": "umum",
                            "refs": [{"type": "ulasan", "id": seal_review["id"], "quote": "Segel kemasan bocor"}]})
        return json.dumps(d)
    net.hooks["reporting"] = draft
    critic_says(net, "Terkonfirmasi")  # the model missed it; Python tightens
    out = rec(live, a, pid)
    r1 = out["reviews"][0]
    assert r1["model_verdict"] == "Terkonfirmasi" and r1["verdict"] == "Turunkan keyakinan"
    bad = [c for c in r1["deterministic"] if not c["ok"]]
    assert [c["check"] for c in bad] == ["keluhan_utama"]
    fixed = r1["corrected_claims"][0]["text"]
    assert "1 dari 9" in fixed and start_d in fixed and end_d in fixed and "tema minor" in fixed and "'segel' (8)" in fixed
    final = out["recommendations"][-1]
    k2 = next(c for c in final["claims"] if c["claim_id"] == "k2")
    assert out["status"] == "diterbitkan" and "tema minor" in k2["text"] and k2["original_text"] == "Harga adalah keluhan utama pelanggan."
    assert "tema minor" in k2["correction"]
    # quotes: the cited review text is the original masked text; the ref opens with origin, date and role
    k3 = next(c for c in final["claims"] if c["claim_id"] == "k3")
    ref = live.get(f"/businesses/{a['bid']}/refs/ulasan/{k3['refs'][0]['id']}", headers=a["h"]).json()
    assert ref["type"] == "ulasan" and "Segel kemasan bocor" in ref["text"] and ref["origin"] == "Data Aktual" and ref["current"] is True
    assert "pelanggan" in ref["label"]
    # the price stays recorded as a minor theme in the priority list, with its quote and a critic state for the claim
    t = themes(live, a, pid)
    assert [x["theme"] for x in t["priorities"][:2]] == ["kemasan", "segel"] or [x["theme"] for x in t["priorities"][:2]] == ["segel", "kemasan"]
    harga = next(x for x in t["priorities"] if x["theme"] == "harga")
    assert harga["unique_reviews"] == 1 and harga["share"] == pytest.approx(1 / 9, abs=1e-3)
    assert harga["quotes"][0]["review_id"] == seen["price"]
    assert harga["critic"]["corrected"] is True and harga["critic"]["first_verdict"] == "Turunkan keyakinan" and harga["critic"]["final_verdict"] == "Terkonfirmasi"
    assert net.calls["reporting_revision"] == 1


def test_a_cited_review_must_belong_to_the_product_and_an_unknown_review_is_rejected(live, net, db):
    a = register(live)
    pid = product(live, a, COFFEE)
    assert start(live, a, pid).status_code == 202
    b = register(live)
    bpid = product(live, b, SUP)
    manual(live, b, bpid, [{"id_ulasan": "X", "tanggal": day(1), "ulasan": "Milik usaha lain"}])
    foreign = sql(db, "SELECT id FROM customer_reviews WHERE product_id=%s", bpid)[0][0]

    def draft(p):
        d = good_draft(p)
        d["claims"][0]["refs"].append({"type": "ulasan", "id": str(foreign)})
        return json.dumps(d)
    net.hooks["reporting"] = draft
    out = rec(live, a, pid)
    assert out["status"] != "diterbitkan"      # an invented/foreign ref is refused before anything is stored
    assert live.get(f"/businesses/{a['bid']}/refs/ulasan/{foreign}", headers=a["h"]).status_code == 404


def test_u08_import_part_sold_product_from_an_empty_account(live, net, db):
    a = register(live)
    assert live.get(f"/businesses/{a['bid']}/products", headers=a["h"]).json()["products"] == []
    pid = product(live, a, SUP)
    rel = live.get(f"{pb(a, pid)}/release", headers=a["h"]).json()
    assert rel["release"]["version_no"] == 1
    src = live.get(f"{pb(a, pid)}/sources", headers=a["h"]).json()["sources"]
    assert src["ulasan"]["status"] == "belum ada" and src["transaksi"]["status"] == "belum ada"
    # reviews only first: the journey works, status is per source
    seed_nine(live, a, pid)
    src = live.get(f"{pb(a, pid)}/sources", headers=a["h"]).json()["sources"]
    assert src["ulasan"]["count"] == 9 and src["ulasan"]["unanalysed"] == 9 and src["transaksi"]["status"] == "belum ada"
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    assert analyze(live, a, pid).status_code == 200
    # then sales
    tx = tx_file([[f"S{i}", day(i), "", str(20 + i), "kemasan", "32000"] for i in range(1, 11)])
    r = imp(live, a, pid, tx)
    assert (r.json()["accepted"], r.json()["rejected"]) == (10, 0)
    src = live.get(f"{pb(a, pid)}/sources", headers=a["h"]).json()
    assert src["sources"]["transaksi"]["count"] == 10 and src["sources"]["transaksi"]["days_with_sales"] == 10
    assert src["sources"]["ulasan"]["unanalysed"] == 0 and src["data_revision"] == 2
    # the complaint evidence is openable: quotes with origin, date, role and the original row
    seg = next(x for x in themes(live, a, pid)["priorities"] if x["theme"] == "segel")
    assert seg["unique_reviews"] == 8 and len(seg["quotes"]) == 3
    ref = live.get(f"/businesses/{a['bid']}/refs/ulasan/{seg['quotes'][0]['review_id']}", headers=a["h"]).json()
    assert "Segel" in ref["text"] and ref["origin"] == "Data Aktual"
    row_ref = sql(db, "SELECT row_ref FROM customer_reviews WHERE id=%s", seg["quotes"][0]["review_id"])[0][0]
    assert "#" in row_ref
    # sales only on another product
    b = register(live)
    sid = product(live, b, SUP)
    imp(live, b, sid, tx)
    s2 = live.get(f"{pb(b, sid)}/sources", headers=b["h"]).json()["sources"]
    assert s2["transaksi"]["status"] == "ada" and s2["ulasan"]["status"] == "belum ada"


def test_fixture_feedback_is_demo_only_and_only_for_the_demo_product(live, db):
    a = register(live)
    bid = demo_workspace(db, live, a)
    base_p = {**PRODUCT, "stage": "Prarilis", "name": "Pouch kabel lipat", "description": "Pouch saku", "industry": "Ritel/D2C",
              "price": "45000", "unit": "buah", "target": "Pekerja komuter"}
    pid = product(live, a, base_p, bid=bid)
    h = a["h"]
    live.post(f"/businesses/{bid}/products/{pid}/imports/confirm?kind=ulasan", headers=h, json={"rows": [
        {"id_ulasan": "D1", "tanggal": day(2), "ulasan": "Ukuran terlalu besar dan harga mahal"}]})
    r = live.post(f"/businesses/{bid}/products/{pid}/reviews/analyze", headers=h)
    assert r.status_code == 200 and r.json()["mode"] == "fixture", r.text
    t = live.get(f"/businesses/{bid}/products/{pid}/themes", headers=h).json()
    assert set(t["totals"]) == {"ukuran", "harga"} and t["origins"] == ["Data Demo"] and t["analysis"]["mode"] == "fixture"


# ======================================================================================================
# 6. isolation
# ======================================================================================================
def test_two_products_are_separate_and_a_foreign_business_is_denied_through_the_api_and_rls(live, net, db):
    a = register(live)
    p1 = product(live, a, SUP)
    b = register(live)
    p2 = product(live, b, SUP)
    # same external ids in two products are two different records
    for who, pid in ((a, p1), (b, p2)):
        assert manual(live, who, pid, [{"id_ulasan": "SAMA", "tanggal": day(2), "ulasan": "Segel bocor"}]).json()["accepted"] == 1
        assert imp(live, who, pid, tx_file([["T1", day(2), "", "3", "kemasan", "32000"]])).json()["accepted"] == 1
    net.hooks["feedback"] = lambda p: tag_by_keywords(p)
    analyze(live, a, p1)
    assert themes(live, a, p1)["totals"] == {"segel": 1}
    assert themes(live, b, p2)["totals"] == {} and themes(live, b, p2)["unanalysed_in_period"] == 1
    # b cannot touch a's business or product through the API
    A = f"/businesses/{a['bid']}/products/{p1}"
    for method, path, kw in (("get", "/reviews", {}), ("get", "/themes", {}), ("get", "/sources", {}), ("get", "/imports", {}),
                             ("post", "/imports/confirm?kind=ulasan", {"json": {"rows": [{"tanggal": day(1), "ulasan": "x"}]}}),
                             ("post", "/reviews/analyze", {}), ("post", "/review-links", {"json": {}}), ("get", "/release", {}),
                             ("post", "/release", {"json": {"version_no": 1}}), ("get", "/import-template", {})):
        r = getattr(live, method)(A + path, headers=b["h"], **kw)
        assert r.status_code == 403, (path, r.status_code)
    # a's product under b's business id is not found either
    assert live.get(f"/businesses/{b['bid']}/products/{p1}/reviews", headers=b["h"]).status_code == 404
    # RLS itself: b's user sees only b's rows even with a hand-written query
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, false)", (b["json"]["user"]["user_id"],))
        for t in ("customer_reviews", "transactions", "data_imports", "review_themes", "review_analyses", "product_variants",
                  "product_releases"):
            ids = {r[0] for r in c.execute(f"SELECT business_id FROM {t}").fetchall()}
            assert ids <= {uuid.UUID(b["bid"])}, t
        assert c.execute("SELECT count(*) FROM customer_reviews WHERE business_id=%s", (a["bid"],)).fetchone()[0] == 0
        aimp = sql(db, "SELECT id FROM data_imports WHERE product_id=%s", p1)[0][0]
        with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.RaiseException)):
            c.execute("INSERT INTO transactions (business_id, product_id, import_id, row_no, sold_on, units, unit, dedupe_key, origin) "
                      "VALUES (%s,%s,%s,1,current_date,1,'x','k','Data Aktual')", (a["bid"], p1, aimp))
        c.rollback()


def test_personal_cli_role_feedback_exports_and_imports(live, db):
    from sidekick import personal
    a = register(live)
    pid = product(live, a, SUP)
    manual(live, a, pid, [{"id_ulasan": "CLI1", "tanggal": day(2), "ulasan": "Segel bocor"}])
    vid = sql(db, "SELECT id FROM product_versions WHERE product_id=%s", pid)[0][0]
    with psycopg.connect(db.admin_url, row_factory=psycopg.rows.dict_row) as c:
        inp = personal.export_input(c, str(vid), "feedback")
        assert inp["role"] == "feedback" and inp["reviews"][0]["text"] == "Segel bocor"
        from sidekick.roles import ContractError
        with pytest.raises(ContractError):
            personal.import_output(c, str(vid), "feedback", {"items": [{"review_id": str(uuid.uuid4()), "themes": []}]})
        c.rollback()
        out = personal.import_output(c, str(vid), "feedback", {"items": [{"review_id": inp["reviews"][0]["review_id"], "themes": [
            {"theme": "Segel", "impact": "tinggi", "reason": "bocor"}]}]})
        c.commit()
    assert out["mode"] == "personal"
    t = themes(live, a, pid)
    assert t["totals"] == {"segel": 1} and t["analysis"]["mode"] == "personal"


def test_reviews_are_retrievable_for_every_version_of_the_product(live, db):
    from sidekick import retrieval
    a = register(live)
    pid = product(live, a, COFFEE)
    manual(live, a, pid, [{"id_ulasan": "V1", "tanggal": day(2), "ulasan": "Segel bocor di botol", "alasan_batal": "mahal"}])
    live.put(f"/businesses/{a['bid']}/products/{pid}", json={**COFFEE, "price": "40000", "base_version": 1}, headers=a["h"])
    with psycopg.connect(db.admin_url, row_factory=psycopg.rows.dict_row) as c:
        for v in c.execute("SELECT * FROM product_versions WHERE product_id=%s ORDER BY version_no", (pid,)).fetchall():
            retrieval.sync(c, v)
            hits = retrieval.search(c, v, "segel bocor")
            rv = [h for h in hits if h["ref_type"] == "ulasan"]
            assert len(rv) == 1 and rv[0]["polarity"] == "negatif" and "Segel bocor" in rv[0]["content"]
        c.commit()
    assert sql(db, "SELECT count(*) FROM retrieval_chunks WHERE product_id=%s AND ref_type='ulasan'", pid)[0][0] == 2


# ---- R4: file import messages, duplicates, manual --------------------------------------------------
def test_r4_empty_file_wrong_header_and_bad_value_give_clear_messages(live):
    a = register(live)
    pid = product(live, a, SUP)
    r = imp(live, a, pid, b"", confirm=False)
    assert r.status_code == 422 and "kosong" in r.json()["message"].lower()
    r = imp(live, a, pid, csv_bytes(["foo", "bar"], [["1", "2"]]), confirm=False)
    assert r.status_code == 422 and "tidak ada" in r.json()["message"] and "foo" in r.json()["message"]
    r = imp(live, a, pid, tx_file([["t1", day(1), "", "abc", "kemasan", "32000"]]), confirm=False)
    assert r.status_code == 200 and r.json()["rejected"] == 1
    bad = [x for x in r.json()["rows"] if x["status"] == "ditolak"][0]
    assert bad["row"] == 2 and bad["reason"]


def test_r4_same_file_twice_saves_zero_and_manual_does_not_duplicate(live, db):
    a = register(live)
    pid = product(live, a, SUP)
    f = tx_file([[f"t{i}", day(i + 1), "", "3", "kemasan", "32000"] for i in range(5)])
    first = imp(live, a, pid, f)
    assert first.status_code == 200 and first.json()["accepted"] == 5
    again = imp(live, a, pid, f)
    assert again.json()["accepted"] == 0 and again.json()["duplicate"] == 5
    row = {"id_transaksi": "man1", "tanggal": day(20), "jumlah": "2", "satuan": "kemasan", "harga_satuan": "32000"}
    assert manual(live, a, pid, [row], kind="transaksi").json()["accepted"] == 1
    assert manual(live, a, pid, [row], kind="transaksi").json()["accepted"] == 0
    assert count(db, "transactions", pid) == 6


def test_f6_5000_row_import_saves_what_the_preview_counted_and_reimport_inserts_none(live, db):
    from datetime import date, timedelta
    a = register(live)
    pid = product(live, a, SUP)
    day0 = date(2026, 1, 1)
    rows = [[f"T{i}", str(day0 + timedelta(days=i % 300)), "", str(1 + i % 7), "kemasan", "10000"] for i in range(5000)]
    data = tx_file(rows)
    pre = imp(live, a, pid, data, confirm=False).json()
    assert pre["accepted"] == 5000 and not pre["written"]
    saved = imp(live, a, pid, data).json()
    assert saved["written"] and saved["accepted"] == pre["accepted"]
    assert count(db, "transactions", pid) == 5000 == saved["accepted"]
    again = imp(live, a, pid, data).json()
    assert again["accepted"] == 0 and again["duplicate"] == 5000
    assert count(db, "transactions", pid) == 5000
    assert sql(db, "SELECT count(*) FROM import_rows WHERE import_id=%s", saved["import_id"])[0][0] == 5000
