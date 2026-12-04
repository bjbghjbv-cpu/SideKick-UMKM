"""Vercel entry: serve the FastAPI app under /api (same origin as the Flutter web build).

Routes in the app have no prefix (/health, /auth/...); vercel.json rewrites /api/* here and the mount strips /api.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import os  # noqa: E402

from fastapi import FastAPI  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402


def _unconfigured() -> FastAPI:
    # Missing DATABASE_URL must give a readable 503, not a crashed import.
    inner = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @inner.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    def _503(path: str):
        return JSONResponse({"message": "Server belum dikonfigurasi: DATABASE_URL belum diatur."}, status_code=503)

    return inner


if os.environ.get("DATABASE_URL"):
    from sidekick.app import app_from_env  # noqa: E402

    inner_app = app_from_env()
else:
    inner_app = _unconfigured()

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/api", inner_app)
