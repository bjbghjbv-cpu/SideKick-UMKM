import pytest
from datetime import date
from decimal import Decimal as D

from sidekick.pricing import Offer, compare
from sidekick.themes import ReviewItem, count_themes, main_complaint_supported

P = (date(2026, 11, 1), date(2026, 11, 30))


def test_u02_two_comparable_one_without_size():
    c = compare([Offer(source="a", price=D("50000"), size=D("250"), unit="g"),
                 Offer(source="b", price=D("90000"), size=D("0.5"), unit="kg"),
                 Offer(source="c", price=D("30000"))], "g")
    a, b, x = c.offers
    assert a.price_per_base == D("200") and b.price_per_base == D("180") and b.base_unit == "g"
    assert not x.included and x.origin_price == D("30000") and "tidak tersedia" in x.reason
    assert (c.low, c.high, c.indicative) == (D("180"), D("200"), False)


def test_single_comparator_indicative_and_no_invented_range():
    c = compare([Offer(source="a", price=D("50000"), size=D("250"), unit="g")], "g")
    assert c.indicative
    n = compare([Offer(source="a", price=D("50000"), size=D("1"), unit="l")], "g")  # volume vs mass
    assert n.low is None and not n.offers[0].included and n.offers[0].origin_price == D("50000")


def test_billing_period_conversion():
    c = compare([Offer(source="a", price=D("1200000"), size=D("1"), unit="tahun"),
                 Offer(source="b", price=D("120000"), size=D("1"), unit="bulan")], "bulan")
    assert c.low == D("100000") and c.high == D("120000")


def rv(i, themes, day=date(2026, 11, 5), role="pelanggan", **kw):
    return ReviewItem(source="s", source_id=i, role=role, day=day, themes=themes, **kw)


def test_u04_price_is_not_main_complaint():
    rs = [rv("p1", ["harga"])] + [rv(f"s{i}", ["segel"]) for i in range(8)]
    cnt = count_themes(rs, *P)
    assert cnt.totals == {"harga": 1, "segel": 8} and cnt.unique_total == 9 and cnt.period == P
    ok, why = main_complaint_supported(cnt, "harga")
    assert not ok and "segel" in why
    assert main_complaint_supported(cnt, "segel")[0]


def test_tie_does_not_support_main_claim():
    cnt = count_themes([rv(f"a{i}", ["harga"]) for i in range(3)] + [rv(f"b{i}", ["segel"]) for i in range(3)], *P)
    assert not main_complaint_supported(cnt, "harga")[0]


def test_u06_duplicate_import_and_roles():
    rs = [rv("r1", ["kemasan", "pengiriman", "kemasan"]),
          rv("r1", ["kemasan", "pengiriman"]),  # re-import, same id
          rv("c1", ["harga"], role="calon pembeli")]
    cnt = count_themes(rs, *P)
    assert cnt.unique_total == 2 and cnt.duplicates_dropped == 1
    assert cnt.by_role == {"pelanggan": {"kemasan": 1, "pengiriman": 1}, "calon pembeli": {"harga": 1}}
    assert cnt.role_totals == {"pelanggan": 1, "calon pembeli": 1}


def test_similar_text_different_ids_not_merged_and_import_ref_dedupes():
    same = "Segel bocor"
    cnt = count_themes([rv("a", ["segel"], quote=same), rv("b", ["segel"], quote=same)], *P)
    assert cnt.totals["segel"] == 2
    cnt = count_themes([ReviewItem(source="s", import_ref="f1:3", role="x", day=P[0], themes=["t"]),
                        ReviewItem(source="s", import_ref="f1:3", role="x", day=P[0], themes=["t"])], *P)
    assert cnt.unique_total == 1


def test_period_filter():
    cnt = count_themes([rv("a", ["t"], day=date(2026, 10, 1))], *P)
    assert cnt.unique_total == 0


def test_f7_currency_mismatch_excluded_and_negative_rejected():
    c = compare([Offer(source="a", price=D("10"), size=D("250"), unit="g", currency="USD"),
                 Offer(source="b", price=D("50000"), size=D("250"), unit="g")], "g")
    assert not c.offers[0].included and "USD" in c.offers[0].reason and c.indicative
    assert compare([Offer(source="a", price=D("10"), size=D("1"), unit="g", currency="USD")], "g",
                   currency="USD").offers[0].included
    with pytest.raises(ValueError):
        Offer(source="a", price=D("-1"))


def test_f8_ids_scoped_by_source():
    a = ReviewItem(source="tokopedia", source_id="1", role="x", day=P[0], themes=["t"])
    b = ReviewItem(source="shopee", source_id="1", role="x", day=P[0], themes=["t"])
    assert count_themes([a, b], *P).unique_total == 2
    assert count_themes([a, a], *P).duplicates_dropped == 1


def test_f8_dedupe_by_either_key():
    a = ReviewItem(source="s", source_id="1", import_ref="f:1", role="x", day=P[0], themes=["t"])
    b = ReviewItem(source="s", source_id="2", import_ref="f:1", role="x", day=P[0], themes=["t"])
    c = ReviewItem(source="s", source_id="1", import_ref="f:9", role="x", day=P[0], themes=["t"])
    cnt = count_themes([a, b, c], *P)
    assert cnt.unique_total == 1 and cnt.duplicates_dropped == 2
    with pytest.raises(ValueError):
        ReviewItem(source="s", role="x", day=P[0], themes=["t"])
