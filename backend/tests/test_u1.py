"""U1: market research must find competitors near the user's location (YoguCup, Alam Sutera).
Fake Search/Fetch/model from helpers_u1 (httpx.MockTransport): no network, no key."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import register
from helpers_u1 import (CANDS, KEY, S, U_BANK, U_BDG, U_GELATO, U_LIST, U_MENU, U_STAT, YOGU, Web)
from sidekick import competitors
from sidekick.app import create_app
from sidekick.roles import MarketResearchInput, VersionIn
from test_analysis import base, done, product, reactions

SAAS = VersionIn(version_id="v2", name="Kasir Warung", description="Pencatatan stok dan laporan penjualan harian",
                 industry="Software/SaaS", price="99000", currency="IDR", unit="per bulan",
                 target="Pemilik warung kelontong", region="Indonesia; UMKM warung")


def research(w, version=YOGU, scope="area"):
    res = w.provider().research(MarketResearchInput(version=version, scope=scope))
    return res, competitors.verify(res.data, res.sources, version, res.meta)


# ---- queries: category + buyer need + place, never the idea name -----------------------------
def test_queries_use_category_need_and_place_not_the_idea_name():
    qs = competitors.build_queries(YOGU)
    assert 3 <= len(qs) <= 4 and all(len(q) <= 128 for q in qs)
    assert not any("yogucup" in q.lower() for q in qs)
    assert all("Alam Sutera" in q for q in qs)
    assert any("frozen yogurt" in q.lower() for q in qs)            # spelling variant of the category
    assert any("binus" in q.lower() for q in qs)                    # buyer need near the landmark
    assert any(q.lower().startswith("gerai ") for q in qs)


def test_wide_queries_go_to_the_city_and_stay_within_three():
    qs = competitors.build_queries(YOGU, "wide")
    assert 1 <= len(qs) <= 3 and not any("yogucup" in q.lower() for q in qs)
    assert all("Tangerang Selatan" in q for q in qs)


def test_saas_queries_keep_segment_and_features():
    qs = competitors.build_queries(SAAS)
    assert any("warung kelontong" in q for q in qs) and any("stok" in q for q in qs) and len(qs) <= 3


# ---- the diagnosed cause: relevance must survive spelling and synonyms -----------------------
def test_yogurt_and_yoghurt_and_strawberry_are_the_same_category():
    owner = competitors.owner_terms(YOGU)
    assert competitors.relevant(["Frozen Yogurt Strawberry Cup"], owner)
    assert competitors.relevant(["yogurt beku dan dessert"], owner)
    assert not competitors.relevant(["Kredit usaha rakyat untuk UMKM"], owner)
    # the buyer's place is not the product: a quote that only names the area is not relevant
    assert not competitors.relevant(["Toko di Alam Sutera"], owner)


def test_model_equivalence_pair_is_accepted_only_when_both_sides_are_on_the_page():
    owner = competitors.owner_terms(YOGU)
    assert competitors.relevant(["Dessert beku rasa beri"], owner, competitors._Equiv(owner_term="yoghurt", page_term="dessert beku"))
    assert not competitors.relevant(["Dessert beku rasa beri"], owner, competitors._Equiv(owner_term="kopi", page_term="dessert beku"))
    assert not competitors.relevant(["Dessert beku rasa beri"], owner, competitors._Equiv(owner_term="yoghurt", page_term="bukan di kutipan"))


# ---- the reproduction: local shops, no price -> cards ----------------------------------------
def test_yogucup_finds_local_shop_without_price_merges_listing_and_menu():
    w = Web()
    del w.pages[U_GELATO]
    res, out = research(w)
    assert out.status == "found", (out.rejected, w.trace)
    assert len(out.cards) == 1                                       # menu page + directory listing = one gerai
    c = out.cards[0]
    assert c.business_name == "Yoghurt Corner Alam Sutera" and set(c.urls) == {U_MENU, U_LIST}
    assert c.price is None and c.price_label == "Harga belum tersedia"
    assert c.kind == "langsung" and c.region_match is True
    assert competitors.scope_of(c.kind, c.region_match, True) == "langsung"
    assert res.meta["results"] >= 2 and res.meta["pages_read"] >= 2   # recorded for the owner


def test_same_area_alternative_is_labelled_alternatif():
    res, out = research(Web())
    by = {c.business_name: c for c in out.cards}
    assert competitors.scope_of(by["Gelato Kita"].kind, by["Gelato Kita"].region_match, True) == "alternatif"
    assert by["Gelato Kita"].price and by["Gelato Kita"].price["amount"] == 18000


def test_branch_in_the_wrong_city_is_not_a_direct_competitor():
    w = Web()
    res = w.provider().research(MarketResearchInput(version=YOGU))
    out = competitors.verify({"candidates": [CANDS[U_BDG]]}, {U_BDG: w.pages[U_BDG]}, YOGU, res.meta)
    c = out.cards[0]
    assert c.region_match is False and c.kind == "pengganti"
    assert competitors.scope_of(c.kind, c.region_match, True) == "luas"
    assert "Bandung" in c.note or "wilayah" in c.note.lower()


def test_unproven_location_is_wide_not_direct():
    w = Web()
    cand = {**CANDS[U_MENU], "location": None}
    out = competitors.verify({"candidates": [cand]}, {U_MENU: w.pages[U_MENU]}, YOGU, {})
    assert competitors.scope_of(out.cards[0].kind, out.cards[0].region_match, True) == "luas"


def test_saas_is_never_labelled_by_physical_distance():
    assert competitors.scope_of("langsung", None, False) == "langsung"
    assert competitors.scope_of("pengganti", None, False) == "alternatif"


def test_card_never_has_a_distance_or_invented_fields():
    w = Web()
    res, out = research(w)
    assert not any(hasattr(c, "distance_km") for c in out.cards)


def test_non_matching_idea_name_page_does_not_become_a_card():
    w = Web()
    res, out = research(w)
    assert U_STAT not in w.fetched                                    # queries no longer chase the idea name
    assert all("Alat Kantor" not in c.business_name for c in out.cards)


# ---- call budget -----------------------------------------------------------------------------
def test_search_and_fetch_calls_are_capped():
    w = Web()
    w.hit = lambda q: [f"https://z{i}.example.id/p" for i in range(10)]
    for i in range(10):
        w.pages[f"https://z{i}.example.id/p"] = "Halaman"
    w.provider().research(MarketResearchInput(version=YOGU))
    assert w.calls.count("search") <= 4 and w.calls.count("fetch") <= 8
    w2 = Web()
    w2.provider().research(MarketResearchInput(version=YOGU, scope="wide"))
    assert w2.calls.count("search") <= 3


# ---- empty and failed ------------------------------------------------------------------------
def test_empty_result_names_area_and_category_and_offers_wider_search():
    w = Web()
    w.pages = {U_BANK: w.pages[U_BANK]}
    res, out = research(w)
    assert out.status == "none_verified" and out.cards == []
    assert "Alam Sutera" in out.message and "es krim yoghurt" in out.message
    assert "Perluas area pencarian" in out.suggestion


def test_wide_empty_result_does_not_offer_to_widen_again():
    w = Web()
    w.pages = {U_BANK: w.pages[U_BANK]}
    res, out = research(w, scope="wide")
    assert out.status == "none_verified" and "Perluas" not in (out.suggestion or "")
    assert res.meta["scope"] == "wide"


def test_search_failure_is_search_failed():
    w = Web()
    w.search_status = 500
    res, out = research(w)
    assert out.status == "search_failed" and KEY not in json.dumps([out.message, out.suggestion])


# ---- API: the same journey from the HTTP entry point -----------------------------------------
@pytest.fixture
def web():
    return Web()


@pytest.fixture
def app(db, tmp_path, web):
    a = create_app(db.app_url, [], tmp_path / "o", settings=S, provider_overrides={"live": web.provider})
    with TestClient(a) as c:
        yield c


YOGU_BODY = {"stage": "Prarilis", "name": "YoguCup", "description": "es krim yoghurt stroberi cup 100 ml",
             "industry": "F&B", "price": "12000", "unit": "cup 100 ml", "target": "mahasiswa sekitar BINUS Alam Sutera",
             "region": "Alam Sutera, Tangerang Selatan"}


def comp(app, u, pid):
    r = app.get(base(u, pid) + "/competitors", headers=u["h"])
    assert r.status_code == 200, r.text
    return r.json()


def test_api_yogucup_cards_have_scope_labels_and_no_price_label(app, web):
    u = register(app)
    pid = product(app, u, YOGU_BODY)
    d = done(app, u, pid)
    j = comp(app, u, pid)
    assert j["research_status"] == "found" and d["status"] == "selesai"
    by = {o["business_name"]: o for o in j["offers"]}
    yc, gk = by["Yoghurt Corner Alam Sutera"], by["Gelato Kita"]
    assert (yc["scope"], yc["scope_label"]) == ("langsung", "Pesaing langsung")
    assert yc["price_label"] == "Harga belum tersedia" and yc["origin_price"] is None and len(yc["urls"]) == 2
    assert (gk["scope"], gk["scope_label"]) == ("alternatif", "Alternatif di area yang sama")
    assert j["search"]["area"] == "Alam Sutera, Tangerang Selatan" and j["search"]["scope"] == "area"
    assert not any("yogucup" in q.lower() for q in j["queries"])
    assert j["can_expand"] is False                                   # results exist: nothing to widen


def test_api_empty_then_expand_reruns_research_only_with_wide_label(app, web):
    web.pages = {U_BANK: web.pages[U_BANK], U_BDG: web.pages[U_BDG]}
    u = register(app)
    pid = product(app, u, YOGU_BODY)
    d = done(app, u, pid)
    j = comp(app, u, pid)
    assert j["research_status"] == "none_verified" and j["offers"] == [] and j["can_expand"] is True
    assert "Alam Sutera" in j["research_message"] and "es krim yoghurt" in j["research_message"]
    n_cohort, n_react = web.calls.count("cohort"), web.calls.count("reaction")
    web.pages[U_BDG] = web.pages[U_BDG]
    web.wide_hits = [U_BDG]
    r = app.post(f"/businesses/{u['bid']}/analysis-runs/{d['run_id']}/expand-research", headers=u["h"])
    assert r.status_code == 202, r.text
    j = comp(app, u, pid)
    assert j["search"]["scope"] == "wide" and j["can_expand"] is False
    assert [(o["business_name"], o["scope"], o["scope_label"]) for o in j["offers"]] == [
        ("Yoghurt Corner Bandung", "luas", "Pembanding dari area lebih luas")]
    assert any("Tangerang Selatan" in q and "Alam Sutera" not in q for q in j["queries"])
    assert web.calls.count("cohort") == n_cohort and web.calls.count("reaction") == n_react   # personas untouched
    assert reactions(app, u, pid)["personas"]


def test_api_expand_refused_when_cards_exist_or_twice(app, web):
    u = register(app)
    pid = product(app, u, YOGU_BODY)
    d = done(app, u, pid)
    r = app.post(f"/businesses/{u['bid']}/analysis-runs/{d['run_id']}/expand-research", headers=u["h"])
    assert r.status_code == 409 and r.json()["code"] == "nothing_to_expand"


def test_api_search_failure_is_retryable_with_same_endpoint(app, web):
    web.search_status = 500
    u = register(app)
    pid = product(app, u, YOGU_BODY)
    d = done(app, u, pid)
    j = comp(app, u, pid)
    assert j["research_status"] == "search_failed" and j["can_retry"] is True and j["can_expand"] is False
    web.search_status = 200
    r = app.post(f"/businesses/{u['bid']}/analysis-runs/{d['run_id']}/retry", json={}, headers=u["h"])
    assert r.status_code == 202
    assert comp(app, u, pid)["research_status"] == "found"
