"""Controlled Anthropic/Tavily transport for provider tests. No real network: httpx.MockTransport only."""
import json

import httpx2 as httpx  # the anthropic SDK requires httpx2 clients

from sidekick.config import Settings
from sidekick.providers import SYSTEM, LiveProvider

SETTINGS = Settings(live_flag=True, anthropic_key="test-key", tavily_key="test-key", model="test-model")
ROLE_OF = {v: k for k, v in SYSTEM.items()}

PAGES = [
    {"title": "Kopi A", "url": "https://toko-a.example.com/kopi-a", "content": "Kopi A 250 g Rp50.000"},
    {"title": "Kopi B", "url": "https://toko-b.example.com/kopi-b", "content": "Kopi B 500 g Rp90.000"},
    {"title": "Kopi C", "url": "https://toko-c.example.com/kopi-c", "content": "Kopi C Rp60.000"},
]
OFFERS = [
    {"name": "Kopi A", "url": PAGES[0]["url"], "price": "50000", "size": "250", "unit": "g", "benefit": "Arabika",
     "snippet": "Kopi A 250 g Rp50.000"},
    {"name": "Kopi B", "url": PAGES[1]["url"], "price": "90000", "size": "500", "unit": "g", "benefit": "Robusta",
     "snippet": "Kopi B 500 g Rp90.000"},
    {"name": "Kopi C", "url": PAGES[2]["url"], "price": "60000", "size": None, "unit": None, "benefit": None,
     "snippet": "Kopi C Rp60.000"},
]


class FakeNet:
    """Scriptable fake of both services. `hooks[role](payload)` may return text, an httpx.Response or raise."""

    def __init__(self):
        self.calls = {"tavily": 0, "research": 0, "cohort": 0, "reaction": 0, "interview": 0}
        self.hooks = {}
        self.pages = PAGES
        self.offers = OFFERS
        self.tavily_status = 200
        self.reaction_payloads = []
        self.seen = {}   # every payload an agent received, per role (R1: prove what each agent was really told)

    # defaults ------------------------------------------------------------------------------
    def default(self, role, p):
        if role == "research":
            return json.dumps({"offers": self.offers, "limitations": "Dua ukuran sepadan, satu tanpa ukuran."})
        if role == "cohort":
            n0 = len(p["existing_labels"])
            return json.dumps({"personas": [
                {"label": f"Persona {n0 + i}", "age": 25 + i, "occupation": "Pekerja", "budget": "Rp40.000",
                 "habits": "Belanja daring", "needs": "Praktis"} for i in range(p["count"])]})
        if role == "reaction":
            label = p["persona"]["profile"]["label"]
            k = int(label.split()[-1]) % 3
            ev = [p["competitors"][0]["evidence_id"]] if p["competitors"] else []
            return json.dumps({"persona_id": p["persona"]["persona_id"], "attitude": ["Tertarik", "Ragu", "Menolak"][k],
                               "reason": f"Alasan {label}", "evidence_ids": ev})
        return json.dumps({"persona_id": p["persona"]["persona_id"], "reply": f"Saya {p['persona']['profile']['label']}: "
                           f"{p['message']}", "evidence_ids": []})

    # transport -----------------------------------------------------------------------------
    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.tavily.com":
            self.calls["tavily"] += 1
            if "tavily" in self.hooks:
                out = self.hooks["tavily"](json.loads(request.content))
                if isinstance(out, httpx.Response):
                    return out
            return httpx.Response(self.tavily_status, json={"results": self.pages})
        assert request.url.host == "api.anthropic.com", request.url
        body = json.loads(request.content)
        role = ROLE_OF[body["system"]]
        payload = json.loads(body["messages"][0]["content"])
        self.calls[role] = self.calls.get(role, 0) + 1
        self.seen.setdefault(role, []).append(payload)
        if role == "reaction":
            self.reaction_payloads.append(payload)
        out = self.hooks[role](payload) if role in self.hooks else self.default(role, payload)
        if isinstance(out, httpx.Response):
            return out
        return httpx.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": "test-model",
            "content": [{"type": "text", "text": out}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 20}})

    def provider(self, **kw) -> LiveProvider:
        return LiveProvider(settings=SETTINGS, transport=httpx.MockTransport(self.handler), **kw)
