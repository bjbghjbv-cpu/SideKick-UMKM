"""0024 applies on an empty DB and upgrades a database that stopped at 0023 (old rows keep working)."""
import shutil
import secrets

import pgserver
import psycopg

import sidekick.db as dbmod


def test_0024_upgrades_a_0023_database_and_old_forecasts_get_anchor_from_cutoff(tmp_path, monkeypatch):
    old = tmp_path / "mig"
    old.mkdir()
    for f in dbmod.MIGRATIONS.glob("[0-9]*.sql"):
        if f.name < "0024":
            shutil.copy(f, old / f.name)
    pw = secrets.token_hex(8)
    server = pgserver.get_server(tmp_path / "pg", cleanup_mode="stop")
    try:
        monkeypatch.setattr(dbmod, "MIGRATIONS", old)
        assert dbmod.migrate(server.get_uri(), pw)[-1].startswith("0023")
        with psycopg.connect(server.get_uri(), autocommit=True) as c:
            uid = c.execute("INSERT INTO users (email, owner_name, password_hash, consented_at) VALUES ('m@x.id','M','x',now()) RETURNING id").fetchone()[0]
            bid = c.execute("INSERT INTO businesses (name, created_by) VALUES ('U',%s) RETURNING id", (uid,)).fetchone()[0]
            pid = c.execute("INSERT INTO products (business_id, created_by) VALUES (%s,%s) RETURNING id", (bid, uid)).fetchone()[0]
            c.execute("INSERT INTO sales_forecasts (business_id, product_id, cutoff, horizon, unit, method, eligible_days, run_start, series, "
                      "data_revision, sources, origin, created_by) VALUES (%s,%s,'2026-06-14',7,'u','m',30,'2026-05-16','[]',1,'{}','Data Aktual',%s)",
                      (bid, pid, uid))
        monkeypatch.undo()   # the real migrations folder again
        assert dbmod.migrate(server.get_uri(), pw) == ["0024_forecast_anchor.sql"]
        with psycopg.connect(server.get_uri()) as c:
            assert str(c.execute("SELECT anchor_on FROM sales_forecasts").fetchone()[0]) == "2026-06-14"
    finally:
        server.cleanup()
