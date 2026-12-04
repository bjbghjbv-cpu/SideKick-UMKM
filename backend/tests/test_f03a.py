"""F03-a: pesaing nyata. Search -> Fetch -> ekstraksi model -> verifikasi Python -> dedupe -> Critic per klaim.
httpx.MockTransport only: no network, no key, no paid call. The test DB is the session pgserver of conftest."""
import json
import re
from decimal import Decimal

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from conftest import PRODUCT, register
from sidekick import admin, competitors
from sidekick.app import create_app
from sidekick.config import Settings
from sidekick.providers import DeepSeekProvider, SYSTEM
from sidekick.roles import VersionIn
from test_analysis import base, done, product, reactions, start

KEY = "sk-SECRET-f03a-0123456789"
S = Settings(live_flag=True, deepseek_key=KEY)
ROLE_OF = {v: k for k, v in SYSTEM.items()}

BREAD = {**PRODUCT, "name": "Roti sourdough", "description": "Roti sourdough artisan untuk sarapan",
         "industry": "F&B", "price": "45000", "unit": "loaf 500 g", "target": "Pekerja kantor", "region": "Bandung"}
VER = VersionIn(version_id="v1", name="Roti sourdough", description="Roti sourdough artisan untuk sarapan",
                industry="F&B", price="45000", currency="IDR", unit="loaf 500 g", target="Pekerja kantor",
                region="Bandung")
SAAS = VersionIn(version_id="v2", name="Kasir Warung", description="Pencatatan stok dan laporan penjualan harian",
                 industry="Software/SaaS", price="99000", currency="IDR", unit="per bulan",
                 target="Pemilik warung kelontong", region="Indonesia; UMKM warung")

U_A = "https://rotigunung.example.com/sourdough"
U_A2 = "https://www.rotigunung.example.com/produk/sourdough-original"
U_SBY = "https://rotigunung-sby.example.com/sourdough"
U_BANK = "https://bank.example.com/kur"
PAGE_A = ("# Roti Gunung Bandung\nToko roti sourdough artisan di Jl. Dago, Bandung.\n"
          "Sourdough Original 500 g Rp45.000\nBahan: tepung terigu dan ragi alami.\n")
PAGE_A2 = "Roti Gunung\nSourdough Original dipanggang setiap pagi di Bandung.\nSourdough Original 500 g Rp45.000\n"
PAGE_SBY = ("# Roti Gunung Surabaya\nToko roti sourdough artisan di Jl. Tunjungan, Surabaya.\n"
            "Sourdough Original 500 g Rp52.000\n")
PAGE_BANK = "Bank Contoh\nKredit usaha rakyat untuk UMKM, bunga rendah.\n"


def cand(url=U_A, **kw):
    c = {"url": url, "business_name": "Roti Gunung", "product_name": "Sourdough Original", "kind": "langsung",
         "relevance_reason": "Menjual roti sourdough artisan untuk sarapan di Bandung",
         "location": {"text": "Bandung", "quote": "Toko roti sourdough artisan di Jl. Dago, Bandung"},
         "claims": [
             {"field": "identitas", "text": "Toko roti Roti Gunung", "quote": "Roti Gunung Bandung"},
             {"field": "produk", "text": "Menjual sourdough", "quote": "Sourdough Original 500 g Rp45.000"},
             {"field": "harga", "text": "Rp45.000 per 500 g", "quote": "Sourdough Original 500 g Rp45.000"},
             {"field": "fitur", "text": "Ragi alami", "quote": "Bahan: tepung terigu dan ragi alami"}],
         "price": {"amount": "45000", "currency": "IDR", "size": "500", "unit": "g"}}
    c.update(kw)
    return c


def run(cands, pages=None, version=VER):
    pages = pages if pages is not None else {U_A: PAGE_A, U_A2: PAGE_A2, U_SBY: PAGE_SBY, U_BANK: PAGE_BANK}
    return competitors.verify({"candidates": cands}, pages, version)


# ---- pure verification -----------------------------------------------------------------------
def test_valid_source_passes_with_supported_claims_and_price():
    out = run([cand()])
    assert out.status == "found" and len(out.cards) == 1 and out.rejected == []
    c = out.cards[0]
    assert (c.business_name, c.product_name, c.kind, c.url) == ("Roti Gunung", "Sourdough Original", "langsung", U_A)
    assert [x["status"] for x in c.claims] == ["didukung"] * 4 and all(x["quote"] for x in c.claims)
    assert c.price and c.price["amount"] == Decimal("45000") and c.price["size"] == Decimal("500") and c.price["unit"] == "g"
    assert c.price_label is None and c.region_match is True


def test_similar_name_other_city_is_not_merged_and_not_direct():
    sby = cand(U_SBY, location={"text": "Surabaya", "quote": "Toko roti sourdough artisan di Jl. Tunjungan, Surabaya"},
               claims=[{"field": "identitas", "text": "x", "quote": "Roti Gunung Surabaya"},
                       {"field": "produk", "text": "x", "quote": "Sourdough Original 500 g Rp52.000"}], price=None)
    out = run([cand(), sby])
    assert len(out.cards) == 2
    bdg, sb = sorted(out.cards, key=lambda c: c.url != U_A)
    assert bdg.kind == "langsung" and bdg.region_match is True
    assert sb.kind == "pengganti" and sb.region_match is False and "wilayah" in sb.note.lower()


def test_same_business_two_urls_become_one_card_with_merged_evidence():
    second = cand(U_A2, location=None, claims=[{"field": "identitas", "text": "x", "quote": "Roti Gunung"},
                                                {"field": "produk", "text": "x", "quote": "Sourdough Original dipanggang setiap pagi di Bandung"},
                                                {"field": "harga", "text": "x", "quote": "Sourdough Original 500 g Rp45.000"}])
    out = run([cand(), second])
    assert len(out.cards) == 1
    c = out.cards[0]
    assert c.urls == [U_A, U_A2]
    assert {x["url"] for x in c.claims} == {U_A, U_A2}
    quotes = [(x["field"], x["quote"]) for x in c.claims if x["status"] == "didukung"]
    assert len(quotes) == len(set(quotes))  # identical quotes are not repeated


def test_irrelevant_page_and_missing_identity_are_rejected_with_reason():
    bank = cand(U_BANK, business_name="Bank Contoh", product_name="Kredit usaha", location=None, price=None,
                relevance_reason="Layanan UMKM",
                claims=[{"field": "identitas", "text": "x", "quote": "Bank Contoh"},
                        {"field": "produk", "text": "x", "quote": "Kredit usaha rakyat untuk UMKM"}])
    ghost = cand(business_name="Toko Hantu", claims=[{"field": "identitas", "text": "x", "quote": "Toko Hantu Nusantara"},
                                                     {"field": "produk", "text": "x", "quote": "Sourdough Original 500 g Rp45.000"}])
    out = run([bank, ghost])
    assert out.cards == [] and out.status == "none_verified"
    why = {r["business_name"]: r["reason"] for r in out.rejected}
    assert "tidak berkaitan" in why["Bank Contoh"] and "identitas" in why["Toko Hantu"]


def test_candidate_without_product_proof_is_rejected():
    c = cand(claims=[{"field": "identitas", "text": "x", "quote": "Roti Gunung Bandung"},
                     {"field": "produk", "text": "x", "quote": "teks yang tidak pernah ada di halaman"}])
    out = run([c])
    assert out.cards == [] and "produk" in out.rejected[0]["reason"]


def test_missing_price_gives_label_and_unit_mismatch_in_quote_gives_none():
    out = run([cand(price=None)])
    c = out.cards[0]
    assert c.price is None and c.price_label == "Harga belum tersedia"
    # price claimed per 'kg' but the quote only says 500 g: price is not used
    out = run([cand(price={"amount": "45000", "currency": "IDR", "size": "1", "unit": "kg"})])
    assert out.cards[0].price is None and out.cards[0].price_label == "Harga belum tersedia"
    # amount that the quote does not contain
    out = run([cand(price={"amount": "40000", "currency": "IDR", "size": "500", "unit": "g"})])
    assert out.cards[0].price is None


def test_quote_not_on_page_removes_the_claim_but_keeps_the_card():
    c = cand()
    c["claims"].append({"field": "fitur", "text": "Gratis ongkir", "quote": "Gratis ongkir se-Indonesia"})
    c["claims"].append({"field": "fitur", "text": "Tanpa kutipan", "quote": None})
    out = run([c])
    assert len(out.cards) == 1
    by = {x["text"]: x for x in out.cards[0].claims}
    assert by["Gratis ongkir"]["status"] == "dihapus" and "halaman" in by["Gratis ongkir"]["reason"]
    assert by["Tanpa kutipan"]["status"] == "dihapus" and "kutipan" in by["Tanpa kutipan"]["reason"]
    assert out.critic == {"diperiksa": 6, "didukung": 4, "dihapus": 2}


def test_url_outside_fetched_pages_is_rejected():
    out = run([cand("https://karangan.example.com/roti")])
    assert out.cards == [] and "bukan dari halaman" in out.rejected[0]["reason"]


def test_not_json_object_is_a_contract_error():
    from sidekick.roles import ContractError
    with pytest.raises(ContractError):
        competitors.verify("bukan json", {}, VER)
    with pytest.raises(ContractError):
        competitors.verify({"candidates": "x"}, {}, VER)


def test_saas_queries_carry_segment_and_core_features_and_stay_within_limits():
    qs = competitors.build_queries(SAAS)
    assert 1 <= len(qs) <= 3 and all(len(q) <= 128 for q in qs)
    assert any("warung kelontong" in q.lower() for q in qs) and any("stok" in q.lower() for q in qs)
    local = competitors.build_queries(VER)
    assert any("Bandung" in q for q in local) and 1 <= len(local) <= 4 and any("sourdough" in q.lower() for q in local)
    assert all(len(q) <= 128 for q in competitors.build_queries(VER.model_copy(update={"description": "x" * 400})))


def test_position_summary_claims_cheaper_only_for_comparable_units():
    cheap = run([cand()]).cards
    s = competitors.position_summary(Decimal("40000"), "loaf 500 g", "IDR", cheap)
    assert "lebih murah" in s["price"]
    s = competitors.position_summary(Decimal("40000"), "loaf 500 g", "IDR",
                                     run([cand(price={"amount": "45000", "currency": "IDR", "size": "500", "unit": "g"})]).cards)
    assert "lebih murah" in s["price"]
    # competitor priced per month: not comparable with grams -> no cheaper/dearer claim
    per_month = cand(claims=[{"field": "identitas", "text": "x", "quote": "Roti Gunung Bandung"},
                             {"field": "produk", "text": "x", "quote": "Sourdough Original 500 g Rp45.000"},
                             {"field": "harga", "text": "x", "quote": "Sourdough Original 500 g Rp45.000"}],
                     price={"amount": "45000", "currency": "IDR", "size": "1", "unit": "bulan"})
    out = run([per_month])
    assert out.cards[0].price is None  # 'bulan' is not in the quote
    s = competitors.position_summary(Decimal("40000"), "loaf 500 g", "IDR", out.cards)
    assert "lebih murah" not in s["price"] and "lebih mahal" not in s["price"]
    assert "belum" in s["price"].lower()


def _card(name, amount, size, unit):
    from types import SimpleNamespace
    return SimpleNamespace(business_name=name, kind="langsung",
                           price={"amount": Decimal(amount), "currency": "IDR", "size": Decimal(size), "unit": unit})


def test_position_summary_count_matches_the_range_sentence():
    """The count in 'lebih murah/mahal dari N' must equal the comparable offers the range note counts."""
    from sidekick import pricing
    g = lambda n, amt: _card(n, amt, "500", "g")  # noqa: E731
    month = _card("Aplikasi X", "45000", "1", "bulan")   # priced but not comparable with grams
    for cards, n in (([g("A", "50000")], 1), ([g("A", "50000"), g("B", "60000")], 2),
                     ([g("A", "50000"), g("B", "60000"), month], 2), ([g("A", "50000"), month, month], 1)):
        s = competitors.position_summary(Decimal("40000"), "loaf 500 g", "IDR", cards)["price"]
        offers = [competitors.to_offer(c.business_name, c.price["amount"], "IDR", c.price["size"], c.price["unit"]) for c in cards]
        note = pricing.compare(offers, "g", "IDR").note
        in_sentence = 1 if "satu pembanding" in s else int(re.search(r"dari (\d+) pembanding", s).group(1))
        in_range = 1 if note.startswith("Satu pembanding") else int(re.search(r"dari (\d+) pembanding", note).group(1))
        assert in_sentence == in_range == n, (s, note)
        if n == 1:
            assert "indikatif" in s and "rentang" in s   # one offer is a point, not a range


# ---- API flow: search -> fetch -> model -> store ---------------------------------------------
class Web:
    """Scriptable DeepSeek: search, fetch and chat completions."""

    def __init__(self):
        self.calls, self.requests = [], []
        self.pages = {U_A: PAGE_A, U_A2: PAGE_A2, U_SBY: PAGE_SBY, U_BANK: PAGE_BANK}
        self.hits = None          # urls the search returns (None = all pages)
        self.search_status = 200
        self.fetch_status = {}    # url -> status
        self.candidates = [cand()]
        self.hooks = {}

    def handler(self, request):
        assert request.headers["authorization"] == f"Bearer {KEY}"
        self.requests.append(request)
        path = request.url.path
        if path == "/v1/tools/search":
            body = json.loads(request.content)
            assert 1 <= len(body["query"]) <= 128
            self.calls.append("search")
            if self.search_status != 200:
                return httpx.Response(self.search_status, json={"error": {"message": f"bad {KEY}"}})
            urls = list(self.pages) if self.hits is None else self.hits
            return httpx.Response(200, json={"results": [{"title": "t", "url": u, "snippet": "petunjuk saja", "summary": "",
                                                          "content": ""} for u in urls]})
        if path == "/v1/tools/fetch":
            u = json.loads(request.content)["url"]
            self.calls.append("fetch")
            st = self.fetch_status.get(u, 200)
            if st != 200:
                return httpx.Response(st, json={"error": {"message": f"nope {KEY}"}})
            return httpx.Response(200, json={"title": "Halaman", "content": self.pages[u]})
        assert path == "/chat/completions"
        body = json.loads(request.content)
        role = ROLE_OF[body["messages"][0]["content"]]
        p = json.loads(body["messages"][1]["content"])
        self.calls.append(role)
        if role in self.hooks:
            out = self.hooks[role](p)
        elif role == "competitors":
            out = json.dumps({"candidates": self.candidates})
        elif role == "cohort":
            n0 = len(p["existing_labels"])
            out = json.dumps({"personas": [{"label": f"Persona {n0 + i}", "age": 25, "occupation": "Pekerja", "budget": "Rp40.000",
                                            "habits": "x", "needs": "y"} for i in range(p["count"])]})
        elif role == "reaction":
            out = json.dumps({"persona_id": p["persona"]["persona_id"], "attitude": "Ragu", "reason": "Mahal", "evidence_ids": []})
        else:
            out = json.dumps({"persona_id": p["persona"]["persona_id"], "reply": "Ya.", "evidence_ids": []})
        self.last = (role, p)
        return httpx.Response(200, json={"model": "deepseek-test", "choices": [{"message": {"content": out}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})

    def provider(self):
        return DeepSeekProvider(settings=S, transport=httpx.MockTransport(self.handler))


@pytest.fixture
def web():
    return Web()


@pytest.fixture
def app(db, tmp_path, web):
    a = create_app(db.app_url, [], tmp_path / "o", settings=S, provider_overrides={"live": web.provider})
    with TestClient(a) as c:
        yield c


def comp(app, u, pid, **kw):
    r = app.get(base(u, pid) + "/competitors", headers=u["h"], **kw)
    assert r.status_code == 200, r.text
    return r.json()


def setup(app, web):
    u = register(app)
    pid = product(app, u, BREAD)
    d = done(app, u, pid)
    return u, pid, d


def test_found_flow_returns_cards_with_evidence_and_region_reaches_the_model(app, web):
    u, pid, d = setup(app, web)
    assert d["status"] == "selesai"
    j = comp(app, u, pid)
    assert j["research_status"] == "found" and len(j["offers"]) == 1
    o = j["offers"][0]
    assert (o["business_name"], o["product_name"], o["kind"], o["url"]) == ("Roti Gunung", "Sourdough Original", "langsung", U_A)
    assert o["relevance_reason"] and o["accessed_at"] and o["checked_at"] == o["accessed_at"]
    assert o["origin"] == "Data Aktual" and o["price_label"] is None and o["origin_price"] == "45000.00"
    assert {c["status"] for c in o["claims"]} == {"didukung"} and o["claims"][1]["quote"]
    assert j["summary"]["text"] and "Roti Gunung" in j["summary"]["text"]
    assert j["offers"][0]["included"] is True and j["comparison"]["indicative"] is True
    # the page text itself (not the search snippet) is what the model received
    comp_req = [json.loads(json.loads(r.content)["messages"][1]["content"]) for r in web.requests
                if r.url.path == "/chat/completions" and "halaman" in json.loads(json.loads(r.content)["messages"][1]["content"])]
    assert comp_req and comp_req[0]["produk"]["region"] == "Bandung"  # the region reaches the extraction call
    assert "Toko roti sourdough artisan" in json.dumps(comp_req[0]["halaman"]) and "petunjuk saja" not in json.dumps(comp_req[0])
    pv = app.get(f"/businesses/{u['bid']}/products/{pid}", headers=u["h"]).json()
    assert pv["latest_version"]["region"] == "Bandung"


def test_no_search_results_is_none_verified_with_advice_and_personas_continue(app, web):
    web.hits = []
    u, pid, d = setup(app, web)
    j = comp(app, u, pid)
    assert j["research_status"] == "none_verified" and j["offers"] == []
    assert "Belum menemukan pesaing yang dapat diverifikasi" in j["research_message"]
    assert "Perluas area pencarian" in j["suggestion"] and "kategori" in j["suggestion"]
    assert "competitors" not in web.calls and "fetch" not in web.calls and d["status"] == "selesai"
    assert reactions(app, u, pid)["personas"]


def test_candidates_all_rejected_is_none_verified_listing_reasons(app, web):
    web.candidates = [cand(business_name="Toko Hantu", claims=[{"field": "identitas", "text": "x", "quote": "Toko Hantu"}])]
    u, pid, _ = setup(app, web)
    j = comp(app, u, pid)
    assert j["research_status"] == "none_verified" and j["offers"] == []
    assert j["rejected"] and "identitas" in j["rejected"][0]["reason"]


def test_fetch_failure_is_fetch_failed_then_retry_reruns_research_only(app, web):
    for u_ in web.pages:
        web.fetch_status[u_] = 504
    u, pid, d = setup(app, web)
    j = comp(app, u, pid)
    assert j["research_status"] == "fetch_failed" and j["offers"] == [] and j["can_retry"] is True
    assert "halaman" in j["research_message"].lower() and KEY not in json.dumps(j) and KEY not in json.dumps(d)
    assert d["status"] == "sebagian" and reactions(app, u, pid)["personas"]
    n_react = web.calls.count("reaction")
    n_cohort = web.calls.count("cohort")
    web.fetch_status.clear()
    r = app.post(f"/businesses/{u['bid']}/analysis-runs/{d['run_id']}/retry", json={}, headers=u["h"])
    assert r.status_code == 202, r.text
    j = comp(app, u, pid)
    assert j["research_status"] == "found" and len(j["offers"]) == 1
    assert web.calls.count("reaction") == n_react and web.calls.count("cohort") == n_cohort  # personas untouched
    assert app.get(f"/businesses/{u['bid']}/analysis-runs/{d['run_id']}", headers=u["h"]).json()["status"] == "selesai"


def test_search_failure_is_search_failed_and_retryable_without_key_leak(app, web):
    web.search_status = 500
    u, pid, d = setup(app, web)
    j = comp(app, u, pid)
    assert j["research_status"] == "search_failed" and j["can_retry"] is True and j["offers"] == []
    assert KEY not in json.dumps(j) and reactions(app, u, pid)["personas"]


def test_missing_price_card_is_excluded_from_the_range(app, web):
    other = cand(business_name="Roti Pagi", product_name="Sourdough Pagi",
                 url=U_A2, location=None,
                 claims=[{"field": "identitas", "text": "x", "quote": "Roti Pagi"}, {"field": "produk", "text": "x", "quote": "Sourdough Original dipanggang setiap pagi di Bandung"}],
                 price=None)
    web.pages[U_A2] = "Roti Pagi\nSourdough Original dipanggang setiap pagi di Bandung.\n"
    web.candidates = [cand(), other]
    u, pid, _ = setup(app, web)
    j = comp(app, u, pid)
    by = {o["business_name"]: o for o in j["offers"]}
    assert by["Roti Pagi"]["price_label"] == "Harga belum tersedia" and by["Roti Pagi"]["origin_price"] is None
    assert by["Roti Pagi"]["included"] is False and by["Roti Pagi"]["exclusion_reason"] == "Harga belum tersedia"
    assert j["comparison"]["indicative"] is True and j["comparison"]["low"] == j["comparison"]["high"] == "90.00"


def test_pesaing_ref_shows_supported_quotes_only(app, web):
    c = cand()
    c["claims"].append({"field": "fitur", "text": "Gratis ongkir", "quote": "Gratis ongkir se-Indonesia"})
    web.candidates = [c]
    u, pid, _ = setup(app, web)
    ev = comp(app, u, pid)["offers"][0]["evidence_id"]
    g = app.get(f"/businesses/{u['bid']}/refs/pesaing/{ev}", headers=u["h"]).json()
    assert "Ragi alami" in g["text"] or "ragi alami" in g["text"]
    assert "Sourdough Original 500 g Rp45.000" in g["text"] and "http" not in g["text"] and "Roti Gunung" in g["text"] and g["url"] == U_A
    assert "Gratis ongkir" not in g["text"]
    e = app.get(f"/businesses/{u['bid']}/evidence/{ev}", headers=u["h"]).json()
    assert e["source_ref"] == U_A and e["verification"] == "diperiksa_sistem"


def test_critic_input_for_retrieval_uses_supported_claims_only(app, web, db):
    import psycopg
    c = cand()
    c["claims"].append({"field": "fitur", "text": "Gratis ongkir", "quote": "Gratis ongkir se-Indonesia"})
    web.candidates = [c]
    u, pid, _ = setup(app, web)
    from sidekick import retrieval
    with psycopg.connect(db.admin_url, autocommit=True, row_factory=psycopg.rows.dict_row) as conn:
        v = conn.execute("SELECT * FROM product_versions WHERE product_id=%s", (pid,)).fetchone()
        txt = " ".join(x["content"] for x in retrieval.candidates(conn, v) if x["ref_type"] == "pesaing")
    assert "ragi alami" in txt and "Gratis ongkir" not in txt


def test_demo_workspace_stays_fixture_with_new_card_shape(db, app, web):
    u = register(app)
    bid = admin.create_demo(db.admin_url, u["email"])
    pid = product(app, u, PRODUCT, bid)
    d = done(app, u, pid, bid)
    assert d["mode"] == "fixture" and web.calls == []
    j = app.get(base(u, pid, bid) + "/competitors", headers=u["h"]).json()
    assert j["research_status"] == "found" and j["offers"]
    o = j["offers"][0]
    assert o["origin"] == "Data Demo" and o["verification"] == "data_demo" and o["business_name"] and o["claims"]
    assert all(c["status"] == "didukung" and c["quote"] for x in j["offers"] for c in x["claims"])


def test_ordinary_business_never_gets_the_fixture(app, web):
    u = register(app)
    pid = product(app, u, PRODUCT)
    r = start(app, u, pid, mode="fixture")
    assert r.status_code == 409


def test_secret_is_absent_from_every_response_and_log(app, web, caplog):
    web.fetch_status[U_A] = 401
    u, pid, d = setup(app, web)
    blob = json.dumps([comp(app, u, pid), d, reactions(app, u, pid)])
    assert KEY not in blob and KEY not in caplog.text


def test_legacy_competitor_rows_without_claims_still_read(db, app, web):
    import psycopg
    u, pid, d = setup(app, web)
    with psycopg.connect(db.admin_url, autocommit=True) as conn:  # an old row: only the T3a columns filled
        conn.execute("UPDATE competitor_offers SET business_name=NULL, product_name=NULL, kind=NULL, relevance_reason=NULL, "
                     "claims='[]'::jsonb, urls='[]'::jsonb WHERE version_id IN (SELECT id FROM product_versions WHERE product_id=%s)", (pid,))
    j = comp(app, u, pid)
    o = j["offers"][0]
    assert o["name"] == "Roti Gunung" and o["business_name"] == "Roti Gunung" and o["claims"] == [] and o["url"] == U_A


@pytest.mark.parametrize("price,unit,expect", [
    ("35000", "loaf 500 g", "Rp70 per g"), ("750", "loaf 500 g", "Rp1,5 per g"),
    ("40000", "pcs", "Rp40.000 per pcs"), ("1000", "loaf 3 g", "Rp333,33 per g")])
def test_position_summary_formats_unit_price_as_indonesian_rupiah(price, unit, expect):
    s = competitors.position_summary(Decimal(price), unit, "IDR", [_card("A", "50000", "500", "g")] if "g" in unit else [_card("A", "50000", "1", "pcs")])
    assert f"({expect})" in s["price"], s["price"]
