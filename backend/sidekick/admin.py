"""Administrative commands. CLI only; deliberately NOT exposed over HTTP.

  uv run python -m sidekick.admin grant <email> penguji_hackathon   (tester flag, 5 personas; plan and other limits unchanged)
  uv run python -m sidekick.admin plan <email> gratis|pro|kemitraan  (sets the commercial plan of every workspace of the user)
  uv run python -m sidekick.admin demo <email> [name]               (empty demo workspace for fixtures)
"""
import os
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

GRANTS = {"penguji_hackathon": {"persona_limit": 5}}
# plan -> (product_limit, chat_daily_limit); None = unlimited. persona_limit is not part of a plan (only the tester flag changes it).
PLAN_LIMITS = {"gratis": (1, 10), "pro": (None, None), "kemitraan": (None, None)}


def _user(c, email):
    u = c.execute("SELECT id FROM users WHERE lower(email)=lower(%s)", (email,)).fetchone()
    if not u:
        raise SystemExit("Pengguna tidak ditemukan.")
    return u


def grant(admin_url: str, email: str, plan: str) -> int:
    if plan not in GRANTS:
        raise SystemExit(f"Hak tidak dikenal: {plan}. Pilihan: {', '.join(GRANTS)}")
    with psycopg.connect(admin_url, autocommit=False, row_factory=dict_row) as c:
        u = _user(c, email)
        # every workspace of the user (demo included); the plan and the product/chat limits are left as they are
        r = c.execute(
            "UPDATE entitlements SET tester=true, persona_limit=%s, updated_at=now() WHERE business_id IN "
            "(SELECT b.id FROM businesses b JOIN business_members m ON m.business_id=b.id "
            "WHERE m.user_id=%s)", (GRANTS[plan]["persona_limit"], u["id"]))
        return r.rowcount


def set_plan(admin_url: str, email: str, plan: str) -> int:
    if plan not in PLAN_LIMITS:
        raise SystemExit(f"Paket tidak dikenal: {plan}. Pilihan: {', '.join(PLAN_LIMITS)}")
    prod, chat = PLAN_LIMITS[plan]
    with psycopg.connect(admin_url, autocommit=False, row_factory=dict_row) as c:
        u = _user(c, email)
        # data is never touched: a downgrade only closes Pro features; what exists stays readable
        r = c.execute(
            "UPDATE entitlements SET plan=%s, product_limit=%s, chat_daily_limit=%s, updated_at=now() WHERE business_id IN "
            "(SELECT b.id FROM businesses b JOIN business_members m ON m.business_id=b.id WHERE m.user_id=%s)",
            (plan, prod, chat, u["id"]))
        return r.rowcount


def create_demo(admin_url: str, email: str, name: str = "Usaha Demo (Data Demo)") -> str:
    with psycopg.connect(admin_url, autocommit=False, row_factory=dict_row) as c:
        u = c.execute("SELECT id FROM users WHERE lower(email)=lower(%s)", (email,)).fetchone()
        if not u:
            raise SystemExit("Pengguna tidak ditemukan.")
        b = c.execute("INSERT INTO businesses (name, created_by, is_demo) VALUES (%s,%s,true) RETURNING id",
                      (name, u["id"])).fetchone()["id"]
        c.execute("INSERT INTO business_members (business_id, user_id) VALUES (%s,%s)", (b, u["id"]))
        top = c.execute("SELECT e.plan, e.tester, e.persona_limit, e.product_limit, e.chat_daily_limit FROM entitlements e "
                        "JOIN business_members m ON m.business_id=e.business_id WHERE m.user_id=%s "
                        "ORDER BY (e.plan <> 'gratis') DESC, e.persona_limit DESC LIMIT 1", (u["id"],)).fetchone() or             {"plan": "gratis", "tester": False, "persona_limit": 3, "product_limit": 1, "chat_daily_limit": 10}
        c.execute("INSERT INTO entitlements (business_id, plan, tester, persona_limit, product_limit, chat_daily_limit) "
                  "VALUES (%s,%s,%s,%s,%s,%s)", (b, top["plan"], top["tester"], top["persona_limit"], top["product_limit"],
                                                  top["chat_daily_limit"]))
        return str(b)


def admin_url_from_env():
    """(url, close). ADMIN_DATABASE_URL, else the local pgserver data dir.

    close() stops Postgres (pg_ctl fast) only if THIS process had to start it; a server that was
    already running (start-dev) is left alone. Stale handle lists make pgserver's own cleanup unreliable.
    """
    if os.environ.get("ADMIN_DATABASE_URL"):
        return os.environ["ADMIN_DATABASE_URL"], lambda: None
    import pgserver
    from pgserver._commands import pg_ctl
    pgdata = Path(os.environ.get("PGDATA_DIR", Path(__file__).resolve().parent.parent / "pgdata"))
    pidfile = pgdata / "postmaster.pid"
    was_running = pidfile.exists() and _alive(pidfile)
    srv = pgserver.get_server(pgdata, cleanup_mode="stop")

    def close():
        srv.cleanup()
        if not was_running and pidfile.exists():
            pg_ctl(["-w", "-m", "fast", "stop"], pgdata=pgdata, user=srv.system_user)
    return srv.get_uri(), close


def _alive(pidfile: Path) -> bool:
    import psutil
    try:
        return psutil.pid_exists(int(pidfile.read_text().splitlines()[0]))
    except (OSError, ValueError, IndexError):
        return False


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("grant", "demo", "plan"):
        print(__doc__)
        return 2
    url, close = admin_url_from_env()
    try:
        if argv[0] == "grant":
            if len(argv) != 3:
                print(__doc__)
                return 2
            print(f"{grant(url, argv[1], argv[2])} usaha diperbarui ke {argv[2]}.")
        elif argv[0] == "plan":
            if len(argv) != 3:
                print(__doc__)
                return 2
            print(f"{set_plan(url, argv[1], argv[2])} usaha diperbarui ke paket {argv[2]}.")
        else:
            print("business_id demo:", create_demo(url, argv[1], *argv[2:3]))
    finally:
        close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
