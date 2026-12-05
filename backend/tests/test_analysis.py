"""T3a: F03 competitors, F04 reactions, F05 interviews, F14 chat quota (U02, U03, U12 quota part).

Real local Postgres. Provider behaviour is exercised with controlled Anthropic/Tavily responses
(httpx.MockTransport): no network, no keys, no paid calls.
"""
import json
import threading
import uuid
from datetime import datetime, timezone

import httpx2 as httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import PRODUCT, register
from helpers_ai import OFFERS, PAGES, SETTINGS, FakeNet
from sidekick import admin
from sidekick.app import create_app
from sidekick.config import Settings
from sidekick.providers import ProviderError
from sidekick.store import local_day

COFFEE = {**PRODUCT, "name": "Kopi susu botol", "description": "Kopi susu siap minum", "industry": "F&B",
          "price": "50000", "unit": "kantong 250 g", "target": "Pekerja kantor"}


@pytest.fixture
def net():
    return FakeNet()


@pytest.fixture
def live(db, tmp_path, net):
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": net.provider})
    with TestClient(app) as c:
        c.app_ = app
        yield c


@pytest.fixture
def bare(db, tmp_path):  # no keys, no overrides: the real "service not configured" situation
    app = create_app(db.app_url, [], tmp_path / "o", settings=Settings())
    with TestClient(app) as c:
        yield c


def sql(db, q, *a):
    with psycopg.connect(db.admin_url, autocommit=True) as c:
        cur = c.execute(q, a)
        return cur.fetchall() if cur.description else None


def product(c, a, body=None, bid=None):
    r = c.post(f"/businesses/{bid or a['bid']}/products", json=body or COFFEE, headers=a["h"])
    assert r.status_code == 201, r.text
    return r.json()["product_id"]


def base(a, pid, bid=None, n=1):
    return f"/businesses/{bid or a['bid']}/products/{pid}/versions/{n}"


def start(c, a, pid, bid=None, n=1, key=None, mode=None):
    h = {**a["h"], **({"Idempotency-Key": key} if key else {})}
    return c.post(base(a, pid, bid, n) + "/analysis-runs", json={"mode": mode} if mode else {}, headers=h)


def done(c, a, pid, bid=None, n=1, **kw):
    """Start, then read the finished run (the 202 response itself reports the run as queued)."""
    r = start(c, a, pid, bid, n, **kw)
    assert r.status_code in (200, 202), r.text
    return c.get(f"/businesses/{bid or a['bid']}/analysis-runs/{r.json()['run_id']}", headers=a["h"]).json()


def demo_workspace(db, c, a):
    bid = admin.create_demo(db.admin_url, a["email"])
    return bid


def reactions(c, a, pid, bid=None, n=1):
    r = c.get(base(a, pid, bid, n) + "/reactions", headers=a["h"])
    assert r.status_code == 200, r.text
    return r.json()


# ---- U02 -------------------------------------------------------------------------------------
def test_u02_comparison_normalizes_two_and_explains_the_third(live, net):
    a = register(live)
    pid = product(live, a)
    r = start(live, a, pid)
    assert r.status_code == 202 and r.json()["mode"] == "live"
    j = live.get(base(a, pid) + "/competitors", headers=a["h"]).json()
    by = {o["name"]: o for o in j["offers"]}
    assert by["Kopi A"]["normalized_price"] == "200.00" and by["Kopi A"]["normalized_unit"] == "g"
    assert by["Kopi B"]["normalized_price"] == "180.00"
    assert by["Kopi A"]["origin_price"] == "50000.00" and by["Kopi A"]["included"] is True
    c3 = by["Kopi C"]
    assert c3["included"] is False and "Ukuran" in c3["exclusion_reason"] and c3["origin_price"] == "60000.00"
    assert j["comparison"]["low"] == "180.00" and j["comparison"]["high"] == "200.00"
    assert j["comparison"]["indicative"] is False
    assert j["product"]["normalized_price"] == "200.00"  # 50000 / 250 g
    for o in j["offers"]:  # URL, access date and origin travel with every offer
        assert o["url"].startswith("https://") and o["accessed_at"] and o["origin"] == "Data Aktual"


def test_single_comparator_is_indicative_and_no_comparator_has_no_range(live, net):
    a = register(live)
    net.offers = OFFERS[:1]
    pid = product(live, a)
    start(live, a, pid)
    j = live.get(base(a, pid) + "/competitors", headers=a["h"]).json()
    assert j["comparison"]["indicative"] is True
    a2 = register(live)
    net.offers = OFFERS[2:]  # only the sizeless one
    pid2 = product(live, a2)
    start(live, a2, pid2)
    j2 = live.get(base(a2, pid2) + "/competitors", headers=a2["h"]).json()
    assert j2["comparison"]["low"] is None and j2["comparison"]["high"] is None and "pembanding sepadan" in j2["comparison"]["note"]


def test_no_search_results_is_stated_not_invented(live, net):
    a = register(live)
    net.pages = []
    pid = product(live, a)
    start(live, a, pid)
    j = live.get(base(a, pid) + "/competitors", headers=a["h"]).json()
    assert j["offers"] == [] and "tidak menemukan" in j["limits"] and net.calls["research"] == 0


# ---- provider unavailable --------------------------------------------------------------------
def test_provider_unavailable_saves_product_and_fails_actionably(bare):
    a = register(bare)
    pid = product(bare, a)
    r = start(bare, a, pid)
    assert r.status_code == 202
    j = r.json()
    assert j["status"] == "gagal" and "belum dikonfigurasi" in j["failure_reason"] and j["completed_steps"] == 0
    assert reactions(bare, a, pid)["personas"] == []
    assert bare.get(base(a, pid) + "/competitors", headers=a["h"]).json()["offers"] == []
    # nothing started, so the version is still editable (a new version is the only edit anyway, but not analysed)
    assert bare.get(base(a, pid), headers=a["h"]).json()["analysed"] is False
    assert bare.get(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"]).json()["latest_version"]["name"] == COFFEE["name"]


def test_live_flag_without_keys_stays_off():
    assert not Settings(live_flag=True, anthropic_key="x").live_enabled
    assert not Settings(live_flag=False, anthropic_key="x", tavily_key="y").live_enabled
    assert Settings(live_flag=True, anthropic_key="x", tavily_key="y", model="m").live_enabled


# ---- fixture refused in a normal business; demo works ----------------------------------------
def test_fixture_refused_in_normal_business_api_and_db(bare, db):
    a = register(bare)
    pid = product(bare, a)
    r = start(bare, a, pid, mode="fixture")
    assert r.status_code == 409 and r.json()["code"] == "fixture_not_allowed"
    assert bare.get(base(a, pid) + "/analysis-run", headers=a["h"]).status_code == 404
    vid = bare.get(base(a, pid), headers=a["h"]).json()["version_id"]
    with psycopg.connect(db.app_url) as c:  # DB backstop, as the API role and even as admin
        c.execute("SELECT set_config('app.user_id', %s, true)", (a["json"]["user"]["user_id"],))
        with pytest.raises(psycopg.errors.RaiseException, match="Data Demo"):
            c.execute("INSERT INTO analysis_runs (business_id, product_id, version_id, phase, cache_key, mode, "
                      "total_steps) VALUES (%s,%s,%s,'riset_simulasi','k','fixture',5)", (a["bid"], pid, vid))
    with psycopg.connect(db.admin_url) as c, pytest.raises(psycopg.errors.RaiseException):
        c.execute("INSERT INTO evidence (business_id, product_id, version_id, origin, kind, source_ref, observed_at) "
                  "VALUES (%s,%s,%s,'Data Demo','pesaing','https://x.example',now())", (a["bid"], pid, vid))


def test_demo_business_cannot_be_created_by_a_tenant(db):
    with psycopg.connect(db.app_url) as c:
        uid = str(uuid.uuid4())
        c.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
        with pytest.raises(psycopg.errors.Error):
            c.execute("INSERT INTO businesses (name, created_by, is_demo) VALUES ('x', %s, true)", (uid,))


def test_fixture_only_matches_its_own_product(live, db):
    a = register(live)
    bid = demo_workspace(db, live, a)
    pid = product(live, a, {**PRODUCT, "name": "Roti sobek keju"}, bid)  # NOT the canned pouch product
    j = done(live, a, pid, bid)
    assert j["mode"] == "fixture" and j["status"] == "gagal" and "Data Demo hanya tersedia" in j["failure_reason"]
    assert reactions(live, a, pid, bid)["personas"] == []


# ---- U03 -------------------------------------------------------------------------------------
def test_u03_five_personas_one_rejects_visible_before_chat_and_histories_stay_separate(live, db):
    a = register(live)
    admin.grant(db.admin_url, a["email"], "penguji_hackathon")
    assert live.get("/me", headers=a["h"]).json()["businesses"][0]["product_count"] == 0  # stays empty
    bid = demo_workspace(db, live, a)
    pid = product(live, a, PRODUCT, bid)
    run = done(live, a, pid, bid)
    assert run["mode"] == "fixture" and run["status"] == "selesai" and run["completed_steps"] == run["total_steps"] == 7
    rx = reactions(live, a, pid, bid)
    assert rx["counts"] == {"Tertarik": 2, "Ragu": 2, "Menolak": 1, "gagal": 0, "menunggu": 0, "total_persona": 5}
    assert rx["origins"] == ["Data Demo"]
    nay = [p for p in rx["personas"] if p["attitude"] == "Menolak"]
    assert len(nay) == 1 and "terlalu besar" in nay[0]["reason"]
    # no chat exists yet
    pid_ = nay[0]["persona_id"]
    assert live.get(base(a, pid, bid) + f"/personas/{pid_}/interview", headers=a["h"]).json()["messages"] == []
    other = next(p["persona_id"] for p in rx["personas"] if p["attitude"] == "Tertarik")
    for who, text in ((pid_, "Ukuran seperti apa yang pas?"), (other, "Apakah harga ini wajar?")):
        r = live.post(base(a, pid, bid) + f"/personas/{who}/interview/messages", json={"message": text}, headers=a["h"])
        assert r.status_code == 201, r.text
        assert r.json()["reply"]["origin"] == "Data Demo"
    h1 = live.get(base(a, pid, bid) + f"/personas/{pid_}/interview", headers=a["h"]).json()
    h2 = live.get(base(a, pid, bid) + f"/personas/{other}/interview", headers=a["h"]).json()
    assert h1["conversation_id"] != h2["conversation_id"]
    assert [m["content"] for m in h1["messages"]][0] == "Ukuran seperti apa yang pas?" and len(h1["messages"]) == 2
    assert "ukurannya serba tanggung" in h1["messages"][1]["content"]
    assert h2["messages"][1]["content"] != h1["messages"][1]["content"] and len(h2["messages"]) == 2


def test_gratis_gets_three_personas_not_five(live, net):
    a = register(live)
    pid = product(live, a)
    start(live, a, pid)
    assert reactions(live, a, pid)["counts"]["total_persona"] == 3
    assert sum(reactions(live, a, pid)["counts"][k] for k in ("Tertarik", "Ragu", "Menolak")) == 3


def test_interview_needs_reactions_first(live, net):
    a = register(live)
    pid = product(live, a)
    # a persona id that is not in the cohort at all
    r = live.post(base(a, pid) + f"/personas/{uuid.uuid4()}/interview/messages", json={"message": "halo"}, headers=a["h"])
    assert r.status_code == 404
    net.hooks["reaction"] = lambda p: httpx.Response(429, json={"type": "error", "error": {"type": "rate_limit_error", "message": "x"}})
    start(live, a, pid)  # every reaction fails
    rx = reactions(live, a, pid)
    assert rx["counts"]["gagal"] == 3
    r = live.post(base(a, pid) + f"/personas/{rx['personas'][0]['persona_id']}/interview/messages",
                  json={"message": "halo"}, headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] == "reaction_required"


# ---- failure modes via controlled transport --------------------------------------------------
def test_partial_failure_then_persona_retry_leaves_others_untouched(live, net, db):
    a = register(live)
    pid = product(live, a)
    fail = {"on": True}

    def react(p):
        if p["persona"]["profile"]["label"] == "Persona 1" and fail["on"]:
            return httpx.Response(429, json={"type": "error", "error": {"type": "rate_limit_error", "message": "x"}})
        return net.default("reaction", p)
    net.hooks["reaction"] = react
    run = done(live, a, pid)
    assert run["status"] == "sebagian" and run["completed_steps"] == 4 and run["total_steps"] == 5
    rx = reactions(live, a, pid)
    bad = next(p for p in rx["personas"] if p["state"] == "gagal")
    assert "membatasi" in bad["failure_reason"] and rx["counts"]["gagal"] == 1
    before = {p["persona_id"]: p for p in rx["personas"] if p["state"] == "selesai"}
    stamps = sql(db, "SELECT persona_id, updated_at FROM persona_reactions WHERE version_id=%s",
                 live.get(base(a, pid), headers=a["h"]).json()["version_id"])
    calls = net.calls["reaction"]
    fail["on"] = False
    r = live.post(f"/businesses/{a['bid']}/analysis-runs/{run['run_id']}/retry", json={"persona_id": bad["persona_id"]}, headers=a["h"])
    assert r.status_code == 202
    assert net.calls["reaction"] == calls + 1  # only the failed persona was called again
    after = reactions(live, a, pid)
    assert after["counts"]["gagal"] == 0 and after["personas"][bad["position"]]["state"] == "selesai"
    for p in after["personas"]:
        if p["persona_id"] in before:
            assert p["attitude"] == before[p["persona_id"]]["attitude"] and p["reason"] == before[p["persona_id"]]["reason"]
    stamps2 = sql(db, "SELECT persona_id, updated_at FROM persona_reactions WHERE version_id=%s",
                  live.get(base(a, pid), headers=a["h"]).json()["version_id"])
    changed = [x for x, y in zip(sorted(stamps), sorted(stamps2)) if x != y]
    assert [str(c[0]) for c in changed] == [bad["persona_id"]]
    assert live.get(f"/businesses/{a['bid']}/analysis-runs/{run['run_id']}", headers=a["h"]).json()["status"] == "selesai"
    # retrying something that is not failed is refused
    r = live.post(f"/businesses/{a['bid']}/analysis-runs/{run['run_id']}/retry", json={"persona_id": bad["persona_id"]}, headers=a["h"])
    assert r.status_code == 409


@pytest.mark.parametrize("name,hook,expect", [
    ("timeout", lambda p: (_ for _ in ()).throw(httpx.ReadTimeout("slow")), "tepat waktu"),
    ("malformed", lambda p: "bukan json {", "kontrak"),
    ("server error", lambda p: httpx.Response(500, json={"type": "error", "error": {"type": "api_error", "message": "x"}}), "galat 500"),
])
def test_provider_failures_become_persona_failures_not_invented_results(live, net, name, hook, expect):
    a = register(live)
    pid = product(live, a)
    net.hooks["reaction"] = hook
    run = done(live, a, pid)
    assert run["status"] == "sebagian"  # research + cohort succeeded, every persona failed
    rx = reactions(live, a, pid)
    assert rx["counts"]["gagal"] == 3 and all(expect in p["failure_reason"] for p in rx["personas"])
    assert all(p["attitude"] is None for p in rx["personas"])


def test_research_failure_is_retriable_and_keeps_personas(live, net):
    a = register(live)
    pid = product(live, a)
    net.hooks["tavily"] = lambda p: httpx.Response(503, json={})
    run = done(live, a, pid)
    assert run["status"] == "sebagian" and run["completed_steps"] == 4
    comp = live.get(base(a, pid) + "/competitors", headers=a["h"]).json()
    assert comp["offers"] == [] and comp["research_failed"] is True and comp["can_retry"] is True
    del net.hooks["tavily"]
    assert live.post(f"/businesses/{a['bid']}/analysis-runs/{run['run_id']}/retry", json={}, headers=a["h"]).status_code == 202
    j = live.get(f"/businesses/{a['bid']}/analysis-runs/{run['run_id']}", headers=a["h"]).json()
    assert j["status"] == "selesai" and len(live.get(base(a, pid) + "/competitors", headers=a["h"]).json()["offers"]) == 3
    assert net.calls["cohort"] == 1 and net.calls["reaction"] == 3  # successful work was not repeated


def test_research_cannot_cite_a_url_the_search_did_not_return(live, net):
    a = register(live)
    pid = product(live, a)
    net.offers = [{**OFFERS[0], "url": "https://karangan.example.com/tidak-ada"}]
    run = done(live, a, pid)
    assert run["status"] == "sebagian"
    comp = live.get(base(a, pid) + "/competitors", headers=a["h"]).json()
    assert comp["offers"] == [] and comp["research_failed"]


def test_hallucinated_evidence_id_in_reaction_is_rejected(live, net):
    a = register(live)
    pid = product(live, a)

    def react(p):
        d = json.loads(net.default("reaction", p))
        d["evidence_ids"] = [str(uuid.uuid4())]
        return json.dumps(d)
    net.hooks["reaction"] = react
    start(live, a, pid)
    rx = reactions(live, a, pid)
    assert rx["counts"]["gagal"] == 3 and "tidak ada untuk produk/versi ini" in rx["personas"][0]["failure_reason"]


def test_usage_recorded_only_when_reported(live, net, bare):
    a = register(live)
    pid = product(live, a)
    run = done(live, a, pid)
    assert run["usage"]["input_tokens"] == 100 * (1 + 1 + 3) and run["usage"]["output_tokens"] == 20 * 5
    assert "tavily_credits" not in run["usage"]  # Tavily reported none here, nothing invented
    b = register(bare)
    pb = product(bare, b)
    assert start(bare, b, pb).json()["usage"] is None


# ---- idempotency, late responses -------------------------------------------------------------
def test_duplicate_start_uses_same_run_and_identical_input_reuses_work(live, net):
    a = register(live)
    pid = product(live, a)
    r1 = start(live, a, pid, key="klik-1")
    r2 = start(live, a, pid, key="klik-1")
    assert r2.status_code == 200 and r1.json()["run_id"] == r2.json()["run_id"]
    r3 = start(live, a, pid, key="klik-2")  # new key, identical input: same successful run
    assert r3.json()["run_id"] == r1.json()["run_id"] and net.calls["research"] == 1 and net.calls["reaction"] == 3
    assert start(live, a, pid, key="klik-1", mode="live").status_code == 409  # same key, different request


def test_late_response_cannot_overwrite_a_newer_run(db, tmp_path, net):
    state = {"rev": "a"}
    gate_in, gate_out = threading.Event(), threading.Event()
    slow = FakeNet()
    slow.hooks["reaction"] = lambda p: (gate_in.set(), gate_out.wait(10), slow.default("reaction", p))[2]

    def factory():
        return (slow if state["rev"] == "a" else net).provider(config_rev=state["rev"])
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": factory})
    c1, c2 = TestClient(app), TestClient(app)
    a = register(c1)
    pid = product(c1, a)
    out = {}
    t = threading.Thread(target=lambda: out.update(r=start(c1, a, pid)))
    t.start()
    assert gate_in.wait(10)  # run A is inside the model call
    state["rev"] = "b"  # configuration changed: a different cache key, so a NEW run
    rb = done(c2, a, pid)
    assert rb["status"] == "selesai"
    gate_out.set()
    t.join(10)
    runa = out["r"].json()
    assert runa["run_id"] != rb["run_id"]
    assert c2.get(f"/businesses/{a['bid']}/analysis-runs/{runa['run_id']}", headers=a["h"]).json()["is_current"] is False
    rx = sql(db, "SELECT DISTINCT run_id FROM persona_reactions WHERE business_id=%s", a["bid"])
    assert [str(r[0]) for r in rx] == [rb["run_id"]]  # A's late answer was dropped
    assert c2.get(base(a, pid) + "/analysis-run", headers=a["h"]).json()["run_id"] == rb["run_id"]


# ---- persona stability across versions, isolation --------------------------------------------
def test_retest_keeps_persona_ids_across_versions_with_separate_conversations(live, net):
    a = register(live)
    pid = product(live, a)
    start(live, a, pid)
    v1 = reactions(live, a, pid)
    r = live.put(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"],
                 json={**COFFEE, "price": "55000", "base_version": 1})
    assert r.status_code == 200 and r.json()["latest_version"]["version_no"] == 2
    assert start(live, a, pid, n=2).status_code == 202
    v2 = reactions(live, a, pid, n=2)
    assert [p["persona_id"] for p in v1["personas"]] == [p["persona_id"] for p in v2["personas"]]
    assert net.calls["cohort"] == 1  # cohort reused, not re-created
    p0 = v1["personas"][0]["persona_id"]
    live.post(base(a, pid) + f"/personas/{p0}/interview/messages", json={"message": "tanya v1"}, headers=a["h"])
    assert live.get(base(a, pid, n=2) + f"/personas/{p0}/interview", headers=a["h"]).json()["messages"] == []
    assert live.get(base(a, pid) + "/analysis-run", headers=a["h"]).json()["is_current"]
    # v1 is analysed: immutable; v1 row cannot be edited, its content is still readable
    assert live.get(base(a, pid), headers=a["h"]).json()["analysed"] is True


def test_two_products_same_industry_stay_isolated(live, net, db):
    a = register(live)
    sql(db, "UPDATE entitlements SET product_limit=NULL WHERE business_id=%s", a["bid"])
    p1 = product(live, a)
    other = {**COFFEE, "name": "Teh melati botol", "description": "Teh melati", "price": "20000", "unit": "botol 500 ml"}
    p2 = product(live, a, other)
    start(live, a, p1)
    net.offers = [{**OFFERS[1], "name": "Teh X"}]
    start(live, a, p2)
    c1 = live.get(base(a, p1) + "/competitors", headers=a["h"]).json()
    c2 = live.get(base(a, p2) + "/competitors", headers=a["h"]).json()
    assert {o["name"] for o in c1["offers"]} == {"Kopi A", "Kopi B", "Kopi C"} and {o["name"] for o in c2["offers"]} == {"Teh X"}
    ev1 = {o["evidence_id"] for o in c1["offers"]}
    assert not ev1 & {o["evidence_id"] for o in c2["offers"]}
    r1, r2 = reactions(live, a, p1), reactions(live, a, p2)
    assert not {p["persona_id"] for p in r1["personas"]} & {p["persona_id"] for p in r2["personas"]}
    # a persona of product 1 is not addressable under product 2
    r = live.post(base(a, p2) + f"/personas/{r1['personas'][0]['persona_id']}/interview/messages", json={"message": "x"}, headers=a["h"])
    assert r.status_code == 404
    # reactions of p1 only cite p1's evidence
    for p in r1["personas"]:
        assert set(p["evidence_ids"]) <= ev1


# ---- other business: API and RLS alone -------------------------------------------------------
def test_other_business_cannot_read_runs_evidence_or_chats(live, net, db):
    a, b = register(live), register(live)
    pid = product(live, a)
    run = done(live, a, pid)
    rx = reactions(live, a, pid)
    p0 = rx["personas"][0]["persona_id"]
    live.post(base(a, pid) + f"/personas/{p0}/interview/messages", json={"message": "halo"}, headers=a["h"])
    ev = rx["personas"][0]["evidence_ids"][0]
    A = a["bid"]
    # API: business b against a's ids
    for path in (f"/businesses/{A}/analysis-runs/{run['run_id']}", f"/businesses/{A}/evidence/{ev}",
                 base(a, pid) + "/competitors", base(a, pid) + "/reactions", base(a, pid) + f"/personas/{p0}/interview",
                 base(a, pid) + "/analysis-run", f"/businesses/{A}/chat-quota"):
        assert live.get(path, headers=b["h"]).status_code == 403, path
    # b's own business with a's evidence/run id: not found
    assert live.get(f"/businesses/{b['bid']}/evidence/{ev}", headers=b["h"]).status_code == 404
    assert live.get(f"/businesses/{b['bid']}/analysis-runs/{run['run_id']}", headers=b["h"]).status_code == 404
    assert live.post(f"/businesses/{b['bid']}/analysis-runs/{run['run_id']}/retry", json={}, headers=b["h"]).status_code == 404
    assert live.post(base(a, pid) + "/analysis-runs", json={}, headers=b["h"]).status_code == 403
    # RLS alone: user b's role sees nothing of a's rows, and cannot insert into a's business
    ub = b["json"]["user"]["user_id"]
    tables = ["evidence", "analysis_runs", "competitor_offers", "cohorts", "personas", "persona_reactions",
              "conversations", "messages", "hypotheses", "hypothesis_messages", "chat_usage"]
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (ub,))
        for t in tables:
            assert c.execute(f"SELECT count(*) FROM {t} WHERE business_id=%s", (A,)).fetchone()[0] == 0, t
        c.execute("SELECT set_config('app.user_id', '', true)")
        for t in tables:
            assert c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0, t
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (ub,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO chat_usage (business_id, usage_date, used) VALUES (%s, current_date, 0)", (A,))
    with psycopg.connect(db.app_url) as c:  # the owner sees their own rows through the same role
        c.execute("SELECT set_config('app.user_id', %s, true)", (a["json"]["user"]["user_id"],))
        assert c.execute("SELECT count(*) FROM evidence WHERE business_id=%s", (A,)).fetchone()[0] == 3


def test_every_new_tenant_table_has_rls_forced_and_api_role_is_least_privilege(db):
    rows = sql(db, "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                   "WHERE c.relname IN ('evidence','analysis_runs','competitor_offers','cohorts','personas',"
                   "'persona_reactions','conversations','messages','hypotheses','hypothesis_messages','chat_usage')")
    assert len(rows) == 11 and all(r[1] and r[2] for r in rows)
    with psycopg.connect(db.app_url) as c:
        for q in ("DELETE FROM evidence", "UPDATE evidence SET origin='Data Aktual'", "DELETE FROM messages",
                  "UPDATE messages SET content='x'", "DELETE FROM analysis_runs", "UPDATE businesses SET is_demo=true",
                  "UPDATE product_versions SET stage='Sudah dijual'", "UPDATE analysis_runs SET mode='fixture'",
                  "UPDATE persona_reactions SET origin='Data Demo'", "DELETE FROM personas"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(q)
            c.rollback()


def test_first_analysis_marks_version_analysed_and_edits_make_new_versions(live, net, db):
    a = register(live)
    pid = product(live, a)
    assert live.get(base(a, pid), headers=a["h"]).json()["analysed"] is False
    start(live, a, pid)
    assert live.get(base(a, pid), headers=a["h"]).json()["analysed"] is True
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (a["json"]["user"]["user_id"],))
        with pytest.raises(psycopg.errors.RaiseException, match="sudah dianalisis"):
            c.execute("UPDATE product_versions SET analysed_at=NULL WHERE product_id=%s", (pid,))


# ---- hypotheses ------------------------------------------------------------------------------
def test_save_hypothesis_from_selected_messages(live, net):
    a, b = register(live), register(live)
    pid = product(live, a)
    start(live, a, pid)
    ps = reactions(live, a, pid)["personas"]
    ids = []
    for p in ps[:2]:
        r = live.post(base(a, pid) + f"/personas/{p['persona_id']}/interview/messages", json={"message": "kenapa?"}, headers=a["h"]).json()
        ids.append(r["reply"]["message_id"])
    h = live.post(base(a, pid) + "/hypotheses", json={"statement": "Harga masih bisa diuji", "message_ids": ids}, headers=a["h"])
    assert h.status_code == 201 and h.json()["message_ids"] == ids
    lst = live.get(base(a, pid) + "/hypotheses", headers=a["h"]).json()["hypotheses"]
    assert len(lst) == 1 and len(lst[0]["supporting_messages"]) == 2 and lst[0]["supporting_messages"][0]["origin"] == "Simulasi AI"
    assert live.post(base(a, pid) + "/hypotheses", json={"statement": "x", "message_ids": [str(uuid.uuid4())]}, headers=a["h"]).status_code == 422
    assert live.post(base(a, pid) + "/hypotheses", json={"statement": "x", "message_ids": ids}, headers=b["h"]).status_code == 403


# ---- U12: chat quota -------------------------------------------------------------------------
def test_quota_10_then_11th_blocked_with_reset_before_any_model_call(live, net):
    a = register(live)
    pid = product(live, a)
    start(live, a, pid)
    p0 = reactions(live, a, pid)["personas"][0]["persona_id"]
    url = base(a, pid) + f"/personas/{p0}/interview/messages"
    for i in range(10):
        r = live.post(url, json={"message": f"pertanyaan {i}"}, headers=a["h"])
        assert r.status_code == 201, r.text
    assert r.json()["quota"]["used"] == 10 and r.json()["quota"]["remaining"] == 0
    calls = net.calls["interview"]
    r = live.post(url, json={"message": "ke-11"}, headers=a["h"])
    assert r.status_code == 429 and r.json()["code"] == "chat_quota"
    reset = datetime.fromisoformat(r.json()["reset_at"])
    assert reset.utcoffset().total_seconds() == 7 * 3600 and (reset.hour, reset.minute) == (0, 0)  # Asia/Jakarta midnight
    assert reset > datetime.now(timezone.utc)
    assert net.calls["interview"] == calls  # blocked BEFORE the model call
    assert len(live.get(base(a, pid) + f"/personas/{p0}/interview", headers=a["h"]).json()["messages"]) == 20
    q = live.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()
    assert q["used"] == 10 and q["limit"] == 10 and q["remaining"] == 0


def test_failed_provider_call_does_not_consume_quota(live, net):
    a = register(live)
    pid = product(live, a)
    start(live, a, pid)
    p0 = reactions(live, a, pid)["personas"][0]["persona_id"]
    url = base(a, pid) + f"/personas/{p0}/interview/messages"
    net.hooks["interview"] = lambda p: (_ for _ in ()).throw(httpx.ReadTimeout("slow"))
    for _ in range(12):  # many failures never exhaust the quota
        r = live.post(url, json={"message": "halo"}, headers=a["h"])
        assert r.status_code == 502 and "kuota tidak terpakai" in r.json()["message"]
    assert live.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()["used"] == 0
    net.hooks["interview"] = lambda p: "bukan json"
    assert live.post(url, json={"message": "halo"}, headers=a["h"]).status_code == 502
    net.hooks["interview"] = lambda p: json.dumps({"persona_id": p["persona"]["persona_id"], "reply": "x",
                                                   "evidence_ids": [str(uuid.uuid4())]})
    assert live.post(url, json={"message": "halo"}, headers=a["h"]).status_code == 502  # hallucinated evidence
    del net.hooks["interview"]
    assert live.post(url, json={"message": "halo"}, headers=a["h"]).status_code == 201
    assert live.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()["used"] == 1
    assert len(live.get(base(a, pid) + f"/personas/{p0}/interview", headers=a["h"]).json()["messages"]) == 2


def test_concurrent_sends_cannot_exceed_the_limit(live, net, db):
    a = register(live)
    pid = product(live, a)
    start(live, a, pid)
    p0 = reactions(live, a, pid)["personas"][0]["persona_id"]
    url = base(a, pid) + f"/personas/{p0}/interview/messages"
    codes = []
    clients = [TestClient(live.app_) for _ in range(14)]
    barrier = threading.Barrier(14)

    def go(c):
        barrier.wait()
        codes.append(c.post(url, json={"message": "serentak"}, headers=a["h"]).status_code)
    ts = [threading.Thread(target=go, args=(c,)) for c in clients]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert sorted(codes).count(201) == 10 and sorted(codes).count(429) == 4
    assert sql(db, "SELECT used FROM chat_usage WHERE business_id=%s", a["bid"])[0][0] == 10
    assert net.calls["interview"] == 10


def test_local_day_uses_business_timezone():
    # 17:30 UTC on 3 Dec is already 4 Dec 00:30 in Jakarta: the quota day and reset follow local time
    now = datetime(2026, 12, 3, 17, 30, tzinfo=timezone.utc)
    day, reset = local_day("Asia/Jakarta", now)
    assert str(day) == "2026-12-04" and reset.isoformat() == "2026-12-05T00:00:00+07:00"
    day, reset = local_day("America/New_York", now)
    assert str(day) == "2026-12-03" and reset.isoformat() == "2026-12-04T00:00:00-05:00"


def test_pro_unlimited_quota_is_not_counted(live, net, db):
    a = register(live)
    pid = product(live, a)
    start(live, a, pid)
    sql(db, "UPDATE entitlements SET chat_daily_limit=NULL WHERE business_id=%s", a["bid"])
    p0 = reactions(live, a, pid)["personas"][0]["persona_id"]
    assert live.post(base(a, pid) + f"/personas/{p0}/interview/messages", json={"message": "a"}, headers=a["h"]).status_code == 201
    assert live.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()["remaining"] is None


# ---- admin command is not reachable over HTTP ------------------------------------------------
def test_grant_command_sets_five_personas_and_is_not_an_http_route(live, db):
    a = register(live, plan="gratis")
    assert a["json"]["businesses"][0]["persona_limit"] == 3
    assert admin.grant(db.admin_url, a["email"], "penguji_hackathon") == 1
    b = live.get("/me", headers=a["h"]).json()["businesses"][0]
    assert b["plan"] == "gratis" and b["tester"] is True and b["persona_limit"] == 5 and b["product_count"] == 0
    with pytest.raises(SystemExit):
        admin.grant(db.admin_url, a["email"], "pro")
    paths = " ".join(r.path for r in live.app_.routes)
    assert "admin" not in paths and "grant" not in paths
    assert live.post("/admin/grant", json={"email": a["email"], "plan": "penguji_hackathon"}, headers=a["h"]).status_code == 404
    # a tenant cannot upgrade itself through the API role either
    with psycopg.connect(db.app_url) as c:
        c.execute("SELECT set_config('app.user_id', %s, true)", (a["json"]["user"]["user_id"],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE entitlements SET persona_limit=5")


# ---- F1: a run whose worker died is healed on READ ------------------------------------------------
def _fresh_run(live, db):
    a = register(live)
    pid = product(live, a)
    rid = start(live, a, pid).json()["run_id"]
    return a, pid, rid


def test_stale_running_analysis_is_healed_on_get(live, db):
    a, pid, rid = _fresh_run(live, db)
    sql(db, "UPDATE analysis_runs SET status='berjalan', steps='[]'::jsonb, updated_at=now() - interval '1 hour' WHERE id=%s", rid)
    r = live.get(base(a, pid) + "/analysis-run", headers=a["h"]).json()
    # stored steps were wiped above, so what is left is partial: never "selesai", never still running
    assert r["status"] in ("gagal", "sebagian") and r["can_retry"] and "berhenti" in r["failure_reason"]
    assert sql(db, "SELECT status FROM analysis_runs WHERE id=%s", rid)[0][0] == r["status"]   # persisted, not only shown
    assert live.get(f"/businesses/{a['bid']}/analysis-runs/{rid}", headers=a["h"]).json()["status"] == r["status"]
    again = live.post(f"/businesses/{a['bid']}/analysis-runs/{rid}/retry", json={}, headers=a["h"])
    assert again.status_code == 202 and again.json()["status"] == "berjalan"


def test_fresh_running_analysis_is_not_healed(live, db):
    a, pid, rid = _fresh_run(live, db)
    sql(db, "UPDATE analysis_runs SET status='berjalan', updated_at=now() WHERE id=%s", rid)
    assert live.get(base(a, pid) + "/analysis-run", headers=a["h"]).json()["status"] == "berjalan"


def test_stale_personal_run_waiting_for_owner_is_not_healed(live, db):
    a, pid, rid = _fresh_run(live, db)
    sql(db, "UPDATE analysis_runs SET status='antre', mode='personal', updated_at=now() - interval '1 hour' WHERE id=%s", rid)
    assert live.get(base(a, pid) + "/analysis-run", headers=a["h"]).json()["status"] == "antre"
