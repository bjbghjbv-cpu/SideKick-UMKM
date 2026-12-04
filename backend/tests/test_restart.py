"""Persistence after restarting BOTH the API process and the database."""
import os
import socket
import subprocess
import sys
import time

import httpx
import pgserver

from conftest import PRODUCT
from sidekick.db import app_url, migrate

PW = "restartpw1"


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_api(db_url):
    port = _port()
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "sidekick.app:app_from_env",
                          "--host", "127.0.0.1", "--port", str(port)],
                         env={**os.environ, "DATABASE_URL": db_url}, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(url + "/health").status_code == 200:
                return p, url
        except httpx.HTTPError:
            time.sleep(0.2)
    p.kill()
    raise RuntimeError("API did not start")


def test_data_survives_api_and_db_restart(tmp_path):
    pgdata = tmp_path / "pgdata"
    srv = pgserver.get_server(pgdata, cleanup_mode="stop")
    migrate(srv.get_uri(), PW)
    api, url = _start_api(app_url(srv.get_uri(), PW))
    try:
        r = httpx.post(url + "/auth/register", json={"owner_name": "P", "business_name": "Usaha Restart",
                       "email": "restart@contoh.id", "password": "rahasia-123", "consent": True})
        j = r.json()
        h = {"Authorization": f"Bearer {j['token']}"}
        bid = j["businesses"][0]["business_id"]
        p = httpx.post(f"{url}/businesses/{bid}/products", json=PRODUCT, headers=h).json()
        before = httpx.get(f"{url}/businesses/{bid}/products/{p['product_id']}", headers=h).json()
    finally:
        api.kill()
        api.wait()
        srv.cleanup()  # stops this test's own Postgres
    srv2 = pgserver.get_server(pgdata, cleanup_mode="stop")
    try:
        assert migrate(srv2.get_uri(), PW) == []
        api2, url2 = _start_api(app_url(srv2.get_uri(), PW))
        try:
            after = httpx.get(f"{url2}/businesses/{bid}/products/{p['product_id']}", headers=h).json()
            assert after == before  # same session token still valid, same product, same values
            assert httpx.get(f"{url2}/me", headers=h).json()["businesses"][0]["product_count"] == 1
        finally:
            api2.kill()
            api2.wait()
    finally:
        srv2.cleanup()
