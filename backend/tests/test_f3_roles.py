"""F3: stray identity keys are ignored for every role; any other unknown field, wrong persona/evidence/count still fails."""
import json

import pytest

from sidekick.roles import ContractError, validate_cohort, validate_interview, validate_reaction

PID, OTHER = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
STRAY = {"version_id": "v", "version_no": 1, "product_id": "p", "business_id": "b"}


def reaction(**extra):
    return {"persona_id": PID, "attitude": "Tertarik", "reason": "Cocok", "evidence_ids": ["e1"], **extra}


def vr(raw, **kw):
    return validate_reaction(raw, expected_persona=PID, cohort_ids={PID, OTHER}, valid_evidence={"e1"}, **kw)


def persona(i):
    return {"label": f"P{i}", "age": 25, "occupation": "Kerja", "budget": "Rp1", "habits": "x", "needs": "y"}


def test_reaction_with_identity_keys_passes_as_dict_and_as_json_string():
    assert vr(reaction(**STRAY)).persona_id == PID
    assert vr(json.dumps(reaction(**STRAY))).attitude == "Tertarik"


def test_other_unknown_field_still_fails():
    with pytest.raises(ContractError) as e:
        vr(reaction(harga_pasar=1))
    assert "harga_pasar" in e.value.problems[0]


def test_cohort_identity_keys_pass_but_wrong_count_fails():
    ok = validate_cohort({"personas": [persona(1), persona(2)], **STRAY}, 2)
    assert len(ok.personas) == 2
    with pytest.raises(ContractError) as e:
        validate_cohort({"personas": [persona(1)], **STRAY}, 2)
    assert "jumlah persona" in e.value.problems[0]


def test_interview_identity_keys_pass():
    out = validate_interview({"persona_id": PID, "reply": "Halo", "evidence_ids": [], **STRAY},
                             expected_persona=PID, cohort_ids={PID}, valid_evidence=set())
    assert out.reply == "Halo"


def test_citation_and_persona_mismatch_still_fail_with_identity_keys():
    with pytest.raises(ContractError) as e:
        vr(reaction(evidence_ids=["bukan-bukti"], **STRAY))
    assert "evidence_id" in e.value.problems[0]
    with pytest.raises(ContractError) as e:
        vr({**reaction(**STRAY), "persona_id": OTHER})
    assert "bukan persona yang diminta" in e.value.problems[0]


def test_broken_json_is_a_readable_indonesian_error():
    with pytest.raises(ContractError) as e:
        vr('{"persona_id": "x", "attit')
    assert e.value.problems[0].startswith("keluaran bukan JSON yang valid")


def test_user_facing_problems_carry_no_uuid():
    with pytest.raises(ContractError) as e:
        vr({**reaction(evidence_ids=["e-rahasia"]), "persona_id": OTHER})
    text = " ".join(e.value.problems)
    assert OTHER not in text and PID not in text and "e-rahasia" not in text
