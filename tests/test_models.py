from datetime import datetime

from conftest import FIXTURES, load
from tenderbot.models import parse_tender
from tenderbot.regions import KYIV_CITY


def test_parse_full_tender(pumps):
    assert pumps.tender_id == "UA-2026-10-01-007508-a"
    assert pumps.title == "Насоси та компресори"
    assert pumps.status == "active.tendering"
    assert pumps.method_type == "aboveThreshold"
    assert pumps.amount == 266666.66
    assert pumps.currency == "UAH"
    assert pumps.vat_included is False
    assert pumps.end_date == datetime.fromisoformat("2026-10-19T09:00:00+03:00")
    assert len(pumps.items) == 4
    assert pumps.cpv_codes == ("42120000-6",)
    assert pumps.lot_titles == ("Насоси та компресори",)
    assert pumps.url == "https://prozorro.gov.ua/tender/UA-2026-10-01-007508-a"


def test_regions_merge_buyer_and_delivery(printers):
    # The buyer says "Київська область", delivery goes to the city: both count.
    assert printers.regions == {"Київська область", KYIV_CITY}


def test_every_recorded_fixture_parses():
    for path in FIXTURES.glob("tender_*.json"):
        tender = parse_tender(load(path.name))
        assert tender.title
        assert tender.status.startswith("active.")


def test_missing_optional_parts():
    tender = parse_tender(
        {
            "id": "x",
            "tenderID": "UA-1",
            "status": "active.tendering",
            "procurementMethodType": "belowThreshold",
            "dateModified": "2026-10-01T10:00:00+03:00",
        }
    )
    assert tender.amount is None
    assert tender.end_date is None
    assert tender.items == ()
    assert tender.regions == frozenset()
