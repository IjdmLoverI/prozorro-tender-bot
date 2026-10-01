"""Async client for the public ProZorro API (read-only, no key needed).

The tenders feed lists every change, oldest first, and hands back an opaque `offset` for the
next page. Asked with descending=1 it starts at the newest change instead, and its
`prev_page` offset then points forward from that moment: that is where live polling starts.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from tenderbot import __version__
from tenderbot.config import API_URL

log = logging.getLogger(__name__)

FEED_FIELDS = "procurementMethodType,status,tenderPeriod"
USER_AGENT = (
    f"prozorro-tender-bot/{__version__} (+https://github.com/IjdmLoverI/prozorro-tender-bot)"
)
RETRY_STATUSES = {429, 500, 502, 503, 504}


class ProzorroError(RuntimeError):
    """The API failed in a way retrying did not fix.

    `retryable` is False only when trying again later cannot help, e.g. a 404 for a tender.
    """

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class FeedItem:
    id: str
    date_modified: datetime
    status: str | None
    method_type: str | None


@dataclass(frozen=True)
class FeedPage:
    items: list[FeedItem]
    next_offset: str | None
    prev_offset: str | None


def _offset(link: dict[str, Any] | None) -> str | None:
    return str(link["offset"]) if link and link.get("offset") is not None else None


def parse_feed(payload: dict[str, Any]) -> FeedPage:
    try:
        items = [
            FeedItem(
                id=row["id"],
                date_modified=datetime.fromisoformat(row["dateModified"]),
                status=row.get("status"),
                method_type=row.get("procurementMethodType"),
            )
            for row in payload.get("data", [])
        ]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ProzorroError(f"malformed feed page: {exc!r}") from exc
    return FeedPage(items, _offset(payload.get("next_page")), _offset(payload.get("prev_page")))


class ProzorroClient:
    def __init__(
        self,
        base_url: str = API_URL,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30.0,
        retries: int = 4,
        backoff: float = 1.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            transport=transport,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        self._retries = retries
        self._backoff = backoff
        self._sleep = sleep

    async def __aenter__(self) -> ProzorroClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(self._retries + 1):
            delay = self._backoff * 2**attempt
            try:
                response = await self._http.get(path, params=params)
                if response.status_code < 400:
                    # A maintenance page can come with 200 and HTML: treat it as a failure.
                    return response.json()
            except (httpx.RequestError, ValueError) as exc:
                if attempt == self._retries:
                    raise ProzorroError(f"GET {path}: {exc!r}") from exc
                log.warning("GET %s failed (%r), retry in %.1fs", path, exc, delay)
            else:
                retryable = response.status_code in RETRY_STATUSES
                if not retryable or attempt == self._retries:
                    raise ProzorroError(
                        f"GET {path}: HTTP {response.status_code}", retryable=retryable
                    )
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    delay = max(delay, float(retry_after))
                log.warning("GET %s: HTTP %s, retry in %.1fs", path, response.status_code, delay)
            await self._sleep(delay)
        raise AssertionError("unreachable")

    async def feed(
        self, offset: str | None = None, *, descending: bool = False, limit: int = 1000
    ) -> FeedPage:
        params: dict[str, Any] = {"limit": limit, "opt_fields": FEED_FIELDS}
        if offset is not None:
            params["offset"] = offset
        if descending:
            params["descending"] = 1
        return parse_feed(await self._get("/tenders", params))

    async def tender(self, tender_id: str) -> dict[str, Any]:
        payload = await self._get(f"/tenders/{tender_id}")
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ProzorroError(f"tender {tender_id}: no data in the answer")
        return data

    async def backfill(self, since: datetime, *, limit: int = 1000) -> tuple[list[FeedItem], str]:
        """Changes made since `since`, oldest first, and the offset for polling forward."""
        first = await self.feed(descending=True, limit=limit)
        if first.prev_offset is None:
            raise ProzorroError("feed returned no forward offset")
        collected: list[FeedItem] = []
        page = first
        while True:
            fresh = [i for i in page.items if i.date_modified >= since]
            collected.extend(fresh)
            # The feed is ordered by the server's own clock, and dateModified can be a little
            # out of order, so a single older row does not end the walk; a page with no
            # fresh rows does.
            if not fresh or page.next_offset is None:
                break
            page = await self.feed(page.next_offset, descending=True, limit=limit)
        collected.reverse()
        return collected, first.prev_offset
