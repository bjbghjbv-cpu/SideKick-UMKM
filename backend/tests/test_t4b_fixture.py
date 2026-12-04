"""T4b: the Data Demo fixture changes exactly one persona when the demo product's price drops below the base."""
import json
from pathlib import Path

from sidekick.providers import FixtureProvider
from sidekick.roles import CompetitorRef, PersonaRef, ReactionInput, VersionIn

FX = json.loads((Path(__file__).resolve().parent.parent / "fixtures" / "demo_pouch.json").read_text(encoding="utf-8"))
COMP = [CompetitorRef(evidence_id=f"e{i}", name="x", url="https://example.com", price="1", currency="IDR") for i in range(3)]


def reactions(price):
    v = VersionIn(version_id="v", name="Pouch kabel lipat", description="d", industry="Ritel/D2C", price=price,
                  currency="IDR", unit="per buah", target="t")
    return {p["profile"]["label"]: FixtureProvider().react(ReactionInput(
        version=v, persona=PersonaRef(persona_id=p["profile"]["label"], profile=p["profile"]), competitors=COMP)).data
        for p in FX["personas"]}


def test_lower_price_changes_only_the_listed_persona():
    a, b = reactions("45000.00"), reactions("39000.00")
    changed = [k for k in a if (a[k]["attitude"], a[k]["reason"]) != (b[k]["attitude"], b[k]["reason"])]
    assert changed == ["Bayu, mahasiswa"] and b[changed[0]]["attitude"] == "Tertarik"
    assert a["Dewi, fotografer lepas"]["attitude"] == b["Dewi, fotografer lepas"]["attitude"] == "Menolak"


def test_no_reaction_cites_a_price_that_is_not_the_versions_price():
    for price, other in (("39000.00", "Rp45.000"), ("45000.00", "Rp39.000")):
        v = VersionIn(version_id="v", name="Pouch kabel lipat", description="d", industry="Ritel/D2C", price=price,
                      currency="IDR", unit="per buah", target="t")
        for p in FX["personas"]:
            out = FixtureProvider().react(ReactionInput(version=v, persona=PersonaRef(persona_id="x", profile=p["profile"]), competitors=COMP)).data
            assert other not in out["reason"], (price, p["profile"]["label"])
    # interview replies do not depend on the version, so they must not state a price at all
    assert not any("Rp45.000" in p["interview_reply"] for p in FX["personas"])
