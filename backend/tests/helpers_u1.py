"""U1: a fake DeepSeek (Search + Fetch + chat) that behaves like a real search engine for YoguCup:
it does not know the idea name, it answers by category words and place. Pages are realistic local-shop pages.
No network, no key."""
import json

import httpx2 as httpx

from sidekick.config import Settings
from sidekick.providers import DeepSeekProvider, SYSTEM
from sidekick.roles import VersionIn

KEY = "sk-SECRET-u1-0123456789"
S = Settings(live_flag=True, deepseek_key=KEY)
ROLE_OF = {v: k for k, v in SYSTEM.items()}

YOGU = VersionIn(version_id="v1", name="YoguCup", description="es krim yoghurt stroberi cup 100 ml", industry="F&B",
                 price="12000", currency="IDR", unit="cup 100 ml", target="mahasiswa sekitar BINUS Alam Sutera",
                 region="Alam Sutera, Tangerang Selatan")

U_MENU = "https://yoghurtcorner.example.id/menu"
U_LIST = "https://direktori.example.id/tangsel/yoghurt-corner-alam-sutera"
U_GELATO = "https://gelatokita.example.id/alam-sutera"
U_BDG = "https://yoghurtcorner.example.id/bandung"
U_BANK = "https://bank.example.id/kur"
U_STAT = "https://alatkantor.example.id/yogu-cup"

PAGES = {
    U_MENU: ("# Yoghurt Corner Alam Sutera\nGerai frozen yogurt di Ruko Golden Road, Alam Sutera, Tangerang Selatan.\n"
             "Menu: Frozen Yogurt Strawberry Cup, Frozen Yogurt Original Cup, topping granola.\n"),
    U_LIST: ("Direktori Usaha Tangsel\nYoghurt Corner Alam Sutera - Alam Sutera, Tangerang Selatan.\n"
             "Kategori: yogurt beku dan dessert. Buka 10.00-21.00.\n"),
    U_GELATO: ("Gelato Kita\nGerai es krim gelato di Alam Sutera, Tangerang Selatan, dekat kampus.\n"
               "Gelato cup stroberi Rp18.000 per cup 100 ml.\n"),
    U_BDG: ("# Yoghurt Corner Bandung\nGerai frozen yogurt di Jl. Dago, Bandung.\n"
            "Menu: Frozen Yogurt Strawberry Cup.\n"),
    U_BANK: "Bank Contoh\nKredit usaha rakyat untuk UMKM, bunga rendah.\n",
    U_STAT: "Alat Kantor Yogu Cup\nYogu Cup: gelas plastik bening untuk kantor, 100 ml.\n",
}
# the engine: page -> words that make it a hit, and the place words it needs in the query
TAGS = {U_MENU: ("frozen yogurt", "yoghurt", "yogurt"), U_LIST: ("yoghurt", "yogurt", "frozen yogurt"),
        U_GELATO: ("es krim", "gelato", "dessert"), U_BDG: ("frozen yogurt", "yoghurt", "yogurt"), U_BANK: ("kredit",),
        U_STAT: ("yogucup", "yogu cup")}
PLACES = {U_MENU: "alam sutera", U_LIST: "alam sutera", U_GELATO: "alam sutera", U_BDG: "bandung", U_BANK: "", U_STAT: ""}

CANDS = {
    U_MENU: {"url": U_MENU, "business_name": "Yoghurt Corner Alam Sutera", "product_name": "Frozen Yogurt Strawberry Cup",
             "kind": "langsung", "relevance_reason": "Menjual frozen yogurt stroberi cup untuk mahasiswa di Alam Sutera",
             "location": {"text": "Alam Sutera, Tangerang Selatan",
                          "quote": "Gerai frozen yogurt di Ruko Golden Road, Alam Sutera, Tangerang Selatan"},
             "claims": [{"field": "identitas", "text": "gerai", "quote": "Yoghurt Corner Alam Sutera"},
                        {"field": "produk", "text": "menu", "quote": "Frozen Yogurt Strawberry Cup"}], "price": None},
    U_LIST: {"url": U_LIST, "business_name": "Yoghurt Corner Alam Sutera", "product_name": "Yogurt beku",
             "kind": "langsung", "relevance_reason": "Terdaftar sebagai gerai yogurt beku di Alam Sutera",
             "location": {"text": "Alam Sutera, Tangerang Selatan", "quote": "Alam Sutera, Tangerang Selatan"},
             "claims": [{"field": "identitas", "text": "listing", "quote": "Yoghurt Corner Alam Sutera"},
                        {"field": "produk", "text": "kategori", "quote": "yogurt beku dan dessert"}], "price": None},
    U_GELATO: {"url": U_GELATO, "business_name": "Gelato Kita", "product_name": "Gelato cup stroberi",
               "kind": "pengganti", "relevance_reason": "Es krim cup stroberi, alternatif bagi mahasiswa",
               "location": {"text": "Alam Sutera, Tangerang Selatan",
                            "quote": "Gerai es krim gelato di Alam Sutera, Tangerang Selatan"},
               "claims": [{"field": "identitas", "text": "gerai", "quote": "Gelato Kita"},
                          {"field": "produk", "text": "menu", "quote": "Gelato cup stroberi Rp18.000 per cup 100 ml"},
                          {"field": "harga", "text": "harga", "quote": "Gelato cup stroberi Rp18.000 per cup 100 ml"}],
               "price": {"amount": "18000", "currency": "IDR", "size": "100", "unit": "ml"}},
    U_BDG: {"url": U_BDG, "business_name": "Yoghurt Corner Bandung", "product_name": "Frozen Yogurt Strawberry Cup",
            "kind": "langsung", "relevance_reason": "Frozen yogurt stroberi cup",
            "location": {"text": "Bandung", "quote": "Gerai frozen yogurt di Jl. Dago, Bandung"},
            "claims": [{"field": "identitas", "text": "gerai", "quote": "Yoghurt Corner Bandung"},
                       {"field": "produk", "text": "menu", "quote": "Frozen Yogurt Strawberry Cup"}], "price": None},
}


class Web:
    """Search engine + fetch + extraction model. `trace` records every call for the diagnosis."""

    def __init__(self):
        self.trace, self.requests, self.calls = [], [], []
        self.search_status = 200
        self.pages = dict(PAGES)
        self.cands = {k: dict(v) for k, v in CANDS.items()}
        self.fetched = []
        self.wide_hits = None   # urls a Tangerang-wide query returns (a city query has no 'alam sutera')

    def hit(self, q: str) -> list[str]:
        qn = q.lower()
        if self.wide_hits is not None and "alam sutera" not in qn:
            return list(self.wide_hits)
        out = []
        for u in self.pages:
            tags = TAGS.get(u, ())
            place = PLACES.get(u, "")
            if any(t in qn for t in tags) and (not place or place in qn or (place == "alam sutera" and "binus" in qn)
                                              or (place == "bandung" and "bandung" in qn)):
                out.append(u)
        return out

    def handler(self, request):
        self.requests.append(request)
        path = request.url.path
        if path == "/v1/tools/search":
            q = json.loads(request.content)["query"]
            self.calls.append("search")
            if self.search_status != 200:
                self.trace.append(("search", q, "GAGAL"))
                return httpx.Response(self.search_status, json={"error": {"message": f"bad {KEY}"}})
            urls = self.hit(q)
            self.trace.append(("search", q, urls))
            return httpx.Response(200, json={"results": [{"title": "t", "url": u, "snippet": "petunjuk", "summary": "",
                                                          "content": ""} for u in urls]})
        if path == "/v1/tools/fetch":
            u = json.loads(request.content)["url"]
            self.calls.append("fetch")
            self.fetched.append(u)
            self.trace.append(("fetch", u))
            return httpx.Response(200, json={"title": "Halaman", "content": self.pages[u]})
        body = json.loads(request.content)
        role = ROLE_OF[body["messages"][0]["content"]]
        p = json.loads(body["messages"][1]["content"])
        self.calls.append(role)
        if role == "cohort":
            n0 = len(p["existing_labels"])
            out = {"personas": [{"label": f"Persona {n0 + i}", "age": 21, "occupation": "Mahasiswa", "budget": "Rp15.000",
                                 "habits": "jajan sore", "needs": "camilan dingin"} for i in range(p["count"])]}
        elif role == "reaction":
            out = {"persona_id": p["persona"]["persona_id"], "attitude": "Tertarik", "reason": "Harga pas", "evidence_ids": []}
        else:
            out = {"candidates": [self.cands[x["url"]] for x in p.get("halaman", []) if x["url"] in self.cands]}
            self.trace.append(("model", [x["url"] for x in p.get("halaman", [])]))
        return httpx.Response(200, json={"model": "deepseek-test", "choices": [{"message": {"content": json.dumps(out)}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})

    def provider(self):
        return DeepSeekProvider(settings=S, transport=httpx.MockTransport(self.handler))
