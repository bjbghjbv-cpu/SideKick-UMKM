from datetime import datetime
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from sidekick.contracts import *
from sidekick.readiness import assess

T0 = datetime(2026, 12, 1)
T1 = datetime(2026, 12, 5)
T2 = datetime(2026, 12, 10)


def pv(version_id="v2", **kw):
    base = dict(business_id="b1", product_id="p1", version_id=version_id, industry=Industry.FNB,
                name="Kopi Gayo Pouch", description="Biji kopi sangrai", price="45000",
                unit="pouch 250 g", target="Pekerja kantoran")
    return ProductVersion(**{**base, **kw})


def test_u01_arbitrary_product_validates():
    p = pv(name="Sambal Matah Botol", industry=Industry.RETAIL, price="0")
    assert p.name == "Sambal Matah Botol" and p.price == D("0")


@pytest.mark.parametrize("kw", [{"price": "-1"}, {"unit": "  "}, {"name": ""},
                                {"description": " "}, {"target": ""}])
def test_invalid_rejected(kw):
    with pytest.raises(ValidationError):
        pv(**kw)


def crit(vid="v2", at=T0):
    return OwnerCriteria(version_id=vid, recorded_at=at, min_participants=5, min_interested_share="0.6")


def mk_test(vid="v2", origin=Origin.DATA_AKTUAL, at=T1, n=10, k=7, tid="t"):
    return RealWorldTest(test_id=tid, version_id=vid, origin=origin, observed_at=at, participants=n, interested=k)


OK_REVIEW = Review(version_id="v2", verdict=CriticVerdict.TERKONFIRMASI, completed_at=T2)


def test_not_ready_is_revisi():
    assert assess(pv(), T2, concept_ready=False).status == Readiness.REVISI


def test_u05_simulation_only_caps_at_limited():
    a = assess(pv(), T2, concept_ready=True)
    assert a.status == Readiness.UJI_TERBATAS and a.missing


def test_u05_v1_test_does_not_count_for_v2():
    a = assess(pv("v2"), T2, concept_ready=True, criteria=crit(), tests=[mk_test("v1")], review=OK_REVIEW)
    assert a.status == Readiness.UJI_TERBATAS
    assert any("versi lain" in r for r in a.reasons)


@pytest.mark.parametrize("origin", [Origin.DATA_DEMO, Origin.SIMULASI_AI])
def test_u05_demo_test_does_not_count(origin):
    a = assess(pv(), T2, concept_ready=True, criteria=crit(), tests=[mk_test(origin=origin)], review=OK_REVIEW)
    assert a.status == Readiness.UJI_TERBATAS


def test_u05_v2_real_test_with_review_launches():
    a = assess(pv(), T2, concept_ready=True, criteria=crit(), tests=[mk_test("v1", tid="old"), mk_test()],
               review=OK_REVIEW)
    assert a.status == Readiness.DILUNCURKAN and not a.missing


def test_launch_needs_review_and_criteria_before_assessment():
    base = dict(concept_ready=True, tests=[mk_test()])
    assert assess(pv(), T2, criteria=crit(), review=None, **base).status == Readiness.UJI_TERBATAS
    pending = Review(version_id="v2", verdict=CriticVerdict.TERKONFIRMASI)
    assert assess(pv(), T2, criteria=crit(), review=pending, **base).status == Readiness.UJI_TERBATAS
    late = crit(at=datetime(2026, 12, 20))  # recorded after the assessment
    assert assess(pv(), T2, criteria=late, review=OK_REVIEW, **base).status == Readiness.UJI_TERBATAS


def test_launch_test_must_meet_criteria():
    weak = mk_test(k=2)
    a = assess(pv(), T2, concept_ready=True, criteria=crit(), tests=[weak], review=OK_REVIEW)
    assert a.status == Readiness.UJI_TERBATAS


def test_origin_kept_per_evidence_item():
    e = Evidence(evidence_id="e1", origin=Origin.DATA_DEMO, kind="uji", source_ref="x", observed_at=T0)
    assert e.origin == Origin.DATA_DEMO
    r = PersonaReaction(persona_id="p", cohort_id="c", version_id="v1", attitude=Attitude.MENOLAK, reason="Terlalu besar")
    assert r.origin == Origin.SIMULASI_AI


def test_f1_boundary_share_exact():
    from sidekick.readiness import meets
    assert meets(crit(), mk_test(n=10, k=6))
    assert not meets(crit(), mk_test(n=10, k=5))


def test_f2_test_before_criteria_counts_per_prd():
    old = mk_test(at=datetime(2026, 11, 20))  # observed before criteria recorded (T0)
    a = assess(pv(), T2, concept_ready=True, criteria=crit(), tests=[old], review=OK_REVIEW)
    assert a.status == Readiness.DILUNCURKAN


def test_f2_test_after_assessment_not_counted():
    a = assess(pv(), T2, concept_ready=True, criteria=crit(), tests=[mk_test(at=datetime(2026, 12, 11))],
               review=OK_REVIEW)
    assert a.status == Readiness.UJI_TERBATAS and any("setelah penilaian" in r for r in a.reasons)


def test_f2_review_must_follow_tests_and_precede_assessment():
    early = Review(version_id="v2", verdict=CriticVerdict.TERKONFIRMASI, completed_at=datetime(2026, 12, 3))
    a = assess(pv(), T2, concept_ready=True, criteria=crit(), tests=[mk_test(at=T1)], review=early)
    assert a.status == Readiness.UJI_TERBATAS and any("tinjauan" in r for r in a.reasons)
    future = Review(version_id="v2", verdict=CriticVerdict.TERKONFIRMASI, completed_at=datetime(2026, 12, 11))
    assert assess(pv(), T2, concept_ready=True, criteria=crit(), tests=[mk_test()], review=future).status == Readiness.UJI_TERBATAS
    same = Review(version_id="v2", verdict=CriticVerdict.TERKONFIRMASI, completed_at=T1)  # == observed_at
    assert assess(pv(), T2, concept_ready=True, criteria=crit(), tests=[mk_test(at=T1)], review=same).status == Readiness.DILUNCURKAN


def test_f1_criteria_changed_after_the_approving_review_voids_that_review():
    rev = Review(version_id="v2", verdict=CriticVerdict.TERKONFIRMASI, completed_at=T1)
    late = crit(at=datetime(2026, 12, 7))  # after the review, before the assessment
    a = assess(pv(), T2, concept_ready=True, criteria=late, tests=[mk_test(at=T0)], review=rev)
    assert a.status == Readiness.UJI_TERBATAS and any("Kriteria" in m or "kriteria" in m for m in a.missing + a.reasons)
    ok = crit(at=T1)  # recorded no later than the review completed: fine, even after the test
    assert assess(pv(), T2, concept_ready=True, criteria=ok, tests=[mk_test(at=T0)], review=rev).status == Readiness.DILUNCURKAN


def test_reasons_describe_tests_without_internal_ids():
    ok = assess(pv("v2"), T2, concept_ready=True, criteria=crit(), tests=[mk_test(tid="uuid-rahasia-123")], review=OK_REVIEW)
    bad = assess(pv("v2"), T2, concept_ready=True, criteria=crit(), tests=[mk_test(n=10, k=1, tid="uuid-rahasia-456")], review=OK_REVIEW)
    assert ok.status == Readiness.DILUNCURKAN and "7 dari 10" in ok.reasons[0]
    assert all("uuid-rahasia" not in r for r in ok.reasons + bad.reasons)
    assert any("1 dari 10" in r for r in bad.reasons)
