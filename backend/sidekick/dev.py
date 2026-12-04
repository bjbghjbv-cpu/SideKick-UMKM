"""Local dev launcher: start Postgres (pgserver, loopback only), migrate, serve the API.

Run: `uv run python -m sidekick.dev`  (or `./start-dev.ps1`). Stops only the Postgres it started.
"""
import os
import secrets
from pathlib import Path

import pgserver
import uvicorn
from dotenv import load_dotenv

from .db import app_url, migrate

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    env_file = ROOT / ".env"
    load_dotenv(env_file)
    if not os.environ.get("SIDEKICK_APP_DB_PASSWORD"):
        os.environ["SIDEKICK_APP_DB_PASSWORD"] = secrets.token_hex(16)  # local secret, .env is gitignored
        with env_file.open("a", encoding="utf-8") as f:
            f.write(f"SIDEKICK_APP_DB_PASSWORD={os.environ['SIDEKICK_APP_DB_PASSWORD']}\n")
    pw = os.environ["SIDEKICK_APP_DB_PASSWORD"]
    pgdata = Path(os.environ.get("PGDATA_DIR", ROOT / "pgdata"))
    server = pgserver.get_server(pgdata, cleanup_mode="stop")
    try:
        admin = server.get_uri()
        print("migrasi diterapkan:", migrate(admin, pw) or "tidak ada (sudah terbaru)")
        os.environ["DATABASE_URL"] = app_url(admin, pw)
        os.environ.setdefault("CORS_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080")
        os.environ.setdefault("DEV_OUTBOX_DIR", str(ROOT / "outbox"))
        uvicorn.run("sidekick.app:app_from_env", factory=True, host="127.0.0.1",
                    port=int(os.environ.get("PORT", "8000")))
    finally:
        server.cleanup()


if __name__ == "__main__":
    main()
