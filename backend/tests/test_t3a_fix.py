"""T3a-fix: one test per review finding (1-10). Real local Postgres; provider answers are controlled
(httpx.MockTransport), no network, no keys, no paid calls."""
import json
import re
import shutil
import threading
import uuid
import warnings
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import anthropic
import httpx2 as httpx
import pgserver
import psycopg
import pytest
from fastapi.testclient import TestClient

from conftest import PRODUCT, PW, register
from helpers_ai import OFFERS, PAGES, SETTINGS, FakeNet
from sidekick import db as sdb, pricing
from sidekick.app import create_app
from sidekick.config import Settings
from sidekick.db import make_pool
from sidekick.pipeline import Runner
from sidekick.providers import ProviderError
from sidekick.roles import ContractError, validate_research
from test_analysis import (COFFEE, base, demo_workspace, done, live, net, product, reactions, sql, start)  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


def switchable(db, tmp_path, net):
    """App whose provider config_rev can change between starts: a new cache key means a NEW run."""
    state = {"rev": "a", "boom": False}

    def factory():
        p = net.provider(config_rev=state["rev"])
        if state["boom"]:
            def explode(inp):
                raise RuntimeError("galat tak terduga")
            p.interview = explode
        return p
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": factory})
    return state, TestClient(app), app


def run_get(c, a, run_id):
    return c.get(f"/businesses/{a['bid']}/analysis-runs/{run_id}", headers=a["h"]).json()


# ---- 1. reactions are per run ----------------------------------------------------------------
def test_f1_reactions_per_run_old_run_stays_readable(db, tmp_path, net):
    state, c, _ = switchable(db, tmp_path, net)
    a = register(c)
    pid = product(c, a)
    ra = done(c, a, pid)
    state["rev"] = "b"
    rb = done(c, a, pid)
    assert ra["run_id"] != rb["run_id"] and rb["is_current"]
    vid = c.get(base(a, pid), headers=a["h"]).json()["version_id"]
    assert sql(db, "SELECT count(*) FROM persona_reactions WHERE version_id=%s", vid)[0][0] == 6
    cur = reactions(c, a, pid)
    assert cur["run_id"] == rb["run_id"] and cur["counts"]["total_persona"] == 3
    old = c.get(base(a, pid) + f"/reactions?run_id={ra['run_id']}", headers=a["h"]).json()
    assert old["run_id"] == ra["run_id"] and old["counts"]["Tertarik"] + old["counts"]["Ragu"] + old["counts"]["Menolak"] == 3
    assert {p["state"] for p in old["personas"]} == {"selesai"}
    # reactions of A were never touched by B
    assert {str(r[0]) for r in sql(db, "SELECT run_id FROM persona_reactions WHERE version_id=%s", vid)} == \
        {ra["run_id"], rb["run_id"]}
    # DB: a reaction can never be moved to another run
    with psycopg.connect(db.app_url) as conn:
        conn.execute("SELECT set_config('app.user_id', %s, true)", (a["json"]["user"]["user_id"],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE persona_reactions SET run_id=%s WHERE run_id=%s", (rb["run_id"], ra["run_id"]))


def test_f1_new_queued_run_does_not_show_old_reactions_and_interview_needs_its_own(db, tmp_path, net):
    state, c, _ = switchable(db, tmp_path, net)
    a = register(c)
    pid = product(c, a)
    ra = done(c, a, pid)
    p0 = reactions(c, a, pid)["personas"][0]["persona_id"]
    vid = c.get(base(a, pid), headers=a["h"]).json()["version_id"]
    sql(db, "UPDATE analysis_runs SET is_current=false WHERE id=%s", ra["run_id"])
    new = sql(db, "INSERT INTO analysis_runs (business_id, product_id, version_id, phase, cache_key, status, mode, "
                  "total_steps) VALUES (%s,%s,%s,'riset_simulasi','k2','antre','live',5) RETURNING id",
              a["bid"], pid, vid)[0][0]
    rx = reactions(c, a, pid)
    assert rx["run_id"] == str(new) and rx["counts"]["menunggu"] == 3 and rx["origins"] == []
    assert all(p["attitude"] is None and p["origin"] is None for p in rx["personas"])
    r = c.post(base(a, pid) + f"/personas/{p0}/interview/messages", json={"message": "halo"}, headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] == "reaction_required"
    # competitors of the new run are empty, old evidence is not shown as its own
    assert c.get(base(a, pid) + "/competitors", headers=a["h"]).json()["offers"] == []


def test_f1_hypothesis_records_the_current_run(db, tmp_path, net):
    state, c, _ = switchable(db, tmp_path, net)
    a = register(c)
    pid = product(c, a)
    ra = done(c, a, pid)
    p0 = reactions(c, a, pid)["personas"][0]["persona_id"]
    m = c.post(base(a, pid) + f"/personas/{p0}/interview/messages", json={"message": "x"}, headers=a["h"]).json()
    h = c.post(base(a, pid) + "/hypotheses", json={"statement": "uji", "message_ids": [m["reply"]["message_id"]]},
               headers=a["h"])
    assert h.status_code == 201 and h.json()["run_id"] == ra["run_id"]
    assert c.get(base(a, pid) + "/hypotheses", headers=a["h"]).json()["hypotheses"][0]["run_id"] == ra["run_id"]


def test_f1_migration_0007_keeps_existing_rows(tmp_path, monkeypatch):
    old = tmp_path / "mig_old"
    old.mkdir()
    for f in sorted((ROOT / "migrations").glob("[0-9]*.sql")):
        if f.name < "0007":
            shutil.copy(f, old / f.name)
    server = pgserver.get_server(tmp_path / "pg", cleanup_mode="stop")
    admin = server.get_uri()
    try:
        monkeypatch.setattr(sdb, "MIGRATIONS", old)
        sdb.migrate(admin, PW)
        with psycopg.connect(admin, autocommit=True) as c:
            q = lambda s, *a: c.execute(s, a).fetchone()[0]  # noqa: E731
            u = q("INSERT INTO users (email, owner_name, password_hash, consented_at) VALUES ('m@x.id','m','h',now()) RETURNING id")
            b = q("INSERT INTO businesses (name, created_by) VALUES ('B',%s) RETURNING id", u)
            p = q("INSERT INTO products (business_id, created_by) VALUES (%s,%s) RETURNING id", b, u)
            v = q("INSERT INTO product_versions (business_id, product_id, version_no, stage, industry, name, description, "
                  "price, unit, target, created_by) VALUES (%s,%s,1,'Prarilis','F&B','n','d',1000,'g','t',%s) RETURNING id", b, p, u)
            r = q("INSERT INTO analysis_runs (business_id, product_id, version_id, phase, cache_key, mode, total_steps) "
                  "VALUES (%s,%s,%s,'riset_simulasi','k','live',5) RETURNING id", b, p, v)
            e = q("INSERT INTO evidence (business_id, product_id, version_id, origin, kind, source_ref, observed_at) "
                  "VALUES (%s,%s,%s,'Data Aktual','pesaing','https://x.example',now()) RETURNING id", b, p, v)
            c.execute("INSERT INTO competitor_offers (business_id, product_id, version_id, run_id, evidence_id, name, url, "
                      "accessed_at, price, position) VALUES (%s,%s,%s,%s,%s,'n','https://x.example',now(),1,0)", (b, p, v, r, e))
            co = q("INSERT INTO cohorts (business_id, product_id) VALUES (%s,%s) RETURNING id", b, p)
            pe = q("INSERT INTO personas (business_id, product_id, cohort_id, position, origin, profile) "
                   "VALUES (%s,%s,%s,0,'Simulasi AI','{}') RETURNING id", b, p, co)
            c.execute("INSERT INTO persona_reactions (business_id, product_id, version_id, persona_id, run_id, origin, "
                      "status, attitude, reason) VALUES (%s,%s,%s,%s,%s,'Simulasi AI','ok','Ragu','mahal')", (b, p, v, pe, r))
            c.execute("INSERT INTO hypotheses (business_id, product_id, version_id, statement, created_by) "
                      "VALUES (%s,%s,%s,'h',%s)", (b, p, v, u))
            cv = q("INSERT INTO conversations (business_id, product_id, version_id, mode, persona_id) "
                   "VALUES (%s,%s,%s,'persona',%s) RETURNING id", b, p, v, pe)
            c.execute("INSERT INTO messages (business_id, conversation_id, seq, role, content, origin) "
                      "VALUES (%s,%s,1,'persona','hai','Simulasi AI')", (b, cv))
        monkeypatch.undo()
        applied = sdb.migrate(admin, PW)  # later ones apply on top of existing rows too; a newer migration may be added
        assert applied[:4] == ["0007_runs_scope.sql", "0008_review.sql", "0009_review_fix.sql", "0010_postrelease.sql"]
        assert applied == sorted(f.name for f in (ROOT / "migrations").glob("[0-9]*.sql") if f.name >= "0007")
        with psycopg.connect(admin, autocommit=True) as c:
            assert c.execute("SELECT run_id FROM persona_reactions").fetchone()[0] == r
            assert c.execute("SELECT run_id FROM evidence").fetchone()[0] == r  # backfilled via its offer
            assert c.execute("SELECT run_id FROM hypotheses").fetchone()[0] == r
            assert c.execute("SELECT origin FROM persona_reactions").fetchone()[0] == "Simulasi AI"
            assert c.execute("SELECT run_id FROM messages").fetchone()[0] == r  # 0009 backfills the interview message's run
    finally:
        server.cleanup()


# ---- 2. evidence is scoped to the run and the mode -------------------------------------------
def test_f2_reaction_cannot_cite_evidence_of_another_run(db, tmp_path, net):
    state, c, _ = switchable(db, tmp_path, net)
    a = register(c)
    pid = product(c, a)
    ra = done(c, a, pid)
    vid = c.get(base(a, pid), headers=a["h"]).json()["version_id"]
    old_ev = str(sql(db, "SELECT evidence_id FROM competitor_offers WHERE run_id=%s LIMIT 1", ra["run_id"])[0][0])
    state["rev"] = "b"

    def react(p):
        d = json.loads(net.default("reaction", p))
        d["evidence_ids"] = [old_ev]
        return json.dumps(d)
    net.hooks["reaction"] = react
    rb = done(c, a, pid)
    assert rb["status"] == "sebagian"
    rx = reactions(c, a, pid)
    assert rx["counts"]["gagal"] == 3 and "tidak ada untuk" in rx["personas"][0]["failure_reason"]
    assert vid  # same version: only the run differs


def test_f2_demo_business_refuses_to_mix_modes_in_one_cohort(db, tmp_path, net):
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": net.provider})
    c = TestClient(app)
    a = register(c)
    bid = demo_workspace(db, c, a)
    pid = product(c, a, PRODUCT, bid)
    fx = done(c, a, pid, bid)
    assert fx["mode"] == "fixture" and fx["status"] == "selesai"
    before = reactions(c, a, pid, bid)
    r = start(c, a, pid, bid, mode="live")  # would mix Simulasi AI reactions into a Data Demo cohort
    assert r.status_code == 409 and r.json()["code"] == "cohort_origin_mismatch"
    cur = c.get(base(a, pid, bid) + "/analysis-run", headers=a["h"]).json()
    assert cur["run_id"] == fx["run_id"] and cur["is_current"]
    assert reactions(c, a, pid, bid) == before and before["origins"] == ["Data Demo"]
    # DB backstop: a reaction origin that differs from its persona is refused
    vid = c.get(base(a, pid, bid), headers=a["h"]).json()["version_id"]
    pe = sql(db, "SELECT id FROM personas WHERE product_id=%s LIMIT 1", pid)[0][0]
    with psycopg.connect(db.admin_url) as conn, pytest.raises(psycopg.errors.RaiseException):
        conn.execute("INSERT INTO persona_reactions (business_id, product_id, version_id, persona_id, run_id, origin, "
                     "status, attitude, reason) VALUES (%s,%s,%s,%s,%s,'Simulasi AI','ok','Ragu','x')",
                     (bid, pid, vid, pe, fx["run_id"]))


# ---- 3. no provider never supersedes good results --------------------------------------------
def test_f3_start_without_provider_keeps_the_usable_run_and_says_why(db, tmp_path, net):
    liveapp = create_app(db.app_url, [], tmp_path / "o1", settings=SETTINGS, provider_overrides={"live": net.provider})
    c = TestClient(liveapp)
    a = register(c)
    pid = product(c, a)
    ra = done(c, a, pid)
    assert ra["status"] == "selesai"
    bare = TestClient(create_app(db.app_url, [], tmp_path / "o2", settings=Settings()))
    for mode in (None, "live"):
        r = start(bare, a, pid, mode=mode)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["run_id"] == ra["run_id"] and j["status"] == "selesai" and j["is_current"]
        assert "belum dikonfigurasi" in j["notice"]
    assert reactions(bare, a, pid)["counts"]["total_persona"] == 3 and reactions(bare, a, pid)["run_id"] == ra["run_id"]
    assert sql(db, "SELECT count(*) FROM analysis_runs WHERE version_id=(SELECT id FROM product_versions WHERE product_id=%s)", pid)[0][0] == 1


# ---- 4. duplicate workers / concurrent versions ----------------------------------------------
def test_f4_two_workers_on_one_run_do_not_duplicate_offers(db, net, tmp_path):
    a_app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": net.provider})
    c = TestClient(a_app)
    a = register(c)
    pid = product(c, a)
    vid = c.get(base(a, pid), headers=a["h"]).json()["version_id"]
    rid = sql(db, "INSERT INTO analysis_runs (business_id, product_id, version_id, phase, cache_key, status, mode, "
                  "total_steps) VALUES (%s,%s,%s,'riset_simulasi','k','berjalan','live',5) RETURNING id",
              a["bid"], pid, vid)[0][0]
    bar = threading.Barrier(2)
    for role in ("research", "cohort"):
        net.hooks[role] = lambda p, role=role: (bar.wait(10), net.default(role, p))[1]
    pool = make_pool(db.app_url)
    try:
        ts = [threading.Thread(target=Runner(pool, a["json"]["user"]["user_id"], str(rid), net.provider()).execute)
              for _ in range(2)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        bar.reset()
        assert sql(db, "SELECT count(*) FROM competitor_offers WHERE run_id=%s", rid)[0][0] == 3
        assert sql(db, "SELECT count(*) FROM evidence WHERE run_id=%s", rid)[0][0] == 3
        assert sql(db, "SELECT count(*) FROM personas WHERE product_id=%s", pid)[0][0] == 3
        assert sql(db, "SELECT count(*) FROM persona_reactions WHERE run_id=%s", rid)[0][0] == 3
    finally:
        pool.close()


def test_f4_two_versions_analysed_at_once_make_one_cohort(db, tmp_path, net):
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": net.provider})
    c = TestClient(app)
    a = register(c)
    pid = product(c, a)
    r = c.put(f"/businesses/{a['bid']}/products/{pid}", headers=a["h"], json={**COFFEE, "price": "55000", "base_version": 1})
    assert r.status_code == 200 and r.json()["latest_version"]["version_no"] == 2
    bar = threading.Barrier(2)
    net.hooks["cohort"] = lambda p: (bar.wait(10), net.default("cohort", p))[1]
    codes = []

    def go(n):
        codes.append(start(TestClient(app), a, pid, n=n).status_code)
    ts = [threading.Thread(target=go, args=(n,)) for n in (1, 2)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert sorted(codes) == [202, 202]
    assert sql(db, "SELECT count(*) FROM personas WHERE product_id=%s", pid)[0][0] == 3  # persona limit, not 6
    assert sql(db, "SELECT count(*) FROM cohorts WHERE product_id=%s", pid)[0][0] == 1
    for n in (1, 2):
        assert len(reactions(c, a, pid, n=n)["personas"]) == 3
        assert reactions(c, a, pid, n=n)["counts"]["menunggu"] == 0


# ---- 5. interview quota ----------------------------------------------------------------------
def test_f5_unexpected_exception_releases_the_quota_and_blank_message_is_rejected_first(db, tmp_path, net):
    state, c, app = switchable(db, tmp_path, net)
    a = register(c)
    pid = product(c, a)
    done(c, a, pid)
    p0 = reactions(c, a, pid)["personas"][0]["persona_id"]
    url = base(a, pid) + f"/personas/{p0}/interview/messages"
    used = lambda: c.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()["used"]  # noqa: E731
    calls = net.calls["interview"]
    for blank in ("   ", "\n\t "):
        assert c.post(url, json={"message": blank}, headers=a["h"]).status_code == 422
    assert used() == 0 and net.calls["interview"] == calls
    state["boom"] = True
    r = TestClient(app, raise_server_exceptions=False).post(url, json={"message": "halo"}, headers=a["h"])
    assert r.status_code == 502 and "kuota tidak terpakai" in r.json()["message"]
    assert used() == 0
    state["boom"] = False
    assert c.post(url, json={"message": "  halo  "}, headers=a["h"]).status_code == 201
    assert used() == 1


# ---- 6. providers ----------------------------------------------------------------------------
def test_f6_any_anthropic_api_error_becomes_provider_error(net, monkeypatch):
    p = net.provider()

    def bad(**kw):
        raise anthropic.APIResponseValidationError(httpx.Response(200, request=httpx.Request("POST", "https://x")), None)
    monkeypatch.setattr(p._claude.messages, "create", bad)
    with pytest.raises(ProviderError):
        p._ask("reaction", {})


def test_f6_usage_is_recorded_when_research_json_is_malformed(live, net):
    a = register(live)
    pid = product(live, a)
    net.hooks["research"] = lambda p: "bukan json {"
    run = done(live, a, pid)
    # research (100 in) + cohort (100) + 3 reactions (300): the malformed research call was paid for too
    assert run["usage"]["input_tokens"] == 500 and run["usage"]["output_tokens"] == 100
    assert any(s["step"] == "riset" and s["status"] == "gagal" for s in run["steps"])


# ---- 7. citations ----------------------------------------------------------------------------
def test_f7_live_offer_needs_snippet_from_the_page_and_the_price_in_it(live, net):
    a = register(live)
    net.offers = [
        {**OFFERS[0], "snippet": "Kopi A 250 g Rp99.000"},      # snippet not on the page
        {**OFFERS[1], "price": "40000"},                          # price not in the snippet
        {**OFFERS[2], "snippet": None},                           # no snippet at all
        {**OFFERS[2], "name": "Kopi C ok"},                       # valid, kept
    ]
    pid = product(live, a)
    run = done(live, a, pid)
    comp = live.get(base(a, pid) + "/competitors", headers=a["h"]).json()
    assert [o["name"] for o in comp["offers"]] == ["Kopi C ok"] and run["status"] == "selesai"
    for why in ("Kopi A", "Kopi B", "Kopi C"):
        assert why in comp["limits"]
    assert comp["offers"][0]["verification"] == "diperiksa_sistem"


def test_f7_snippet_whitespace_is_normalized_and_price_matches_whole_numbers():
    page = {"https://a.example/x": "Kopi\n  A  250 g\tRp 150.000,00"}
    o = {"name": "A", "url": "https://a.example/x", "accessed_at": datetime.now(timezone.utc).isoformat(),
         "price": "150000", "snippet": "Kopi A 250 g Rp 150.000,00"}
    assert len(validate_research({"offers": [o]}, 8, set(page), sources=page).offers) == 1
    out = validate_research({"offers": [{**o, "price": "50000"}]}, 8, set(page), sources=page)  # 50000 is not 150000
    assert out.offers == [] and "harga" in out.rejected[0]


def test_f7_personal_import_requires_snippet_and_is_labelled_unchecked(db, tmp_path, monkeypatch):
    from psycopg.rows import dict_row
    from sidekick import personal
    app = create_app(db.app_url, [], tmp_path / "o", settings=Settings())
    c = TestClient(app)
    a = register(c)
    pid = product(c, a)
    vid = c.get(base(a, pid), headers=a["h"]).json()["version_id"]
    now = datetime.now(timezone.utc).isoformat()
    with psycopg.connect(db.admin_url, row_factory=dict_row) as conn:
        for sn in (None, "   "):
            with pytest.raises(ContractError, match="cuplikan"):
                personal.import_output(conn, vid, "research", {"offers": [{**OFFERS[0], "accessed_at": now, "snippet": sn}]})
            conn.rollback()
        personal.import_output(conn, vid, "research", {"offers": [{**OFFERS[0], "accessed_at": now}]})
        conn.commit()
    comp = c.get(base(a, pid) + "/competitors", headers=a["h"]).json()
    assert comp["offers"][0]["verification"] == "dicatat_pemilik"
    assert comp["offers"][0]["verification_label"] == "tautan dicatat pemilik, belum diperiksa sistem"
    ev = c.get(f"/businesses/{a['bid']}/evidence/{comp['offers'][0]['evidence_id']}", headers=a["h"]).json()
    assert ev["verification"] == "dicatat_pemilik" and ev["run_id"] == comp["run_id"]


# ---- 8. model must be configured -------------------------------------------------------------
def test_f8_no_builtin_model_and_live_needs_it(monkeypatch):
    assert Settings().model == ""
    assert not Settings(live_flag=True, anthropic_key="x", tavily_key="y").live_enabled
    assert Settings(live_flag=True, anthropic_key="x", tavily_key="y", model="m").live_enabled
    monkeypatch.delenv("SIDEKICK_MODEL", raising=False)
    assert Settings.from_env().model == ""
    assert re.search(r"^SIDEKICK_MODEL=$", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M)


# ---- 9. unit parsing -------------------------------------------------------------------------
@pytest.mark.parametrize("text,want", [
    ("12 x 500 ml", (Decimal(6000), "ml")), ("6x250 g", (Decimal(1500), "g")), ("2 pcs 250 g", None),
    ("500 gram", (Decimal(500), "g")), ("2 kilogram", (Decimal(2), "kg")), ("1,5 liter", (Decimal("1.5"), "l")),
    ("330 mililiter", (Decimal(330), "ml")), ("kemasan", None), ("kantong 250 g", (Decimal(250), "g")),
    ("pelanggan/bulan", (Decimal(1), "bulan")), ("karung", None),
])
def test_f9_parse_unit(text, want):
    assert pricing.parse_unit(text) == want


def test_f9_normalised_price_of_a_multipack_is_the_true_total():
    size, unit = pricing.parse_unit("12 x 500 ml")
    assert pricing.normalize(Decimal(60000), size, unit) == (Decimal(10), "ml")
    assert pricing._family("gram")[0] == "massa"  # competitors may say "gram" too


# ---- 10. no syntax warnings in our own modules -----------------------------------------------
def test_f10_own_modules_compile_without_warnings():
    for f in (ROOT / "sidekick").glob("*.py"):
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            compile(f.read_text(encoding="utf-8"), str(f), "exec")
