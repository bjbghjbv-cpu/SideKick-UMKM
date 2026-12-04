"""api/index.py: the /api mount used on Vercel."""
import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

ENTRY = Path(__file__).resolve().parents[2] / "api" / "index.py"


def _load(monkeypatch, url):
    if url:
        monkeypatch.setenv("DATABASE_URL", url)
    else:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    spec = importlib.util.spec_from_file_location("vercel_entry_under_test", ENTRY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.app


def test_api_prefix(db, monkeypatch):
    with TestClient(_load(monkeypatch, db.app_url)) as c:
        assert c.get("/api/health").json() == {"status": "ok"}
        r = c.get("/api/unknown")
        assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
        assert c.get("/api/api/health").status_code == 404
        assert c.post("/api/auth/login", json={"email": "x@contoh.id", "password": "salahsalah1"}).status_code in (401, 422)
        assert c.get("/health").status_code == 404  # unprefixed path is not served


def test_missing_database_url_is_503_json(monkeypatch):
    with TestClient(_load(monkeypatch, None)) as c:
        r = c.get("/api/health")
        assert r.status_code == 503 and "DATABASE_URL" in r.json()["message"]


def test_app_url_hosted_forms():
    from sidekick.db import app_url
    assert app_url("postgresql://postgres.abc:pw@aws-0.pooler.supabase.com:5432/postgres?sslmode=require", "k1") == \
        "postgresql://sidekick_app.abc:k1@aws-0.pooler.supabase.com:5432/postgres?sslmode=require"
    assert app_url("postgresql://postgres:pw@db.host.co/postgres", "k1") == "postgresql://sidekick_app:k1@db.host.co/postgres"
