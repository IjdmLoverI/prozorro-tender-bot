"""Record test fixtures from the live ProZorro API.

Saves one feed page and a handful of open tenders of different procurement types into
tests/fixtures/. Contact persons (names, phones, emails) are dropped so the fixtures carry
no personal data; only the fields the bot reads are kept.

    python scripts/record_fixtures.py
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx

API = "https://public-api.prozorro.gov.ua/api/2.5"
OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
WANTED = {
    ("aboveThreshold", "active.tendering"),
    ("priceQuotation", "active.tendering"),
    ("belowThreshold", "active.enquiries"),
    ("belowThreshold", "active.tendering"),
}


def slim_address(address: dict | None) -> dict:
    address = address or {}
    return {k: address[k] for k in ("region", "locality", "countryName") if k in address}


def slim_tender(t: dict) -> dict:
    pe = t.get("procuringEntity", {})
    return {
        "id": t["id"],
        "tenderID": t["tenderID"],
        "title": t.get("title", ""),
        "status": t["status"],
        "procurementMethodType": t["procurementMethodType"],
        "mainProcurementCategory": t.get("mainProcurementCategory"),
        "dateModified": t["dateModified"],
        "value": t.get("value"),
        "tenderPeriod": t.get("tenderPeriod"),
        "enquiryPeriod": t.get("enquiryPeriod"),
        "procuringEntity": {
            "name": pe.get("name", ""),
            "address": slim_address(pe.get("address")),
        },
        "items": [
            {
                "description": i.get("description", ""),
                "classification": i.get("classification"),
                "deliveryAddress": slim_address(i.get("deliveryAddress")),
            }
            for i in t.get("items", [])
        ],
        "lots": [
            {"title": lot.get("title", ""), "value": lot.get("value")} for lot in t.get("lots", [])
        ],
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url=API, timeout=30) as client:
        feed = client.get(
            "/tenders",
            params={
                "descending": 1,
                "limit": 1000,
                "opt_fields": "procurementMethodType,status,tenderPeriod",
            },
        ).json()
        page = {**feed, "data": feed["data"][:20]}
        (OUT / "feed_page.json").write_text(
            json.dumps(page, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        saved: dict[tuple[str, str], str] = {}
        for row in feed["data"]:
            key = (row.get("procurementMethodType"), row.get("status"))
            if key in WANTED and key not in saved:
                tender = client.get(f"/tenders/{row['id']}").json()["data"]
                name = f"tender_{key[0]}_{key[1].replace('.', '_')}.json"
                (OUT / name).write_text(
                    json.dumps(slim_tender(tender), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                saved[key] = name
            if len(saved) == len(WANTED):
                break
    print("saved:", ", ".join(sorted(saved.values())) or "nothing")


if __name__ == "__main__":
    main()
