"""Role contract (strict validation) and the personal mode round trip. No network, no keys."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from conftest import register
from helpers_ai import OFFERS, SETTINGS, FakeNet
from sidekick import personal
from sidekick.app import create_app
from sidekick.config import Settings
from sidekick.pricing import normalize, parse_unit
from sidekick.roles import (ContractError, validate_cohort, validate_interview, validate_reaction,
                            validate_research)
from test_analysis import COFFEE, base, product, reactions, sql, start

NOW = datetime.now(timezone.utc).isoformat()
OFFER = {"name": "Kopi A", "url": "https://toko.example.com/a", "accessed_at": NOW, "price": "50000",
         "size": "250", "unit": "g"}
PID = str(uuid.uuid4())
EV = str(uuid.uuid4())


def reaction(**kw):
    return {"persona_id": PID, "attitude": "Ragu", "reason": "Mahal", "evidence_ids": [EV], **kw}


def test_research_contract_is_strict():
    assert validate_research({"offers": [OFFER]}).offers[0].price == 50000
    bad = [{**OFFER, "url": "toko.example.com"}, {**OFFER, "url": "javascript:alert(1)"},
           {k: v for k, v in OFFER.items() if k != "url"}, {k: v for k, v in OFFER.items() if k != "accessed_at"},
           {**OFFER, "accessed_at": "2026-01-01T00:00:00"},  # no timezone
           {**OFFER, "accessed_at": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()},
           {**OFFER, "price": "-1"}, {**OFFER, "size": "0"}, {**OFFER, "harga_dugaan": "1"}]
    for o in bad:
        with pytest.raises(ContractError):
            validate_research({"offers": [o]})
    with pytest.raises(ContractError, match="unavailable_reason"):
        validate_research({"offers": []})
    assert validate_research({"offers": [], "unavailable_reason": "Tidak ada sumber"}).offers == []
    with pytest.raises(ContractError, match="bukan JSON"):
        validate_research("```json\n{oops\n```")
    assert validate_research('```json\n{"offers": [], "unavailable_reason": "x"}\n```')
    with pytest.raises(ContractError, match="url tidak berasal"):
        validate_research({"offers": [OFFER]}, allowed_urls={"https://lain.example.com"})


def test_reaction_contract_rejects_foreign_persona_bad_attitude_empty_reason_and_unknown_evidence():
    kw = dict(expected_persona=PID, cohort_ids={PID}, valid_evidence={EV})
    assert validate_reaction(reaction(), **kw).attitude.value == "Ragu"
    for bad, msg in ((reaction(persona_id=str(uuid.uuid4())), "bukan bagian dari cohort"),
                     (reaction(attitude="Mungkin"), "attitude"), (reaction(reason="  "), "reason"),
                     (reaction(evidence_ids=[str(uuid.uuid4())]), "tidak ada untuk produk/versi"),
                     (reaction(extra="x"), "extra")):
        with pytest.raises(ContractError, match=msg):
            validate_reaction(bad, **kw)
    other = str(uuid.uuid4())
    with pytest.raises(ContractError, match="bukan persona yang diminta"):
        validate_reaction(reaction(persona_id=other), expected_persona=PID, cohort_ids={PID, other}, valid_evidence={EV})
    with pytest.raises(ContractError, match="evidence_id"):
        validate_interview({"persona_id": PID, "reply": "Halo", "evidence_ids": ["bukan-uuid"]}, **kw)
    assert validate_interview({"persona_id": PID, "reply": "Halo", "evidence_ids": [EV, EV]}, **kw).evidence_ids == [EV]


def test_cohort_contract_count_and_fields():
    p = {"label": "A", "occupation": "x", "budget": "y", "habits": "z", "needs": "w"}
    assert len(validate_cohort({"personas": [p, {**p, "label": "B"}]}, 2).personas) == 2
    with pytest.raises(ContractError, match="jumlah persona"):
        validate_cohort({"personas": [p]}, 2)
    with pytest.raises(ContractError):
        validate_cohort({"personas": [{**p, "budget": ""}]}, 1)


def test_unit_parsing_and_normalization():
    assert parse_unit("kantong 250 g") == (250, "g") and parse_unit("buah")[1] == "buah"
    assert parse_unit("pelanggan/bulan")[1] == "bulan" and parse_unit("karung") is None
    assert normalize(Decimal(50000), Decimal(250), "g") == (Decimal(200), "g")
    assert normalize(Decimal(100), Decimal(1), "kg") == (Decimal("0.1"), "g")
    assert normalize(Decimal(1), Decimal(1), "karung") is None


# ---- personal mode round trip ----------------------------------------------------------------
def test_personal_round_trip_through_the_cli(db, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_DATABASE_URL", db.admin_url)
    app = create_app(db.app_url, [], tmp_path / "o", settings=Settings())  # no provider at all
    c = TestClient(app)
    a = register(c)
    pid = product(c, a)
    vid = c.get(base(a, pid), headers=a["h"]).json()["version_id"]

    def cli(*argv, expect=0):
        code = personal.main(list(argv))
        out = capsys.readouterr()
        assert code == expect, out.err
        return out.out

    assert vid in cli("list")
    # 1. export the research input; the owner runs it by hand in Claude Code
    inp = json.loads(cli("export", vid, "research"))
    assert inp["version"]["name"] == COFFEE["name"] and inp["role"] == "market_research"
    f = tmp_path / "out.json"
    # an invalid output (no URL / access date) is rejected and nothing is stored
    f.write_text(json.dumps({"offers": [{"name": "X", "price": "1000"}]}), encoding="utf-8")
    cli("import", vid, "research", "--file", str(f), expect=2)
    assert sql(db, "SELECT count(*) FROM evidence WHERE version_id=%s", vid)[0][0] == 0
    # 2. valid research: Data Aktual only because URL + access date are present
    good = [{**o, "accessed_at": NOW} for o in OFFERS[:2]]
    f.write_text(json.dumps({"offers": good, "limitations": "Dua pembanding."}), encoding="utf-8")
    assert json.loads(cli("import", vid, "research", "--file", str(f)))["mode"] == "personal"
    assert [r[0] for r in sql(db, "SELECT DISTINCT origin FROM evidence WHERE version_id=%s", vid)] == ["Data Aktual"]
    # 3. cohort of 3 (Gratis), then a reaction per persona
    cin = json.loads(cli("export", vid, "cohort"))
    assert cin["count"] == 3
    prof = [{"label": f"Calon {i}", "occupation": "Pekerja", "budget": "Rp40.000", "habits": "Daring",
             "needs": "Praktis"} for i in range(3)]
    f.write_text(json.dumps({"personas": prof}), encoding="utf-8")
    cli("import", vid, "cohort", "--file", str(f))
    pers = [str(r[0]) for r in sql(db, "SELECT id FROM personas WHERE product_id=%s ORDER BY position", pid)]
    rin = json.loads(cli("export", vid, "reaction", "--persona", pers[0]))
    assert len(rin["competitors"]) == 2 and rin["persona"]["persona_id"] == pers[0]
    ev = rin["competitors"][0]["evidence_id"]
    for i, p in enumerate(pers):
        out = {"persona_id": p, "attitude": ["Tertarik", "Ragu", "Menolak"][i], "reason": f"Alasan {i}",
               "evidence_ids": [ev]}
        f.write_text(json.dumps(out), encoding="utf-8")
        cli("import", vid, "reaction", "--persona", p, "--file", str(f))
    # a hallucinated evidence id never gets stored
    f.write_text(json.dumps({"persona_id": pers[0], "attitude": "Ragu", "reason": "x",
                             "evidence_ids": [str(uuid.uuid4())]}), encoding="utf-8")
    cli("import", vid, "reaction", "--persona", pers[0], "--file", str(f), expect=2)
    # 4. interview round trip
    iin = json.loads(cli("export", vid, "interview", "--persona", pers[2], "--message", "Apa yang kurang?"))
    assert iin["initial_reaction"]["attitude"] == "Menolak" and iin["history"] == []
    f.write_text(json.dumps({"persona_id": pers[2], "reply": "Saya butuh ukuran lebih kecil.",
                             "evidence_ids": [ev]}), encoding="utf-8")
    cli("import", vid, "interview", "--persona", pers[2], "--message", "Apa yang kurang?", "--file", str(f))
    # the API shows the personal run with its own origin labels
    run = c.get(base(a, pid) + "/analysis-run", headers=a["h"]).json()
    assert run["mode"] == "personal" and run["status"] == "selesai" and run["usage"] is None
    assert run["can_retry"] is False
    rx = reactions(c, a, pid)
    assert rx["counts"]["Menolak"] == 1 and rx["origins"] == ["Simulasi AI"]
    comp = c.get(base(a, pid) + "/competitors", headers=a["h"]).json()
    assert {o["origin"] for o in comp["offers"]} == {"Data Aktual"} and comp["comparison"]["low"] == "180.00"
    conv = c.get(base(a, pid) + f"/personas/{pers[2]}/interview", headers=a["h"]).json()
    assert [m["role"] for m in conv["messages"]] == ["owner", "persona"]
    assert conv["messages"][1]["origin"] == "Simulasi AI"
    # export for the next question carries the history
    iin2 = json.loads(cli("export", vid, "interview", "--persona", pers[2], "--message", "Dan harganya?"))
    assert len(iin2["history"]) == 2
    # pressing Analisis in the app never replaces the personal run; the server will not retry it either
    r = start(c, a, pid)
    assert r.status_code == 200 and r.json()["run_id"] == run["run_id"]
    assert c.post(f"/businesses/{a['bid']}/analysis-runs/{run['run_id']}/retry", json={},
                  headers=a["h"]).status_code == 409
    # API interview on a personal run points to the CLI instead of calling a model
    r = c.post(base(a, pid) + f"/personas/{pers[0]}/interview/messages", json={"message": "x"}, headers=a["h"])
    assert r.status_code == 409 and r.json()["code"] == "personal_mode"
    assert c.get(f"/businesses/{a['bid']}/chat-quota", headers=a["h"]).json()["used"] == 0


def test_personal_refuses_to_mix_with_another_mode(db, tmp_path):
    net = FakeNet()
    app = create_app(db.app_url, [], tmp_path / "o", settings=SETTINGS, provider_overrides={"live": net.provider})
    c = TestClient(app)
    a = register(c)
    pid = product(c, a)
    start(c, a, pid)
    vid = c.get(base(a, pid), headers=a["h"]).json()["version_id"]
    with psycopg.connect(db.admin_url, row_factory=dict_row) as conn:
        with pytest.raises(personal.PersonalError, match="mode live"):
            personal.export_input(conn, vid, "research")
