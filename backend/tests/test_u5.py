from sidekick.daily import qty


def test_countable_units_round_to_whole():
    assert qty("192.97", "kemasan") == "193"
    assert qty("31.76", "porsi") == "32"
    assert qty("7.000", "pcs") == "7"
    assert qty("0.4", "pcs") == "0"


def test_measured_units_use_decimal_comma():
    assert qty("31.76", "kg") == "31,76"
    assert qty("2.50", "liter") == "2,5"
    assert qty("1000", "g") == "1000"


def test_unparseable_stays_text():
    assert qty(None, "pcs") == ""
    assert qty("abc", "pcs") == "abc"
