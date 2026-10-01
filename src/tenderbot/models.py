"""The parts of a ProZorro tender the bot works with."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from tenderbot.regions import canonical_region

TENDER_PAGE = "https://prozorro.gov.ua/tender/{tender_id}"


@dataclass(frozen=True)
class Item:
    description: str
    cpv_id: str | None = None
    cpv_description: str | None = None
    region: str | None = None


@dataclass(frozen=True)
class Tender:
    id: str
    tender_id: str
    title: str
    status: str
    method_type: str
    date_modified: datetime
    buyer: str = ""
    buyer_region: str | None = None
    amount: float | None = None
    currency: str | None = None
    vat_included: bool | None = None
    end_date: datetime | None = None
    category: str | None = None
    items: tuple[Item, ...] = ()
    lot_titles: tuple[str, ...] = field(default_factory=tuple)

    @property
    def url(self) -> str:
        return TENDER_PAGE.format(tender_id=self.tender_id)

    @property
    def regions(self) -> frozenset[str]:
        """Canonical regions of the buyer and of every delivery address."""
        found = {canonical_region(self.buyer_region)}
        found.update(canonical_region(i.region) for i in self.items)
        return frozenset(r for r in found if r)

    @property
    def cpv_codes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(i.cpv_id for i in self.items if i.cpv_id))

    @property
    def main_cpv(self) -> Item | None:
        return next((i for i in self.items if i.cpv_id), None)

    def search_texts(self) -> list[str]:
        texts = [self.title, *self.lot_titles]
        for item in self.items:
            texts.append(item.description)
            if item.cpv_description:
                texts.append(item.cpv_description)
        return [t for t in texts if t]


def _slim_address(address: dict[str, Any] | None) -> dict[str, Any]:
    address = address or {}
    return {k: address[k] for k in ("region", "locality", "countryName") if k in address}


def slim_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Keep only what parse_tender reads. Drops contact persons, documents and bids.

    This is what gets stored, so the database holds no personal data from the API.
    """
    entity = data.get("procuringEntity") or {}
    return {
        "id": data["id"],
        "tenderID": data["tenderID"],
        "title": data.get("title", ""),
        "status": data["status"],
        "procurementMethodType": data["procurementMethodType"],
        "mainProcurementCategory": data.get("mainProcurementCategory"),
        "dateModified": data["dateModified"],
        "value": data.get("value"),
        "tenderPeriod": data.get("tenderPeriod"),
        "enquiryPeriod": data.get("enquiryPeriod"),
        "procuringEntity": {
            "name": entity.get("name", ""),
            "address": _slim_address(entity.get("address")),
        },
        "items": [
            {
                "description": i.get("description", ""),
                "classification": i.get("classification"),
                "deliveryAddress": _slim_address(i.get("deliveryAddress")),
            }
            for i in data.get("items") or []
        ],
        "lots": [
            {"title": lot.get("title", ""), "value": lot.get("value")}
            for lot in data.get("lots") or []
        ],
    }


def parse_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def parse_tender(data: dict[str, Any]) -> Tender:
    """Build a Tender from the `data` object of /tenders/{id}."""
    value = data.get("value") or {}
    entity = data.get("procuringEntity") or {}
    period = data.get("tenderPeriod") or {}
    items = tuple(
        Item(
            description=(raw.get("description") or "").strip(),
            cpv_id=(raw.get("classification") or {}).get("id"),
            cpv_description=(raw.get("classification") or {}).get("description"),
            region=(raw.get("deliveryAddress") or {}).get("region"),
        )
        for raw in data.get("items") or []
    )
    return Tender(
        id=data["id"],
        tender_id=data["tenderID"],
        title=(data.get("title") or "").strip(),
        status=data["status"],
        method_type=data["procurementMethodType"],
        date_modified=datetime.fromisoformat(data["dateModified"]),
        buyer=(entity.get("name") or "").strip(),
        buyer_region=(entity.get("address") or {}).get("region"),
        amount=value.get("amount"),
        currency=value.get("currency"),
        vat_included=value.get("valueAddedTaxIncluded"),
        end_date=parse_datetime(period.get("endDate")),
        category=data.get("mainProcurementCategory"),
        items=items,
        lot_titles=tuple(
            (lot.get("title") or "").strip() for lot in data.get("lots") or [] if lot.get("title")
        ),
    )
