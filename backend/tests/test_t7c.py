"""T7c: F15 kasir (U13) the locally testable part. Local CSV/simulator adapter only: no vendor connection is claimed."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from conftest import register
from helpers_ai import SETTINGS
from sidekick import ingest, pos
from sidekick.app import create_app
from test_analysis import product, sql
from test_postrelease import SUP, pb

TODAY = date.today()
D1, D2 = str(TODAY - timedelta(days=2)), str(TODAY - timedelta(days=1))
SECRET = "tok-rahasia-kasir-9f3"
CSV = (f"id_transaksi,tanggal,jumlah,harga_satuan\nK-1,{D1},2,10000\nK-2,{D1},1,10000\nK-3,{D2},4,5000\n")


class Script(pos.PosAdapter):
    """Scripted outcomes: PosError instances are raised, a list is returned."""
    def __init__(self, steps):
        self.steps, self.calls = list(steps), 0

    def fetch(self):
        self.calls += 1
        s = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(s, Exception):
            raise s
        return s


def recs(csv=CSV):
    return pos.CsvKasirAdapter(csv).fetch()


# ---- unit: retry ------------------------------------------------------------------------------
def test_retry_transient_then_success():
    ad, slept = Script([pos.PosError("timeout", transient=True), pos.PosError("5xx", transient=True), recs()]), []
    out, n = pos.fetch_with_retry(ad, sleep=slept.append)
    assert n == 3 and len(out) == 3 and ad.calls == 3 and slept == [0.5, 1.0]


def test_permanent_error_is_not_retried():
    ad = Script([pos.PosError("401 token ditolak", transient=False)])
    with pytest.raises(pos.PosError) as e:
        pos.fetch_with_retry(ad, sleep=lambda s: None)
    assert ad.calls == 1 and e.value.attempts == 1


def test_transient_gives_up_after_bounded_attempts():
    ad = Script([pos.PosError("timeout", transient=True)])
    with pytest.raises(pos.PosError) as e:
        pos.fetch_with_retry(ad, attempts=3, sleep=lambda s: None)
    assert ad.calls == 3 and e.value.attempts == 3


# ---- unit: reconcile --------------------------------------------------------------------------
def stored(ext, day, units, price):
    return {"external_id": ext, "sold_on": date.fromisoformat(day), "units": Decimal(units), "unit_price": Decimal(price)}


def test_reconcile_reports_missing_duplicate_and_changed_value_per_day():
    csv = CSV + f"K-1,{D1},2,10000\n"                       # K-1 sent twice by the till
    prepared, _ = pos.prepare("csv_generik", pos.CsvKasirAdapter(csv).fetch())
    rows = ingest.parse_rows("transaksi", ingest.read_table(_to_csv(prepared), "csv"), _ctx())
    st = [stored("csv_generik:K-1", D1, "2", "10000"), stored("csv_generik:K-3", D2, "4", "4000")]   # K-2 missing, K-3 value differs
    rec = pos.reconcile(rows, st, "csv_generik")
    d1 = next(d for d in rec["days"] if d["date"] == D1)
    d2 = next(d for d in rec["days"] if d["date"] == D2)
    assert d1["pos"] == {"count": 3, "value": "50000"} and d1["stored"] == {"count": 1, "value": "20000"}
    assert d1["diff_count"] == 2 and d1["diff_value"] == "30000"
    assert {r["reason"]: (r["count"], r["value"]) for r in d1["reasons"]} == {"hilang": (1, "10000"), "duplikat_ditolak": (1, "20000")}
    assert [r["reason"] for r in d2["reasons"]] == ["beda_nilai"] and d2["diff_count"] == 0 and d2["diff_value"] == "4000"
    assert rec["matched"] is False


def _to_csv(prepared):
    import csv as c, io
    o = io.StringIO()
    w = c.DictWriter(o, fieldnames=["id_transaksi", "tanggal", "jumlah", "harga_satuan"])
    w.writeheader()
    w.writerows(prepared)
    return o.getvalue().encode()


def _ctx():
    return ingest.Ctx(today=TODAY, unit="per kemasan", variants={}, variant_units=set(), versions={1: "v"}, file_hash="x")


# ---- API --------------------------------------------------------------------------------------
@pytest.fixture
def mk(db, tmp_path):
    def make(adapter=None):
        sleeps = []
        ov = {"sleep": sleeps.append}
        if adapter:
            ov["adapter"] = lambda row: adapter
        app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, pos_overrides=ov)
        c = TestClient(app)
        c.__enter__()
        c.sleeps = sleeps
        return c
    return make


def connect(c, a, pid, csv=CSV, **kw):
    r = c.put(f"{pb(a, pid)}/pos", headers=a["h"], json={"kind": "csv_generik", "payload": csv, "credential": SECRET, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def sync(c, a, pid):
    r = c.post(f"{pb(a, pid)}/pos/sync", headers=a["h"])
    assert r.status_code == 200, r.text
    return r.json()


def ntx(db, pid):
    return sql(db, "SELECT count(*) FROM transactions WHERE product_id=%s", pid)[0][0]


def test_sync_twice_does_not_duplicate_and_status_is_honest(mk, db):
    c, a = mk(), None
    a = register(c)
    pid = product(c, a, SUP)
    st = connect(c, a, pid)
    assert st["status_label"] == "Adapter lokal (simulasi), bukan koneksi vendor" and st["source"]["has_credential"] is True
    s1 = sync(c, a, pid)
    assert (s1["status"], s1["accepted"], s1["duplicate"]) == ("berhasil", 3, 0) and ntx(db, pid) == 3
    s2 = sync(c, a, pid)
    assert (s2["status"], s2["accepted"], s2["duplicate"]) == ("berhasil", 0, 3) and ntx(db, pid) == 3
    ext = sql(db, "SELECT external_id FROM transactions WHERE product_id=%s ORDER BY 1", pid)
    assert ext[0][0] == "csv_generik:K-1"
    assert len(c.get(f"{pb(a, pid)}/pos/syncs", headers=a["h"]).json()["syncs"]) == 2


def test_5xx_then_success_is_recorded_with_attempts(mk, db):
    ad = Script([pos.PosError("kasir 503", transient=True), recs()])
    c = mk(ad)
    a = register(c)
    pid = product(c, a, SUP)
    connect(c, a, pid)
    s = sync(c, a, pid)
    assert s["status"] == "berhasil" and s["attempts"] == 2 and ntx(db, pid) == 3 and c.sleeps == [0.5]


def test_4xx_is_not_retried_and_nothing_is_written(mk, db):
    ad = Script([pos.PosError("401 token ditolak " + SECRET, transient=False)])
    c = mk(ad)
    a = register(c)
    pid = product(c, a, SUP)
    connect(c, a, pid)
    s = sync(c, a, pid)
    assert s["status"] == "gagal" and s["attempts"] == 1 and ad.calls == 1 and ntx(db, pid) == 0 and c.sleeps == []
    assert SECRET not in str(s) and SECRET not in str(c.get(f"{pb(a, pid)}/pos/syncs", headers=a["h"]).json())
    assert SECRET not in str(sql(db, "SELECT error FROM pos_syncs WHERE product_id=%s", pid))


def test_partial_when_some_rows_are_rejected(mk, db):
    c = mk()
    a = register(c)
    pid = product(c, a, SUP)
    connect(c, a, pid, csv=CSV + f"K-9,{D2},abc,1000\nK-8,{D2},1,1000\n")
    s = sync(c, a, pid)
    assert (s["status"], s["accepted"], s["rejected"]) == ("sebagian", 4, 1)


def test_reconciliation_over_http_detects_gap_then_matches_after_sync(mk, db):
    c = mk()
    a = register(c)
    pid = product(c, a, SUP)
    connect(c, a, pid)
    r0 = c.get(f"{pb(a, pid)}/pos/reconciliation", headers=a["h"]).json()
    assert r0["matched"] is False and r0["days"][0]["reasons"][0]["reason"] == "hilang"
    sync(c, a, pid)
    r1 = c.get(f"{pb(a, pid)}/pos/reconciliation", headers=a["h"]).json()
    assert r1["matched"] is True and all(d["diff_count"] == 0 and d["diff_value"] == "0" for d in r1["days"])
    sync(c, a, pid)
    assert c.get(f"{pb(a, pid)}/pos/reconciliation", headers=a["h"]).json()["matched"] is True


def test_other_business_and_anonymous_cannot_touch_pos(mk, db):
    c = mk()
    a, o = register(c), register(c)
    pid = product(c, a, SUP)
    connect(c, a, pid)
    sync(c, a, pid)
    for method, path in (("get", "pos"), ("post", "pos/sync"), ("get", "pos/syncs"), ("get", "pos/reconciliation")):
        assert getattr(c, method)(f"{pb(a, pid)}/{path}", headers=o["h"]).status_code in (403, 404)
        assert getattr(c, method)(f"{pb(a, pid)}/{path}").status_code == 401
    assert c.put(f"{pb(a, pid)}/pos", headers=o["h"], json={"kind": "csv_generik", "payload": CSV}).status_code in (403, 404)


def test_credential_never_leaves_the_server(mk, db):
    c = mk()
    a = register(c)
    pid = product(c, a, SUP)
    put = connect(c, a, pid)
    sync(c, a, pid)
    for path in ("pos", "pos/syncs", "pos/reconciliation"):
        assert SECRET not in c.get(f"{pb(a, pid)}/{path}", headers=a["h"]).text
    assert SECRET not in str(put) and SECRET not in c.get(f"{pb(a, pid)}/imports", headers=a["h"]).text


def test_unknown_adapter_kind_is_rejected(mk):
    c = mk()
    a = register(c)
    pid = product(c, a, SUP)
    r = c.put(f"{pb(a, pid)}/pos", headers=a["h"], json={"kind": "moka", "payload": CSV})
    assert r.status_code == 422
