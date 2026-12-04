import secrets
import uuid

import pgserver
import pytest
from fastapi.testclient import TestClient

from sidekick.app import create_app
from sidekick.db import app_url, migrate

PW = secrets.token_hex(8)
ADMIN = {}   # admin url of the session database, for tests that set a plan without HTTP (there is no such route)


class Db:
    def __init__(self, admin_url: str):
        self.admin_url = admin_url
        self.app_url = app_url(admin_url, PW)


@pytest.fixture(scope="session")
def db(tmp_path_factory):
    server = pgserver.get_server(tmp_path_factory.mktemp("pgdata"), cleanup_mode="stop")
    admin = server.get_uri()
    migrate(admin, PW)
    ADMIN["url"] = admin
    yield Db(admin)
    server.cleanup()


@pytest.fixture
def client(db, tmp_path):
    app = create_app(db.app_url, ["http://localhost:8080"], tmp_path / "outbox")
    with TestClient(app) as c:
        c.outbox = tmp_path / "outbox" / "password_resets.jsonl"
        yield c


PRODUCT = {
    "stage": "Prarilis", "name": "Pouch kabel lipat", "description": "Pouch saku untuk kabel dan charger",
    "industry": "Ritel/D2C", "price": "45000", "unit": "buah", "target": "Pekerja komuter",
}


def register(client, email=None, business="Usaha Uji", plan="pro"):
    """Registers on Gratis, then (default) sets the plan administratively: most tests exercise Pro features."""
    email = email or f"{uuid.uuid4().hex[:10]}@contoh.id"
    r = client.post("/auth/register", json={"owner_name": "Pemilik", "business_name": business,
                                            "email": email, "password": "rahasia-123", "consent": True})
    assert r.status_code == 201, r.text
    j = r.json()
    if plan != "gratis":
        import psycopg
        with psycopg.connect(ADMIN["url"], autocommit=True) as c:   # plan only; limits stay as on Gratis
            c.execute("UPDATE entitlements SET plan=%s WHERE business_id=%s", (plan, j["businesses"][0]["business_id"]))
    return {"email": email, "h": {"Authorization": f"Bearer {j['token']}"},
            "bid": j["businesses"][0]["business_id"], "json": j}
