import pytest

from tenderbot.regions import KYIV_CITY, REGIONS, canonical_region, short_name


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Хмельницька область", "Хмельницька область"),
        ("Хмельницька обл.", "Хмельницька область"),
        ("хмельницька", "Хмельницька область"),
        ("м. Київ", KYIV_CITY),
        ("м.Київ", KYIV_CITY),
        ("місто Київ", KYIV_CITY),
        ("Київ", KYIV_CITY),
        ("Київська область", "Київська область"),
        ("Івано-Франківська область", "Івано-Франківська область"),
        ("Україна", None),
        ("", None),
        (None, None),
    ],
)
def test_canonical_region(raw, expected):
    assert canonical_region(raw) == expected


def test_every_region_is_its_own_canonical_form():
    assert len(REGIONS) == 25
    for region in REGIONS:
        assert canonical_region(region) == region


def test_short_names():
    assert short_name("Львівська область") == "Львівська"
    assert short_name(KYIV_CITY) == "Київ (місто)"
