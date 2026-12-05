"""F7: pool connections never prepare statements. F8: refs of a soft-deleted product are not readable."""
from conftest import register
from sidekick.db import make_pool
from test_analysis import base, live, net, product, sql, start  # noqa: F401  (fixtures)


def test_f7_pool_connections_do_not_use_server_side_prepared_statements(db):
    pool = make_pool(db.app_url)
    try:
        with pool.connection() as conn:
            assert conn.prepare_threshold is None
    finally:
        pool.close()


def test_f8_ref_of_a_deleted_product_is_not_found(live, db):
    a = register(live)
    pid = product(live, a)
    assert start(live, a, pid).status_code == 202
    eid = sql(db, "SELECT id FROM evidence WHERE product_id=%s LIMIT 1", pid)[0][0]
    url = f"/businesses/{a['bid']}/refs/pesaing/{eid}"
    assert live.get(url, headers=a["h"]).status_code == 200
    assert live.delete(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).status_code == 204
    assert live.get(url, headers=a["h"]).status_code == 404
