"""Database plumbing: migration runner, app-role bootstrap, request transactions."""
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
APP_ROLE = "sidekick_app"


def app_url(admin_url: str, password: str) -> str:
    """Same server and database as the admin URL, but as the restricted API role."""
    p = urlsplit(admin_url)
    # Hosted poolers (Supabase) name users "<role>.<project-ref>": keep the admin user's suffix.
    suffix = (p.username or "").partition(".")[2]
    user = f"{APP_ROLE}.{suffix}" if suffix else APP_ROLE
    port = f":{p.port}" if p.port else ""
    return urlunsplit(p._replace(netloc=f"{user}:{password}@{p.hostname}{port}"))


def migrate(admin_url: str, app_password: str) -> list[str]:
    """Create the API role, apply pending numbered migrations. Idempotent. Returns applied names."""
    applied: list[str] = []
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(727001)")
        try:
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (APP_ROLE,)).fetchone()
            # DDL cannot take bind parameters; password is generated locally (hex) or validated here.
            if not app_password.isalnum():
                raise ValueError("app db password must be alphanumeric")
            verb = "ALTER" if exists else "CREATE"
            conn.execute(
                f"{verb} ROLE {APP_ROLE} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS "
                f"PASSWORD '{app_password}'"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
            for f in sorted(MIGRATIONS.glob("[0-9]*.sql")):
                if f.name in done:
                    continue
                with conn.transaction():
                    conn.execute(f.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (f.name,))
                applied.append(f.name)
        finally:
            conn.execute("SELECT pg_advisory_unlock(727001)")
    return applied


def make_pool(url: str) -> ConnectionPool:
    return ConnectionPool(url, min_size=1, max_size=10, open=True, kwargs={"autocommit": False, "row_factory": dict_row,
                                                   "prepare_threshold": None})  # no server-side prepared statements: safe behind a transaction pooler


@contextmanager
def tx(pool: ConnectionPool, user_id: str | None = None):
    """One transaction; the acting user is set for Postgres RLS and cleared at commit/rollback."""
    with pool.connection() as conn:
        if user_id:
            conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
        yield conn
