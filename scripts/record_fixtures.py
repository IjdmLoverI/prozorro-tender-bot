"""Record test fixtures from the live ProZorro API.

Saves one feed page into tests/fixtures/ and a handful of open tenders of different
procurement types into src/tenderbot/demo/data/ (the tests and the demo both use them).
Tenders go through `slim_payload`, the same trimming the bot applies before storing them,
so no contact persons end up in the repository.

    python scripts/record_fixtures.py
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from tenderbot.config import API_URL
from tenderbot.models import slim_payload
from tenderbot.prozorro import FEED_FIELDS

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures"  # the feed page
TENDERS_OUT = ROOT / "src" / "tenderbot" / "demo" / "data"  # tenders: tests and the demo
WANTED = {
    ("aboveThreshold", "active.tendering"),
    ("priceQuotation", "active.tendering"),
    ("belowThreshold", "active.enquiries"),
    ("belowThreshold", "active.tendering"),
}


def dump(name: str, payload: dict, folder: Path = OUT) -> None:
    (folder / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    TENDERS_OUT.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url=API_URL, timeout=30) as client:
        params = {"descending": 1, "limit": 1000, "opt_fields": FEED_FIELDS}
        feed = client.get("/tenders", params=params).json()
        dump("feed_page.json", {**feed, "data": feed["data"][:20]})

        saved: dict[tuple[str, str], str] = {}
        for row in feed["data"]:
            key = (row.get("procurementMethodType"), row.get("status"))
            if key in WANTED and key not in saved:
                tender = client.get(f"/tenders/{row['id']}").json()["data"]
                name = f"tender_{key[0]}_{key[1].replace('.', '_')}.json"
                dump(name, slim_payload(tender), TENDERS_OUT)
                saved[key] = name
            if len(saved) == len(WANTED):
                break
    print("saved:", ", ".join(sorted(saved.values())) or "nothing")


if __name__ == "__main__":
    main()
