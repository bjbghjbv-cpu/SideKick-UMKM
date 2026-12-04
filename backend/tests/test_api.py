import json
import threading
import uuid

import psycopg
import pytest

from conftest import PRODUCT, PW, register
from sidekick.db import MIGRATIONS, migrate


def test_migrations_from_empty_and_idempotent(db):
    with psycopg.connect(db.admin_url, autocommit=True) as c:
        c.execute("CREATE DATABASE fresh_mig")
    url = db.admin_url.rsplit("/", 1)[0] + "/fresh_mig"
    names = sorted(f.name for f in MIGRATIONS.glob("[0-9]*.sql"))
    assert migrate(url, PW) == names
    assert migrate(url, PW) == []
    with psycopg.connect(url) as c:
        assert c.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == len(names)
        assert c.execute("SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector").fetchone()[0] == 1
        for t in ("users", "sessions", "password_resets", "businesses", "business_members",
                  "entitlements", "products", "product_versions", "variants", "product_drafts"):
            assert c.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is not None


def test_register_new_account_has_zero_products(client):
    a = register(client, business="Kopi Senja")
    b = a["json"]["businesses"][0]
    assert b["name"] == "Kopi Senja" and b["product_count"] == 0 and b["plan"] == "gratis"
    me = client.get("/me", headers=a["h"]).json()
    assert me["businesses"][0]["product_count"] == 0
    assert client.get(f"/businesses/{a['bid']}/products", headers=a["h"]).json() == {"products": []}


def test_register_validation_in_indonesian(client):
    r = client.post("/auth/register", json={"owner_name": "", "business_name": "X", "email": "bukan-email",
                                            "password": "pendek", "consent": False})
    assert r.status_code == 422
    errs = {e["field"]: e["message"] for e in r.json()["errors"]}
    assert errs == {"owner_name": "Wajib diisi", "email": "Format email tidak valid",
                    "password": "Minimal 8 karakter", "consent": "Persetujuan wajib diberikan"}
    a = register(client)
    dup = client.post("/auth/register", json={"owner_name": "P", "business_name": "B", "email": a["email"].upper(),
                                              "password": "rahasia-123", "consent": True})
    assert dup.status_code == 409


def test_login_logout_and_wrong_password(client):
    a = register(client)
    assert client.post("/auth/login", json={"email": a["email"], "password": "salah"}).status_code == 401
    ok = client.post("/auth/login", json={"email": a["email"], "password": "rahasia-123"})
    assert ok.status_code == 200
    h = {"Authorization": f"Bearer {ok.json()['token']}"}
    assert client.get("/me", headers=h).status_code == 200
    assert client.post("/auth/logout", headers=h).status_code == 204
    assert client.get("/me", headers=h).status_code == 401
    assert client.get("/me").status_code == 401


def test_login_rate_limit(client):
    a = register(client)
    codes = [client.post("/auth/login", json={"email": a["email"], "password": "x"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
    assert client.post("/auth/login", json={"email": a["email"], "password": "rahasia-123"}).status_code == 429


def test_session_token_stored_hashed(client, db):
    a = register(client)
    token = a["h"]["Authorization"].split()[1]
    with psycopg.connect(db.admin_url) as c:
        assert c.execute("SELECT count(*) FROM sessions WHERE token_hash=%s", (token,)).fetchone()[0] == 0


def test_password_reset_flow(client):
    a = register(client)
    r1 = client.post("/auth/password-reset/request", json={"email": a["email"]})
    r2 = client.post("/auth/password-reset/request", json={"email": "tidak-ada@contoh.id"})
    assert (r1.status_code, r1.json()) == (r2.status_code, r2.json())
    lines = [json.loads(x) for x in client.outbox.read_text().splitlines()]
    assert [x["email"] for x in lines] == [a["email"]]  # unknown email wrote nothing
    tok = lines[0]["token"]
    bad = {"token": "salah", "new_password": "baru-12345"}
    assert client.post("/auth/password-reset/confirm", json=bad).status_code == 400
    assert client.post("/auth/password-reset/confirm", json={"token": tok, "new_password": "baru-12345"}).status_code == 200
    assert client.post("/auth/password-reset/confirm", json={"token": tok, "new_password": "lain-123456"}).status_code == 400
    assert client.get("/me", headers=a["h"]).status_code == 401  # old sessions revoked
    assert client.post("/auth/login", json={"email": a["email"], "password": "baru-12345"}).status_code == 200


def test_google_not_configured(client):
    r = client.post("/auth/google")
    assert r.status_code == 501 and "belum dikonfigurasi" in r.json()["message"]


def test_cors_only_configured_origin(client):
    ok = client.options("/me", headers={"Origin": "http://localhost:8080", "Access-Control-Request-Method": "GET"})
    bad = client.options("/me", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:8080"
    assert "access-control-allow-origin" not in bad.headers


def test_u01_arbitrary_product_reopens_equal(client):
    a = register(client)
    body = {**PRODUCT, "name": "Sup labu beku", "description": "Sup labu 500 ml, tanpa pengawet",
            "industry": "F&B", "price": "32000.50", "unit": "kemasan", "target": "Keluarga pekerja",
            "stage": "Sudah dijual", "variants": [{"name": "Pedas", "price": "33000", "unit": "kemasan"},
                                                  {"name": "Original"}]}
    r = client.post(f"/businesses/{a['bid']}/products", json=body, headers=a["h"])
    assert r.status_code == 201
    pid = r.json()["product_id"]
    v = client.get(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).json()["latest_version"]
    for k in ("stage", "name", "description", "industry", "unit", "target"):
        assert v[k] == body[k]
    assert v["price"] == "32000.50" and v["currency"] == "IDR" and v["version_no"] == 1
    assert v["variants"] == [{"name": "Pedas", "price": "33000.00", "unit": "kemasan"},
                             {"name": "Original", "price": None, "unit": None}]
    assert client.get("/me", headers=a["h"]).json()["businesses"][0]["product_count"] == 1


def test_product_validation_indonesian(client):
    a = register(client)
    r = client.post(f"/businesses/{a['bid']}/products", headers=a["h"],
                    json={**PRODUCT, "price": "-1", "unit": " ", "industry": "Lainnya"})
    assert r.status_code == 422
    errs = {e["field"]: e["message"] for e in r.json()["errors"]}
    assert errs == {"price": "Tidak boleh negatif", "unit": "Wajib diisi", "industry": "Pilihan tidak valid"}
    r = client.post(f"/businesses/{a['bid']}/products", headers=a["h"], json={**PRODUCT, "price": "1.234"})
    assert r.json()["errors"][0]["message"] == "Maksimal 2 angka desimal"
    assert client.get("/me", headers=a["h"]).json()["businesses"][0]["product_count"] == 0


def test_price_v1_to_v2_stale_409_and_v1_still_opens(client):
    a = register(client)
    base = f"/businesses/{a['bid']}/products"
    pid = client.post(base, json=PRODUCT, headers=a["h"]).json()["product_id"]
    r = client.put(f"{base}/{pid}", headers=a["h"], json={**PRODUCT, "price": "49000", "base_version": 1})
    assert r.status_code == 200
    assert r.json()["latest_version"]["version_no"] == 2 and r.json()["latest_version"]["price"] == "49000.00"
    assert r.json()["product_id"] == pid and r.json()["version_count"] == 2
    stale = client.put(f"{base}/{pid}", headers=a["h"], json={**PRODUCT, "price": "50000", "base_version": 1})
    assert stale.status_code == 409 and stale.json()["latest_version_no"] == 2
    assert client.get(f"{base}/{pid}/versions/1", headers=a["h"]).json()["price"] == "45000.00"
    assert client.get(f"{base}/{pid}/versions/2", headers=a["h"]).json()["price"] == "49000.00"
    assert [v["version_no"] for v in client.get(f"{base}/{pid}/versions", headers=a["h"]).json()["versions"]] == [1, 2]
    assert client.get(f"{base}/{pid}/versions/9", headers=a["h"]).status_code == 404


def test_free_quota_one_product_versions_not_counted(client):
    a = register(client)
    base = f"/businesses/{a['bid']}/products"
    pid = client.post(base, json=PRODUCT, headers=a["h"]).json()["product_id"]
    for n in (1, 2):
        assert client.put(f"{base}/{pid}", headers=a["h"], json={**PRODUCT, "base_version": n}).status_code == 200
    r = client.post(base, json={**PRODUCT, "name": "Produk kedua"}, headers=a["h"])
    assert r.status_code == 403 and r.json()["code"] == "product_quota"


def test_idempotent_create_double_click(client):
    a = register(client)
    base = f"/businesses/{a['bid']}/products"
    h = {**a["h"], "Idempotency-Key": "klik-1"}
    r1 = client.post(base, json=PRODUCT, headers=h)
    r2 = client.post(base, json=PRODUCT, headers=h)
    assert (r1.status_code, r2.status_code) == (201, 200)
    assert r1.json()["product_id"] == r2.json()["product_id"]
    assert len(client.get(base, headers=a["h"]).json()["products"]) == 1


def test_idempotent_create_concurrent(client):
    a = register(client)
    base = f"/businesses/{a['bid']}/products"
    h = {**a["h"], "Idempotency-Key": "klik-2"}
    out = []
    ts = [threading.Thread(target=lambda: out.append(client.post(base, json=PRODUCT, headers=h))) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(r.status_code for r in out) == [200, 200, 200, 201]
    assert len(client.get(base, headers=a["h"]).json()["products"]) == 1


def test_draft_save_load_cleared_on_create(client):
    a = register(client)
    base = f"/businesses/{a['bid']}"
    assert client.get(f"{base}/product-draft", headers=a["h"]).json() == {"data": None}
    assert client.put(f"{base}/product-draft", headers=a["h"], json={"data": {"name": "Setengah"}}).status_code == 200
    client.put(f"{base}/product-draft", headers=a["h"], json={"data": {"name": "Setengah jadi", "price": ""}})
    assert client.get(f"{base}/product-draft", headers=a["h"]).json()["data"] == {"name": "Setengah jadi", "price": ""}
    client.post(f"{base}/products", json=PRODUCT, headers=a["h"])
    assert client.get(f"{base}/product-draft", headers=a["h"]).json() == {"data": None}


def test_cross_business_denied_via_api(client):
    a, b = register(client), register(client)
    base = f"/businesses/{a['bid']}"
    pid = client.post(f"{base}/products", json=PRODUCT, headers=a["h"]).json()["product_id"]
    for method, url, kw in [
        ("get", base, {}), ("get", f"{base}/products", {}), ("get", f"{base}/products/{pid}", {}),
        ("post", f"{base}/products", {"json": PRODUCT}),
        ("put", f"{base}/products/{pid}", {"json": {**PRODUCT, "base_version": 1}}),
        ("get", f"{base}/products/{pid}/versions/1", {}),
        ("put", f"{base}/product-draft", {"json": {"data": {}}}), ("get", f"{base}/product-draft", {}),
    ]:
        assert getattr(client, method)(url, headers=b["h"], **kw).status_code == 403, (method, url)
    # A's product id under B's own business path: not found, nothing leaked
    assert client.get(f"/businesses/{b['bid']}/products/{pid}", headers=b["h"]).status_code == 404
    assert client.get(f"{base}/products/{uuid.uuid4()}", headers=a["h"]).status_code == 404
    assert client.get(f"{base}/products/tidak-uuid", headers=a["h"]).status_code == 404
    assert client.get(f"{base}/products", headers=a["h"]).status_code == 200


def test_rls_alone_blocks_cross_business_read_and_write(client, db):
    """No API in the path: restricted role, identity set per transaction, no membership check."""
    a, b = register(client), register(client)
    pid = client.post(f"/businesses/{a['bid']}/products", json=PRODUCT, headers=a["h"]).json()["product_id"]
    uid_a, uid_b = a["json"]["user"]["user_id"], b["json"]["user"]["user_id"]

    def as_user(uid):
        c = psycopg.connect(db.app_url, autocommit=False)
        if uid:
            c.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
        return c

    count = "SELECT count(*) FROM products WHERE business_id=%s"
    with psycopg.connect(db.admin_url) as adm:  # the row really exists
        assert adm.execute(count, (a["bid"],)).fetchone()[0] == 1
    with as_user(uid_a) as c:
        assert c.execute(count, (a["bid"],)).fetchone()[0] == 1
    with as_user(uid_b) as c:
        for tbl in ("products", "product_versions", "business_members", "entitlements", "businesses"):
            col = "id" if tbl == "businesses" else "business_id"
            assert c.execute(f"SELECT count(*) FROM {tbl} WHERE {col}=%s", (a["bid"],)).fetchone()[0] == 0, tbl
    with as_user(None) as c:  # no identity at all
        assert c.execute(count, (a["bid"],)).fetchone()[0] == 0
    forbidden = [
        (uid_b, "INSERT INTO products (business_id, created_by) VALUES (%s,%s)", (a["bid"], uid_b)),
        (uid_b, "INSERT INTO business_members (business_id, user_id) VALUES (%s,%s)", (a["bid"], uid_b)),
        (uid_b, "INSERT INTO entitlements (business_id, plan, persona_limit) VALUES (%s,'pro',5)", (b["bid"],)),
        (uid_b, "UPDATE entitlements SET plan='pro' WHERE business_id=%s", (b["bid"],)),
        (uid_b, "INSERT INTO product_versions (business_id, product_id, version_no, stage, industry, name,"
                " description, price, unit, target, created_by)"
                " VALUES (%s,%s,2,'Prarilis','F&B','x','x',1,'x','x',%s)", (a["bid"], pid, uid_b)),
    ]
    for uid, sql, params in forbidden:
        with as_user(uid) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(sql, params)
    with as_user(uid_b) as c:  # UPDATE on another tenant's draft touches zero rows
        assert c.execute("UPDATE product_drafts SET data='{}' WHERE business_id=%s", (a["bid"],)).rowcount == 0


def test_app_role_is_restricted(db):
    with psycopg.connect(db.app_url) as c:
        assert c.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone() == (False, False)
        assert c.execute("SELECT count(*) FROM pg_tables WHERE tablename='products' AND tableowner=current_user"
                         ).fetchone()[0] == 0


def test_analysed_version_is_immutable(client, db):
    a = register(client)
    pid = client.post(f"/businesses/{a['bid']}/products", json=PRODUCT, headers=a["h"]).json()["product_id"]
    with psycopg.connect(db.admin_url, autocommit=True) as c:
        c.execute("UPDATE product_versions SET analysed_at=now() WHERE product_id=%s", (pid,))
        with pytest.raises(psycopg.errors.RaiseException):
            c.execute("UPDATE product_versions SET price=1 WHERE product_id=%s", (pid,))
        with pytest.raises(psycopg.errors.RaiseException):
            c.execute("DELETE FROM product_versions WHERE product_id=%s", (pid,))


def test_draft_load_bad_or_foreign_product_id_is_404(client):
    a, b = register(client), register(client)
    pid = client.post(f"/businesses/{b['bid']}/products", json=PRODUCT, headers=b["h"]).json()["product_id"]
    base = f"/businesses/{a['bid']}/product-draft"
    for bad in ("bukan-uuid", pid):  # malformed, and a product of another business
        assert client.get(base, params={"product_id": bad}, headers=a["h"]).status_code == 404


def test_reset_confirm_consumes_token_once_under_concurrency(client):
    from concurrent.futures import ThreadPoolExecutor
    a = register(client)
    client.post("/auth/password-reset/request", json={"email": a["email"]})
    tok = json.loads(client.outbox.read_text().splitlines()[0])["token"]
    def go(pw):
        return client.post("/auth/password-reset/confirm", json={"token": tok, "new_password": pw}).status_code
    for _ in range(1):
        with ThreadPoolExecutor(2) as ex:
            codes = sorted(ex.map(go, ["baru-1234567", "lain-1234567"]))
    assert codes == [200, 400]


# ---- T2a-fix: idempotency body hash, draft cleared in edit tx, stale drafts ----------------
def test_idempotency_same_key_different_body_is_409_with_product_id(client):
    a = register(client)
    base = f"/businesses/{a['bid']}/products"
    h = {**a["h"], "Idempotency-Key": "kunci-edit"}
    r1 = client.post(base, json=PRODUCT, headers=h)
    r2 = client.post(base, json={**PRODUCT, "name": "Nama diedit"}, headers=h)
    assert r2.status_code == 409
    assert r2.json()["code"] == "idempotency_mismatch"
    assert r2.json()["product_id"] == r1.json()["product_id"]
    # same body (even reordered keys / "45000.00") still replays
    r3 = client.post(base, json={**PRODUCT, "price": "45000.00"}, headers=h)
    assert r3.status_code == 200 and r3.json()["latest_version"]["name"] == PRODUCT["name"]


def test_edit_clears_own_revision_draft_in_same_call(client):
    a = register(client)
    base = f"/businesses/{a['bid']}"
    pid = client.post(f"{base}/products", json=PRODUCT, headers=a["h"]).json()["product_id"]
    client.put(f"{base}/product-draft", params={"product_id": pid}, headers=a["h"],
               json={"data": {"name": "draf", "base_version": 1}})
    r = client.put(f"{base}/products/{pid}", headers=a["h"], json={**PRODUCT, "name": "v2", "base_version": 1})
    assert r.status_code == 200 and r.json()["latest_version"]["version_no"] == 2
    assert client.get(f"{base}/product-draft", params={"product_id": pid}, headers=a["h"]).json() == {"data": None}


def test_late_autosave_cannot_resurrect_revision_draft(client):
    a = register(client)
    base = f"/businesses/{a['bid']}"
    pid = client.post(f"{base}/products", json=PRODUCT, headers=a["h"]).json()["product_id"]
    client.put(f"{base}/products/{pid}", headers=a["h"], json={**PRODUCT, "name": "v2", "base_version": 1})
    r = client.put(f"{base}/product-draft", params={"product_id": pid}, headers=a["h"],
                   json={"data": {"name": "terlambat", "base_version": 1}})
    assert r.status_code == 200 and r.json() == {"saved": False, "reason": "stale_base"}
    assert client.get(f"{base}/product-draft", params={"product_id": pid}, headers=a["h"]).json() == {"data": None}


def test_late_autosave_cannot_resurrect_create_draft(client):
    a = register(client)
    base = f"/businesses/{a['bid']}"
    client.post(f"{base}/products", json=PRODUCT, headers={**a["h"], "Idempotency-Key": "k-late"})
    r = client.put(f"{base}/product-draft", headers=a["h"],
                   json={"data": {"name": "terlambat", "idempotency_key": "k-late"}})
    assert r.json() == {"saved": False, "reason": "already_created"}
    assert client.get(f"{base}/product-draft", headers=a["h"]).json() == {"data": None}
