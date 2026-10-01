from datetime import datetime

import pytest

from tenderbot.matcher import (
    Filter,
    cpv_prefix,
    matches,
    normalize,
    parse_budget,
    parse_cpv,
    parse_list,
    phrase_matches,
    words,
)
from tenderbot.regions import KYIV_CITY


def test_normalize_unifies_apostrophes_case_and_spaces():
    assert normalize("  Комп’ютерне   ОБЛАДНАННЯ ") == "комп'ютерне обладнання"
    assert normalize("компʼютер") == normalize("комп'ютер")


@pytest.mark.parametrize(
    ("phrase", "text", "hit"),
    [
        ("ноутбук", "Закупівля ноутбуків для школи", True),
        ("насосний агрегат", "Насосний агрегат свердловинний", True),
        ("агрегат насосний", "Насосний агрегат свердловинний", True),  # word order is free
        ("насос дизельний", "Насосний агрегат свердловинний", False),  # every word must be there
        ("комп'ютер", "Комп’ютерне обладнання", True),
        ("б/в", "Принтер б/в", True),
        ("б/в", "Батареї великі", False),  # short tokens are whole words only
        ("", "anything", False),
    ],
)
def test_phrase_matches(phrase, text, hit):
    assert phrase_matches(phrase, words(text)) is hit


def test_keyword_hits_title_items_and_cpv_description(pumps, printers):
    assert matches(pumps, Filter(keywords=("свердловинний",)))
    assert matches(printers, Filter(keywords=("комп'ютерне",)))  # only in the ДК021 description
    assert not matches(pumps, Filter(keywords=("ноутбук",)))


def test_keywords_are_alternatives(pumps):
    assert matches(pumps, Filter(keywords=("ноутбук", "насос")))


def test_minus_words_drop_a_match(pumps):
    assert not matches(pumps, Filter(keywords=("насос",), minus_words=("свердловинний",)))


def test_cpv_prefix_parsing():
    assert cpv_prefix("30230000-0") == "3023"
    assert cpv_prefix("302") == "302"
    assert cpv_prefix("42000000") == "42"
    assert cpv_prefix("abc") is None
    assert cpv_prefix("1") is None


def test_cpv_filter(pumps, printers):
    assert matches(printers, Filter(cpv_prefixes=("302",)))
    assert not matches(pumps, Filter(cpv_prefixes=("302",)))


def test_keyword_or_cpv(pumps, printers):
    f = Filter(keywords=("насос",), cpv_prefixes=("302",))
    assert matches(pumps, f)
    assert matches(printers, f)


def test_regions(pumps, printers):
    assert matches(pumps, Filter(regions=("Хмельницька область",)))
    assert not matches(pumps, Filter(regions=("Львівська область",)))
    assert matches(printers, Filter(regions=(KYIV_CITY,)))  # by delivery address
    assert matches(printers, Filter(regions=("Київська область",)))  # by buyer


def test_budget(pumps):
    assert matches(pumps, Filter(min_amount=100_000, max_amount=300_000))
    assert not matches(pumps, Filter(min_amount=300_000))
    assert not matches(pumps, Filter(max_amount=100_000))


def test_budget_needs_an_amount(pumps):
    from dataclasses import replace

    no_value = replace(pumps, amount=None)
    assert matches(no_value, Filter())
    assert not matches(no_value, Filter(min_amount=1))


def test_closed_tender_is_skipped(pumps):
    after_deadline = datetime.fromisoformat("2026-10-20T00:00:00+03:00")
    before_deadline = datetime.fromisoformat("2026-10-02T00:00:00+03:00")
    assert not matches(pumps, Filter(), now=after_deadline)
    assert matches(pumps, Filter(), now=before_deadline)


def test_parse_list():
    assert parse_list("Ноутбук, комп’ютер;принтер\nноутбук,, ") == (
        "ноутбук",
        "комп'ютер",
        "принтер",
    )


def test_parse_cpv():
    assert parse_cpv("30230000-0, 302 4212") == (("3023", "302", "4212"), ())
    assert parse_cpv("302, xyz") == (("302",), ("xyz",))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("100000-500000", (100_000, 500_000)),
        ("100 000 – 500 000", (100_000, 500_000)),
        ("від 50 тис", (50_000, None)),
        ("до 1,5 млн", (None, 1_500_000)),
        ("200000", (200_000, None)),
    ],
)
def test_parse_budget(text, expected):
    assert parse_budget(text) == expected


@pytest.mark.parametrize("text", ["", "багато", "500000-100000"])
def test_parse_budget_rejects(text):
    with pytest.raises(ValueError):
        parse_budget(text)
