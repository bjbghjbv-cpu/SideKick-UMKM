"""T-DS: DeepSeek as the application provider. httpx.MockTransport only: no network, no key, no paid call."""
import json
import logging

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from conftest import PRODUCT, register
from helpers_ai import OFFERS, PAGES
from sidekick import admin
from sidekick.app import create_app
from sidekick.config import Settings
from sidekick.providers import DeepSeekProvider, ProviderError, SYSTEM, select_provider
from test_analysis import base, done, product, reactions, start

KEY = "sk-SECRET-deepseek-0123456789"
S = Settings(live_flag=True, deepseek_key=KEY)
ROLE_OF = {v: k for k, v in SYSTEM.items()}


class FakeDS:
    def __init__(self):
        self.calls, self.requests, self.search_status, self.model = [], [], 200, "deepseek-v4.1-flash-1017"
        self.hooks = {}
        self.results = [{"title": p["title"], "url": p["url"], "snippet": "petunjuk", "summary": "", "content": ""}
                        for p in PAGES]
        self.pages = {p["url"]: p["content"] for p in PAGES}  # what Fetch returns per URL
        self.offers = OFFERS

    def candidates(self):  # extraction from PAGE text: the quote is the offer's snippet (must be on the page)
        out = []
        for o in self.offers:
            q = o["snippet"]
            price = {"amount": o["price"], "currency": "IDR", "size": o["size"], "unit": o["unit"]} if o["unit"] else None
            out.append({"url": o["url"], "business_name": o["name"], "product_name": o["name"], "kind": "langsung",
                        "relevance_reason": "Kopi untuk pembeli yang sama", "claims": [
                            {"field": "identitas", "text": o["name"], "quote": q}, {"field": "produk", "text": o["name"], "quote": q},
                            {"field": "harga", "text": "harga", "quote": q}], "price": price})
        return out

    def handler(self, request):
        assert request.headers["authorization"] == f"Bearer {KEY}"
        self.requests.append(request)
        if request.url.path == "/v1/tools/search":
            self.calls.append("search")
            if self.search_status != 200:
                return httpx.Response(self.search_status, json={"error": {"message": f"bad {KEY}"}})
            return httpx.Response(200, json={"results": self.results})
        if request.url.path == "/v1/tools/fetch":
            self.calls.append("fetch")
            return httpx.Response(200, json={"title": "Halaman", "content": self.pages[json.loads(request.content)["url"]]})
        assert request.url.path == "/chat/completions"
        body = json.loads(request.content)
        assert body["response_format"] == {"type": "json_object"}
        role = ROLE_OF[body["messages"][0]["content"]]
        p = json.loads(body["messages"][1]["content"])
        self.calls.append(role)
        self.last_model_sent = body["model"]
        if role in self.hooks:
            out = self.hooks[role](p)
            if isinstance(out, httpx.Response):
                return out
        elif role == "competitors":
            out = json.dumps({"candidates": self.candidates()})
        elif role == "cohort":
            n0 = len(p["existing_labels"])
            out = json.dumps({"personas": [{"label": f"Persona {n0 + i}", "age": 25, "occupation": "Pekerja",
                                            "budget": "Rp40.000", "habits": "x", "needs": "y"} for i in range(p["count"])]})
        elif role == "reaction":
            out = json.dumps({"persona_id": p["persona"]["persona_id"], "attitude": "Ragu", "reason": "Mahal",
                              "evidence_ids": []})
        else:
            out = json.dumps({"persona_id": p["persona"]["persona_id"], "reply": "Saya ragu.", "evidence_ids": []})
        return httpx.Response(200, json={"model": self.model, "choices": [{"message": {"content": out}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}})

    def provider(self):
        return DeepSeekProvider(settings=S, transport=httpx.MockTransport(self.handler))


@pytest.fixture
def ds():
    return FakeDS()


@pytest.fixture
def app(db, tmp_path, ds):
    a = create_app(db.app_url, [], tmp_path / "o", settings=S, provider_overrides={"live": ds.provider})
    with TestClient(a) as c:
        yield c


# ---- configuration ---------------------------------------------------------------------------
def test_provider_and_model_come_from_deepseek_key_only():
    s = Settings(live_flag=True, deepseek_key="k")
    assert s.use_deepseek and s.model_name == "deepseek-flash" and s.live_enabled
    assert Settings(live_flag=True, deepseek_key="k", model="deepseek-v4-pro").model_name == "deepseek-v4-pro"
    p, _ = select_provider(s, is_demo=False, requested=None)
    assert isinstance(p, DeepSeekProvider) and p.provider == "deepseek" and p.model == "deepseek-flash"
    assert not Settings(live_flag=False, deepseek_key="k").live_enabled  # no deliberate switch, no call
    assert not Settings(live_flag=True).live_enabled
    anth = Settings(live_flag=True, anthropic_key="a", tavily_key="t", model="m")
    assert not anth.use_deepseek and anth.live_enabled and Settings(live_flag=True, anthropic_key="a",
                                                                     tavily_key="t").live_enabled is False
    assert not Settings(live_flag=True, deepseek_key="k", provider_pref="anthropic").use_deepseek


def test_from_env(monkeypatch):
    for k in ("SIDEKICK_LIVE", "SIDEKICK_MODEL", "SIDEKICK_PROVIDER", "ANTHROPIC_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    assert not Settings.from_env().live_enabled
    monkeypatch.setenv("SIDEKICK_LIVE", "1")
    assert Settings.from_env().live_enabled and Settings.from_env().model_name == "deepseek-flash"
    assert KEY not in repr(Settings.from_env())


def test_no_switch_no_call():
    p, why = select_provider(Settings(live_flag=False, deepseek_key=KEY), is_demo=False, requested=None)
    assert p is None and why


# ---- analysis --------------------------------------------------------------------------------
def test_analysis_records_actual_model_usage_and_provider(app, ds):
    u = register(app)
    pid = product(app, u)
    r = start(app, u, pid)
    assert r.status_code == 202
    run = app.get(f"/businesses/{u['bid']}/analysis-runs/{r.json()['run_id']}", headers=u["h"]).json()
    assert run["provider"] == "deepseek" and run["model"] == "deepseek-v4.1-flash-1017"
    assert run["usage"]["prompt_tokens"] >= 100 and run["usage"]["search_calls"] >= 1 and run["usage"]["fetch_calls"] == 3
    assert ds.last_model_sent == "deepseek-flash"
    j = app.get(base(u, pid) + "/competitors", headers=u["h"]).json()
    assert {o["name"] for o in j["offers"]} >= {"Kopi A", "Kopi B"} and all(o["origin"] == "Data Aktual" for o in j["offers"])
    rx = reactions(app, u, pid)
    assert rx["personas"] and all(p["origin"] == "Simulasi AI" for p in rx["personas"] if "origin" in p)


def test_search_failure_leaves_competitors_unavailable_but_personas_finish(app, ds):
    ds.search_status = 500
    u = register(app)
    pid = product(app, u)
    r = start(app, u, pid)
    run = app.get(f"/businesses/{u['bid']}/analysis-runs/{r.json()['run_id']}", headers=u["h"]).json()
    j = app.get(base(u, pid) + "/competitors", headers=u["h"]).json()
    assert j["offers"] == []
    step = next(s for s in run["steps"] if s["step"] == "riset")
    assert step["status"] == "gagal" and "Pencarian pesaing gagal" in step["detail"]
    assert j["research_status"] == "search_failed" and j["can_retry"] is True
    assert KEY not in json.dumps(run) and "competitors" not in ds.calls and "fetch" not in ds.calls
    assert reactions(app, u, pid)["personas"]


def test_candidate_whose_quote_is_not_on_the_fetched_page_is_rejected(app, ds):
    ds.offers = [*OFFERS[:2], {**OFFERS[2], "snippet": "Kopi C tersedia"}]  # the page says "Kopi C Rp60.000"
    u = register(app)
    pid = product(app, u)
    start(app, u, pid)
    j = app.get(base(u, pid) + "/competitors", headers=u["h"]).json()
    assert {o["name"] for o in j["offers"]} == {"Kopi A", "Kopi B"}


def test_interview_via_deepseek_with_quota_and_model(app, ds):
    u = register(app)
    pid = product(app, u)
    start(app, u, pid)
    p0 = reactions(app, u, pid)["personas"][0]["persona_id"]
    q0 = app.get(f"/businesses/{u['bid']}/chat-quota", headers=u["h"]).json()
    r = app.post(base(u, pid) + f"/personas/{p0}/interview/messages", json={"message": "Berapa budget?"}, headers=u["h"])
    assert r.status_code == 201, r.text
    rep = r.json()["reply"]
    assert rep["provider"] == "deepseek" and rep["model"] == "deepseek-v4.1-flash-1017" and rep["origin"] == "Simulasi AI"
    assert r.json()["quota"]["used"] == q0["used"] + 1
    # failure: quota returned, nothing leaks
    ds.hooks["interview"] = lambda p: httpx.Response(429, json={"error": KEY})
    r = app.post(base(u, pid) + f"/personas/{p0}/interview/messages", json={"message": "lagi"}, headers=u["h"])
    assert r.status_code == 502 and KEY not in r.text
    assert app.get(f"/businesses/{u['bid']}/chat-quota", headers=u["h"]).json()["used"] == q0["used"] + 1


def test_demo_workspace_never_calls_deepseek(db, app, ds):
    u = register(app)
    bid = admin.create_demo(db.admin_url, u["email"])
    pid = product(app, u, PRODUCT, bid)
    run = done(app, u, pid, bid)
    assert run["mode"] == "fixture" and run["status"] == "selesai" and ds.calls == []


# ---- errors / secrets ------------------------------------------------------------------------
@pytest.mark.parametrize("status", [401, 402, 429, 500])
def test_http_errors_become_provider_error_without_key(ds, status, caplog):
    ds.hooks["cohort"] = lambda p: httpx.Response(status, json={"error": {"message": f"x {KEY}"}})
    from sidekick.roles import CohortInput  # noqa
    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderError) as e:
        ds.provider()._ask("cohort", {})
    assert KEY not in e.value.reason and KEY not in caplog.text


def test_timeout_and_connection_become_provider_error(ds):
    def boom(request):
        raise httpx.ReadTimeout("t", request=request)
    p = DeepSeekProvider(settings=S, transport=httpx.MockTransport(boom))
    with pytest.raises(ProviderError):
        p._ask("cohort", {})


def test_broken_json_is_recorded_then_rejected(ds):
    ds.hooks["cohort"] = lambda p: "bukan json"
    text, usage = ds.provider()._ask("cohort", {})
    assert text == "bukan json" and usage["total_tokens"] == 120 and usage["model"] == ds.model
