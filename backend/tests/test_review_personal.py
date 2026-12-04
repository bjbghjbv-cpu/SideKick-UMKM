"""T4a personal mode: reporting and critic roles on the same contracts, via the CLI functions (no network)."""
import json
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row

from helpers_review import good_draft
from sidekick import personal
from sidekick.roles import ContractError
from test_review import analysed, live, net, ready  # noqa: F401  (fixtures)


def test_personal_reporting_and_critic_round_trip_with_one_revision(live, net, db):
    a, pid = analysed(live)
    with psycopg.connect(db.admin_url, row_factory=dict_row) as c:
        vid = str(c.execute("SELECT id FROM product_versions WHERE product_id=%s", (pid,)).fetchone()["id"])
        inp = personal.export_input(c, vid, "reporting")
        assert inp["role"] == "reporting" and inp["calculations"] and inp["facts"]
        bad = good_draft(inp)
        bad["claims"][0]["refs"].append({"type": "reaksi", "id": str(uuid.uuid4())})
        with pytest.raises(ContractError, match="tidak ada"):  # invented ref: nothing stored
            personal.import_output(c, vid, "reporting", json.dumps(bad))
        c.rollback()  # the failed import left nothing behind, not even the chain it would have joined
        inp = personal.export_input(c, vid, "reporting")
        d = good_draft(inp)
        assert personal.import_output(c, vid, "reporting", json.dumps(d))["status"] == "menunggu_pemilik"
        crit_in = personal.export_input(c, vid, "critic")
        assert crit_in["attempt"] == 1 and crit_in["sources"][0]["text"]  # original sources, not paraphrase
        res = personal.import_output(c, vid, "critic", json.dumps({"verdict": "Turunkan keyakinan", "reasons": ["terlalu tegas"]}))
        assert res["status"] == "menunggu_pemilik"  # waiting for the single revision
        rev_in = personal.export_input(c, vid, "reporting")
        assert rev_in["role"] == "reporting_revision" and rev_in["review"]["verdict"] == "Turunkan keyakinan"
        personal.import_output(c, vid, "reporting", json.dumps(d))
        with pytest.raises(personal.PersonalError):  # a second revision does not exist
            personal.export_input(c, vid, "reporting")
        fin = personal.import_output(c, vid, "critic", json.dumps({"verdict": "Terkonfirmasi"}))
        assert fin["status"] == "diterbitkan"
        c.commit()
        stages = [r["stage"] for r in c.execute("SELECT stage FROM recommendations WHERE version_id=%s ORDER BY seq", (vid,))]
        assert stages == ["draf", "revisi", "diterbitkan"]
    assert ready(live, a, pid)["model_opinion"] == "Siap Uji Pasar Terbatas"
