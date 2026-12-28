"""Follow the ProZorro feed, store new open tenders and record which users they match."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tenderbot import db
from tenderbot.config import Settings
from tenderbot.matcher import matches
from tenderbot.models import Tender, parse_tender, slim_payload
from tenderbot.prozorro import FeedItem, ProzorroClient, ProzorroError

log = logging.getLogger(__name__)

PAGE_LIMIT = 1000
# A tender whose details keep failing with retryable errors holds the feed position back
# this many times, then it is given up so one broken record cannot stall everything.
MAX_TENDER_ATTEMPTS = 5
BACKFILL_ATTEMPTS = 3
CLEANUP_INTERVAL = timedelta(days=1)


@dataclass(frozen=True)
class Outcome:
    matches: int = 0
    retry: bool = False  # some tender failed for now: read the same page again later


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
        self._failures: dict[str, int] = {}
        self._cleaned_at: datetime | None = None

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
        # Backfilled rows sit before the forward offset, so failures are retried right here.
        for _ in range(BACKFILL_ATTEMPTS):
            if not (await self.process(items)).retry:
                break
        async with self.sessions.begin() as session:
            await db.set_offset(session, offset)
        return offset

    async def step(self, offset: str) -> tuple[str, int]:
        """Read one forward page. Returns the offset to read next and how many changes came."""
        page = await self.client.feed(offset, limit=PAGE_LIMIT)
        if not page.items:
            return offset, 0
        outcome = await self.process(page.items)
        if outcome.retry:
            # Stay on this page; known tenders are skipped when it is read again.
            return offset, 0
        next_offset = page.next_offset or offset
        async with self.sessions.begin() as session:
            await db.set_offset(session, next_offset)
        return next_offset, len(page.items)

    async def _fetch(self, tender_id: str, gate: asyncio.Semaphore) -> tuple[Tender, dict] | bool:
        """The parsed tender, True to retry it later, or False to give it up."""
        async with gate:
            try:
                data = await self.client.tender(tender_id)
            except ProzorroError as exc:
                if not exc.retryable:
                    log.warning("tender %s skipped: %s", tender_id, exc)
                    return False
                attempts = self._failures[tender_id] = self._failures.get(tender_id, 0) + 1
                if attempts >= MAX_TENDER_ATTEMPTS:
                    log.error("tender %s given up after %d attempts: %s", tender_id, attempts, exc)
                    self._failures.pop(tender_id, None)
                    return False
                log.warning("tender %s failed (attempt %d): %s", tender_id, attempts, exc)
                return True
        self._failures.pop(tender_id, None)
        try:
            payload = slim_payload(data)
            return parse_tender(payload), payload
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            log.warning("tender %s has an unexpected shape, skipped: %r", tender_id, exc)
            return False

    async def process(self, items: list[FeedItem]) -> Outcome:
        """Fetch, store and match the open tenders among `items`."""
        ids = list(dict.fromkeys(i.id for i in items if self.wanted(i)))
        if not ids:
            return Outcome()
        async with self.sessions() as session:
            known = await db.known_tender_ids(session, ids)
        fresh = [i for i in ids if i not in known]
        if not fresh:
            return Outcome()

        gate = asyncio.Semaphore(self.settings.detail_concurrency)
        results = await asyncio.gather(*(self._fetch(i, gate) for i in fresh))
        fetched = [r for r in results if isinstance(r, tuple)]
        retry = any(r is True for r in results)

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
        log.info(
            "processed %d new tenders, %d matches%s",
            len(fetched),
            new_matches,
            ", some to retry" if retry else "",
        )
        if new_matches and self.on_match:
            self.on_match()
        return Outcome(new_matches, retry)

    async def clean_up(self) -> None:
        """Once a day, delete tenders that ended long ago; in batches to keep the locks short."""
        now = self.clock()
        if self._cleaned_at is not None and now - self._cleaned_at < CLEANUP_INTERVAL:
            return
        total = 0
        while True:
            async with self.sessions.begin() as session:
                deleted = await db.delete_ended_tenders(session, now)
            if not deleted:
                break
            total += deleted
        self._cleaned_at = now
        if total:
            log.info("deleted %d old tenders", total)

    async def run(self, stop: asyncio.Event) -> None:
        offset: str | None = None
        while not stop.is_set():
            count = 0
            try:
                if offset is None:
                    offset = await self.ensure_offset()
                offset, count = await self.step(offset)
                await self.clean_up()
            except ProzorroError as exc:
                log.warning("feed error: %s", exc)
            except Exception:  # a bad page or a locked database must not end polling
                log.exception("poller pass failed")
            if count < PAGE_LIMIT:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=self.settings.poll_interval)
