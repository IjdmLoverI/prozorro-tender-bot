"""Follow the ProZorro feed, store new open tenders and record which users they match."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tenderbot import db
from tenderbot.config import Settings
from tenderbot.matcher import matches
from tenderbot.models import Tender, parse_tender, slim_payload
from tenderbot.prozorro import FeedItem, ProzorroClient, ProzorroError

log = logging.getLogger(__name__)

PAGE_LIMIT = 1000


class Poller:
    def __init__(
        self,
        client: ProzorroClient,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        on_match: Callable[[], None] | None = None,
    ) -> None:
        self.client = client
        self.sessions = sessions
        self.settings = settings
        self.clock = clock
        self.on_match = on_match  # nudges the notifier so it does not wait for its next tick

    def wanted(self, item: FeedItem) -> bool:
        return (
            item.status in self.settings.open_statuses
            and item.method_type not in self.settings.excluded_types
        )

    async def ensure_offset(self) -> str:
        """Saved feed position, or a fresh one after looking BACKFILL_HOURS back."""
        async with self.sessions() as session:
            offset = await db.get_offset(session)
        if offset is not None:
            return offset
        since = self.clock() - timedelta(hours=self.settings.backfill_hours)
        items, offset = await self.client.backfill(since, limit=PAGE_LIMIT)
        log.info("backfill: %d changes since %s", len(items), since.isoformat())
        await self.process(items)
        async with self.sessions.begin() as session:
            await db.set_offset(session, offset)
        return offset

    async def step(self, offset: str) -> tuple[str, int]:
        """Read one forward page. Returns the next offset and how many changes it held."""
        page = await self.client.feed(offset, limit=PAGE_LIMIT)
        if not page.items:
            return offset, 0
        await self.process(page.items)
        next_offset = page.next_offset or offset
        async with self.sessions.begin() as session:
            await db.set_offset(session, next_offset)
        return next_offset, len(page.items)

    async def process(self, items: list[FeedItem]) -> int:
        """Fetch, store and match the open tenders among `items`. Returns new match count."""
        ids = list(dict.fromkeys(i.id for i in items if self.wanted(i)))
        if not ids:
            return 0
        async with self.sessions() as session:
            known = await db.known_tender_ids(session, ids)
        fresh = [i for i in ids if i not in known]
        if not fresh:
            return 0

        gate = asyncio.Semaphore(self.settings.detail_concurrency)

        async def fetch(tender_id: str) -> tuple[Tender, dict] | None:
            async with gate:
                try:
                    data = await self.client.tender(tender_id)
                except ProzorroError as exc:
                    log.warning("tender %s skipped: %s", tender_id, exc)
                    return None
            payload = slim_payload(data)
            return parse_tender(payload), payload

        fetched = [r for r in await asyncio.gather(*(fetch(i) for i in fresh)) if r]
        now = self.clock()
        new_matches = 0
        async with self.sessions.begin() as session:
            filters = await db.active_filters(session)
            for tender, payload in fetched:
                # The feed row may be minutes old; trust the full record.
                if tender.status not in self.settings.open_statuses:
                    continue
                await db.save_tender(session, tender, payload)
                matched_users: set[int] = set()
                for af in filters:
                    if af.user_id in matched_users or not matches(tender, af.filter, now=now):
                        continue
                    if await db.add_match(session, af.user_id, af.filter_id, tender.id):
                        matched_users.add(af.user_id)
                new_matches += len(matched_users)
        log.info("processed %d new tenders, %d matches", len(fetched), new_matches)
        if new_matches and self.on_match:
            self.on_match()
        return new_matches

    async def run(self, stop: asyncio.Event) -> None:
        offset: str | None = None
        while not stop.is_set():
            try:
                if offset is None:
                    offset = await self.ensure_offset()
                offset, count = await self.step(offset)
            except ProzorroError as exc:
                log.warning("feed error: %s", exc)
                count = 0
            if count < PAGE_LIMIT:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=self.settings.poll_interval)
