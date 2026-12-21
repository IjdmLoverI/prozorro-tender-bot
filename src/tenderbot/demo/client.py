"""A stand-in for the ProZorro API that serves tenders recorded from the live one."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from tenderbot.prozorro import FeedItem, FeedPage, ProzorroError

DATA_DIR = Path(__file__).parent / "data"


def load_recorded(name: str) -> dict[str, Any]:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


class RecordedClient:
    """Same calls as ProzorroClient, answered from a script of feed pages.

    `backfill` returns the changes seen at start-up; `feed(offset)` then hands out one page
    per offset, so a demo can make a new tender "appear" by moving to the next offset.
    """

    def __init__(
        self,
        tenders: dict[str, dict[str, Any]],
        backfill_ids: list[str],
        pages: dict[str, list[str]],
    ) -> None:
        self.tenders = tenders
        self.backfill_ids = backfill_ids
        self.pages = pages  # offset -> tender ids; the offset after "pN" is "p(N+1)"

    def _item(self, tender_id: str) -> FeedItem:
        data = self.tenders[tender_id]
        return FeedItem(
            tender_id,
            datetime.fromisoformat(data["dateModified"]),
            data["status"],
            data["procurementMethodType"],
        )

    async def backfill(self, since: datetime, *, limit: int = 1000) -> tuple[list[FeedItem], str]:
        return [self._item(i) for i in self.backfill_ids], "p0"

    async def feed(
        self, offset: str | None, *, descending: bool = False, limit: int = 1000
    ) -> FeedPage:
        ids = self.pages.get(offset or "", [])
        following = f"p{int(offset[1:]) + 1}" if ids and offset else offset
        return FeedPage([self._item(i) for i in ids], following, None)

    async def tender(self, tender_id: str) -> dict[str, Any]:
        try:
            return self.tenders[tender_id]
        except KeyError:
            raise ProzorroError(f"tender {tender_id} not found", retryable=False) from None
