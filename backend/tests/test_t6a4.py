"""T6a-4: Reporting + Critic interpret a stored What-If scenario or plan; Konsultasi Bisnis can ask about them.

Numbers come only from the stored Python results. Model answers are controlled (MockTransport): no network.
"""
import json

import psycopg
import pytest
from psycopg.rows import dict_row

from conftest import register
from helpers_review import ops_draft
from sidekick import personal
from test_analysis import demo_workspace, product, sql
from test_review import base, ready
from test_t6a import (PRICE10, SUP, TODAY, ob, plan, put_params, sell, daily, setup, stock, supply_zero, wb,  # noqa: F401
                      whatif)
from test_postrelease import live, net  # noqa: F401


def scen(c, a, pid, **over):
    return whatif(c, a, pid, wb(**over), "scenarios", 201)["scenario_id"]


def interp(c, a, pid, kind, sid, expect=(200, 202)):
    r = c.post(f"{ob(a, pid)}/{kind}/{sid}/interpretation", json={}, headers=a["h"])
    assert r.status_code in expect, r.text
    if "rec_run_id" not in r.json():
        return r
    return c.get(f"/businesses/{a['bid']}/recommendation-runs/{r.json()['rec_run_id']}", headers=a["h"]).json()


def published(run):
    return next(r for r in run["recommendations"] if r["stage"] == "diterbitkan")


def failed_checks(run):
    return {d["check"] for rv in run["reviews"] for d in rv["deterministic"] if not d["ok"]}


def fix_nothing(net, **bad):
    """Reporting (and its single revision) keep returning the same wrong draft: the model does not comply."""
    net.hooks["reporting"] = net.hooks["reporting_revision"] = lambda p: json.dumps(ops_draft(p, **bad))


# ---- U11 through HTTP ---------------------------------------------------------------------------
def test_u11_interpretation_says_still_profitable_with_the_profit_change_and_leaves_the_price(live, net, db):
    a = register(live)
    pid = product(live, a, PRICE10)
    s1 = scen(live, a, pid)                                           # A: 10000 x 100, cost 6000/250000 -> 150000; B 9000 x 120 -> 110000
    run = interp(live, a, pid, "scenarios", s1)
    assert run["status"] == "diterbitkan" and run["scenario_id"] == s1 and run["stale"] is False
    pub = published(run)["claims"][0]
    assert "masih untung" in pub["text"].lower() and "40.000" in pub["text"] and pub["refs"][0] == {"type": "skenario", "id": s1, "quote": None}
    assert pub["figures"] == {"laba_b": "110000", "perubahan_laba": "-40000"}      # level and change are two numbers
    assert run["reviews"][-1]["verdict"] == "Terkonfirmasi" and run["model"] == "test-model"
    assert ready(live, a, pid)["basis"]["tinjauan_terakhir"] is None                # its Critic verdict is not the version review
    assert run["recommendations"][-1]["model_status"] is None                      # an interpretation is not a readiness opinion
    assert str(sql(db, "SELECT price FROM product_versions WHERE product_id=%s", pid)[0][0]) == "10000.00"
    assert ready(live, a, pid)["model_opinion"] is None                              # the version's readiness is untouched
    assert live.get(base(a, pid) + "/recommendation-run", headers=a["h"]).status_code == 404   # not a version recommendation
    loss = interp(live, a, pid, "scenarios", scen(live, a, pid, b={"price": "9000", "units": "80"}))      # B -10000: loss
    assert loss["status"] == "diterbitkan" and "rugi" in published(loss)["claims"][0]["text"].lower()
    even = interp(live, a, pid, "scenarios", scen(live, a, pid, b={"price": "8500", "units": "100"}))     # break even
    assert even["status"] == "diterbitkan" and "impas" in published(even)["claims"][0]["text"].lower()
    again = live.get(f"{ob(a, pid)}/scenarios/{s1}/interpretation", headers=a["h"]).json()
    assert again["rec_run_id"] == run["rec_run_id"]


def test_critic_rejects_a_draft_that_says_loss_or_misquotes_the_numbers(live, net):
    a = register(live)
    pid = product(live, a, PRICE10)
    s1 = scen(live, a, pid)
    # "rugi" next to a stored profit: the Critic's own correction (the stored words) is applied in the one revision
    net.hooks["reporting"] = lambda p: json.dumps(ops_draft(p, text="Rugi: laba B Rp110.000 turun Rp40.000."))
    run = interp(live, a, pid, "scenarios", s1)
    c = published(run)["claims"][0]
    assert run["status"] == "diterbitkan" and "level_laba" in failed_checks(run)
    assert "rugi" in c["original_text"].lower() and "masih untung" in c["text"].lower() and c["correction"]
    # the model refuses to correct: nothing is published, one data question remains
    fix_nothing(net, text="Rugi: laba B Rp110.000 turun Rp40.000.")
    stuck = interp(live, a, pid, "scenarios", s1)
    assert stuck["status"] == "perlu_data" and not stuck["published"] and stuck["data_question"]
    for bad, check in (({"figures": {"laba_b": "120000"}}, "angka_hitungan"),                    # wrong profit
                       ({"figures": {"laba_b": "110000", "perubahan_laba": "40000"}}, "angka_hitungan"),   # sign of the change
                       ({"text": "Masih untung, laba B Rp125.000."}, "angka_teks"),                 # amount not in the stored result
                       ({"text": "Masih untung dan laba naik Rp40.000."}, "arah_laba"),            # profit fell, not rose
                       ({"figures": {"unit_c": "5"}}, "angka_hitungan")):                           # no such stored number
        fix_nothing(net, **bad)
        r = interp(live, a, pid, "scenarios", s1)
        assert r["status"] == "perlu_data" and check in failed_checks(r), (bad, failed_checks(r))


# ---- insufficient evidence ----------------------------------------------------------------------------
def test_a_plan_without_data_or_a_scenario_without_costs_asks_for_data_and_calls_no_model(live, net, db):
    a, pid = setup(live, SUP, n=30, units=30)
    pl = plan(live, a, pid)                                           # only sales: no stock, supply, reserve
    assert pl["action"]["produce"] is None and pl["missing"]
    run = interp(live, a, pid, "plans", pl["plan_id"])
    assert run["status"] == "perlu_data" and not run["recommendations"] and "stok" in run["data_question"].lower()
    b = register(live)
    sid = product(live, b, PRICE10)
    nocost = whatif(live, b, sid, wb(variable_cost=None, fixed_cost=None), "scenarios", 201)["scenario_id"]
    run = interp(live, b, sid, "scenarios", nocost)
    assert run["status"] == "perlu_data" and not run["recommendations"] and "biaya" in run["data_question"].lower()
    assert net.calls.get("reporting", 0) == 0 and net.calls.get("critic", 0) == 0


def test_u08_plan_interpretation_cites_the_plan_and_a_stale_plan_is_refused(live, net, db):
    a, pid = setup(live, SUP, n=30, units=30)
    stock(live, a, pid, 5, d=0)
    supply_zero(live, a, pid, d=-1)
    put_params(live, a, pid, reserve=0, batch=1, capacity=100, shelf_life_days=3)
    pl = plan(live, a, pid)
    assert pl["action"]["produce"] == "25"
    run = interp(live, a, pid, "plans", pl["plan_id"])
    c = published(run)["claims"][0]
    assert run["status"] == "diterbitkan" and run["scenario_id"] is None and c["refs"][0]["type"] == "rencana" and "25" in c["text"]
    fix_nothing(net, figures={"permintaan": "30", "produce": "30"})
    assert interp(live, a, pid, "plans", pl["plan_id"])["status"] == "perlu_data"      # production number differs from the plan
    sell(live, a, pid, [["N1", str(TODAY.isoformat()), "", "31", "kemasan", "32000"]])   # new sales: the plan is stale
    r = live.post(f"{ob(a, pid)}/plans/{pl['plan_id']}/interpretation", json={}, headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] == "subject_stale"
    assert live.get(f"{ob(a, pid)}/plans/{pl['plan_id']}/interpretation", headers=a["h"]).json()["stale"] is True


# ---- isolation -------------------------------------------------------------------------------
def test_a_scenario_of_another_product_or_business_cannot_be_interpreted_or_cited(live, net, db):
    a = register(live)
    sql(db, "UPDATE entitlements SET product_limit=3 WHERE business_id=%s", a["bid"])
    p1, p2 = product(live, a, PRICE10), product(live, a, {**PRICE10, "name": "Kue lapis"})
    s1, s2 = scen(live, a, p1), scen(live, a, p2)
    # another product of the same business: not found under this product, and a draft may not cite it
    assert live.post(f"{ob(a, p1)}/scenarios/{s2}/interpretation", json={}, headers=a["h"]).status_code == 404
    net.hooks["reporting"] = lambda p: json.dumps(ops_draft(p, refs=[{"type": "skenario", "id": s2}]))
    run = interp(live, a, p1, "scenarios", s1)
    assert run["status"] == "ditahan" and "produk/versi lain" in run["hold_reason"] and not run["published"]
    # another subject of the same product (current but not the one asked about): the Critic's Python check fails it
    s1b = scen(live, a, p1, b={"price": "9000", "units": "80"})
    net.hooks["reporting"] = net.hooks["reporting_revision"] = lambda p: json.dumps(
        ops_draft(p, refs=[{"type": "skenario", "id": s1b}]))
    run = interp(live, a, p1, "scenarios", s1)
    assert run["status"] == "perlu_data" and "rujukan_subjek" in failed_checks(run)
    # another business
    other = register(live)
    assert live.post(f"{ob(a, p1)}/scenarios/{s1}/interpretation", json={}, headers=other["h"]).status_code in (403, 404)
    assert live.get(f"/businesses/{other['bid']}/refs/skenario/{s1}", headers=other["h"]).status_code == 404
    assert sql(db, "SELECT count(*) FROM recommendation_runs WHERE scenario_id=%s", s2)[0][0] == 0
    with pytest.raises(psycopg.errors.RaiseException):   # the database refuses a foreign ref too (ref_scope)
        with psycopg.connect(db.admin_url) as c:
            rid = c.execute("INSERT INTO recommendation_runs (business_id, product_id, version_id, mode, status, scenario_id, created_by) "
                            "SELECT business_id, product_id, version_id, 'live', 'ditahan', id, created_by FROM whatif_scenarios WHERE id=%s "
                            "RETURNING id", (s1,)).fetchone()[0]
            rec = c.execute("INSERT INTO recommendations (business_id, product_id, version_id, rec_run_id, seq, stage, summary, claims) "
                            "SELECT business_id, product_id, version_id, id, 1, 'draf', 's', '[]' FROM recommendation_runs WHERE id=%s "
                            "RETURNING id", (rid,)).fetchone()[0]
            c.execute("INSERT INTO recommendation_refs (business_id, product_id, version_id, recommendation_id, claim_id, ref_type, ref_id) "
                      "SELECT business_id, product_id, version_id, %s, 'k', 'skenario', %s FROM recommendation_runs WHERE id=%s",
                      (rec, s2, rid))


# ---- revising a scenario ------------------------------------------------------------------------------
def test_revising_a_scenario_marks_its_interpretation_stale_and_the_old_one_cannot_be_cited(live, net, db):
    a = register(live)
    pid = product(live, a, PRICE10)
    s1 = scen(live, a, pid)
    old = interp(live, a, pid, "scenarios", s1)
    assert old["status"] == "diterbitkan" and old["stale"] is False
    r = live.post(f"{ob(a, pid)}/scenarios/{s1}/revise", json={"b": {"units": "80"}}, headers=a["h"])
    assert r.status_code == 201
    s2 = r.json()["scenario_id"]
    got = live.get(f"{ob(a, pid)}/scenarios/{s1}/interpretation", headers=a["h"]).json()
    assert got["stale"] is True and got["superseded_by"] == s2 and got["published"]   # kept, but marked: not current any more
    ref = live.get(f"/businesses/{a['bid']}/refs/skenario/{s1}", headers=a["h"]).json()
    assert ref["superseded"] is True
    stale = live.post(f"{ob(a, pid)}/scenarios/{s1}/interpretation", json={}, headers=a["h"])
    assert stale.status_code == 409 and stale.json()["code"] == "subject_stale"
    new = interp(live, a, pid, "scenarios", s2)
    assert new["status"] == "diterbitkan" and new["stale"] is False and "rugi" in published(new)["claims"][0]["text"].lower()
    assert live.get(f"{ob(a, pid)}/scenarios/{s2}/interpretation", headers=a["h"]).json()["rec_run_id"] == new["rec_run_id"]
    # a chain still running when the scenario is revised stops: its draft would cite a superseded scenario
    net.hooks["reporting"] = lambda p: (live.post(f"{ob(a, pid)}/scenarios/{s2}/revise", json={"b": {"units": "90"}}, headers=a["h"]),
                                        json.dumps(ops_draft(p)))[1]
    mid = interp(live, a, pid, "scenarios", s2)
    assert mid["status"] in ("ditahan", "perlu_data") and not mid["published"]


# ---- Konsultasi Bisnis about operations results ---------------------------------------------------
def test_consultation_retrieves_the_newest_scenario_forecast_and_plan_and_checks_its_citations(live, net, db):
    a, pid = setup(live, SUP, n=30, units=30)
    stock(live, a, pid, 5, d=0)
    supply_zero(live, a, pid, d=-1)
    put_params(live, a, pid, reserve=0, batch=1, capacity=100, shelf_life_days=3)
    pl = plan(live, a, pid)
    s1 = scen(live, a, pid)
    seen = {}

    def answer(p):
        seen["evidence"] = p["evidence"]
        ev = next(e for e in p["evidence"] if e["type"] == seen["want"])
        return json.dumps({"answer": "Menurut hasil hitung tersimpan.", "refs": [{"type": ev["type"], "id": ev["id"]}]})
    net.hooks["consult"] = answer
    url = base(a, pid) + "/consultation/messages"
    seen["want"] = "skenario"
    r = live.post(url, json={"message": "Apa hasil skenario harga turun dan laba bulanan?"}, headers=a["h"])
    assert r.status_code == 201, r.text
    j = r.json()
    types = {e["type"] for e in seen["evidence"]}
    assert {"skenario", "rencana", "prakiraan"} <= types and j["provider_called"] and j["reply"]["refs"][0]["type"] == "skenario"
    assert j["quota"]["used"] == 1                                    # same quota as every consultation question
    seen["want"] = "rencana"
    assert live.post(url, json={"message": "Berapa rencana produksi?"}, headers=a["h"]).json()["reply"]["refs"][0]["id"] == pl["plan_id"]
    # a scenario that was recalculated is no longer retrieved, and citing it is refused without using quota
    s2 = live.post(f"{ob(a, pid)}/scenarios/{s1}/revise", json={"b": {"units": "80"}}, headers=a["h"]).json()["scenario_id"]
    seen["want"] = "skenario"
    live.post(url, json={"message": "Apa hasil skenario harga turun?"}, headers=a["h"])
    assert [e["id"] for e in seen["evidence"] if e["type"] == "skenario"] == [s2]
    used = live.post(url, json={"message": "skenario harga"}, headers=a["h"]).json()["quota"]["used"]
    net.hooks["consult"] = lambda p: json.dumps({"answer": "x", "refs": [{"type": "skenario", "id": s1}]})
    bad = live.post(url, json={"message": "skenario harga"}, headers=a["h"])
    # S1: the superseded citation is dropped and, with no supported claim left, the reply asks for data (no 502)
    assert bad.status_code == 201 and bad.json()["reply"]["insufficient"] and bad.json()["reply"]["refs"] == []
    assert bad.json()["reply"]["dropped_refs"] == 1 and "x" != bad.json()["reply"]["content"]
    q = live.get(base(a, pid) + "/consultation", headers=a["h"]).json()
    assert q["messages"][-1]["role"] == "konsultan"
    assert sql(db, "SELECT used FROM chat_usage WHERE business_id=%s", a["bid"])[0][0] == used + 1   # an answer was given: counted once


# ---- personal mode and the Data Demo fixture ------------------------------------------------------
def test_personal_cli_round_trip_for_a_scenario(live, net, db):
    a = register(live)
    pid = product(live, a, PRICE10)
    s1 = scen(live, a, pid)
    with psycopg.connect(db.admin_url, row_factory=dict_row) as c:
        vid = str(c.execute("SELECT id FROM product_versions WHERE product_id=%s", (pid,)).fetchone()["id"])
        inp = personal.export_input(c, vid, "reporting", scenario=s1)
        assert inp["subject"] == {"type": "skenario", "id": s1} and inp["calculations"][0]["result"]["b"]["profit"] == "110000"
        assert personal.import_output(c, vid, "reporting", json.dumps(ops_draft(inp)), scenario=s1)["status"] == "menunggu_pemilik"
        crit = personal.export_input(c, vid, "critic", scenario=s1)
        assert crit["subject"]["id"] == s1 and crit["sources"][0]["type"] == "skenario"
        assert personal.import_output(c, vid, "critic", json.dumps({"verdict": "Terkonfirmasi"}), scenario=s1)["status"] == "diterbitkan"
        c.commit()
    assert sql(db, "SELECT count(*) FROM recommendation_runs WHERE version_id=%s AND scenario_id IS NULL", vid)[0][0] == 0


def test_fixture_interprets_the_demo_product_only_and_labels_it_data_demo(live, db):
    a = register(live)
    bid = demo_workspace(db, live, a)
    demo = {**a, "bid": bid}
    pid = product(live, demo, {**PRICE10, "name": "Pouch kabel lipat", "price": "10000"}, bid)
    s1 = whatif(live, demo, pid, wb(), "scenarios", 201)["scenario_id"]
    run = interp(live, demo, pid, "scenarios", s1)
    assert run["mode"] == "fixture" and run["status"] == "diterbitkan"
    c = published(run)["claims"][0]
    assert "Data Demo" in c["text"] and "masih untung" in c["text"].lower()
