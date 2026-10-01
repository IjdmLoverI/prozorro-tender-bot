"""Deliver matches: instantly, one card per tender, or once a day as a digest."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from enum import Enum

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tenderbot import db, texts
from tenderbot.config import Settings
from tenderbot.export import build_xlsx
from tenderbot.models import Tender

log = logging.getLogger(__name__)

TICK = 30.0  # seconds between checks when nobody nudges
GLOBAL_GAP = 1 / 25  # Telegram allows about 30 messages per second overall
CHAT_GAP = 1.0  # and about one per second into the same chat
# More instant matches than this at once (after a pause, a mode switch, a busy hour) go out
# as one summary with a file instead of a wall of cards.
INSTANT_BURST = 10


class Delivery(Enum):
    OK = "ok"
    BLOCKED = "blocked"  # the user blocked the bot: keep their matches for later
    FAILED = "failed"  # Telegram refused this message: give it up, keep going


def open_button(tender: Tender) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=texts.OPEN_ON_PROZORRO, url=tender.url)]]
    )


class Notifier:
    def __init__(
        self,
        bot: Bot,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.bot = bot
        self.sessions = sessions
        self.settings = settings
        self.clock = clock
        self._wake = asyncio.Event()
        self._last_global = 0.0
        self._last_chat: dict[int, float] = {}

    def nudge(self) -> None:
        self._wake.set()

    async def _throttle(self, chat_id: int) -> None:
        now = time.monotonic()
        wait = max(
            self._last_global + GLOBAL_GAP - now,
            self._last_chat.get(chat_id, 0.0) + CHAT_GAP - now,
            0.0,
        )
        if wait:
            await asyncio.sleep(wait)
        self._last_global = self._last_chat[chat_id] = time.monotonic()

    async def _deliver(self, chat_id: int, send: Callable[[], Awaitable[object]]) -> Delivery:
        """Run one Bot call within the rate limits."""
        while True:
            await self._throttle(chat_id)
            try:
                await send()
                return Delivery.OK
            except TelegramRetryAfter as exc:
                log.warning("flood control, waiting %ss", exc.retry_after)
                await asyncio.sleep(exc.retry_after)
            except TelegramForbiddenError:
                log.info("chat %s blocked the bot, pausing it", chat_id)
                async with self.sessions.begin() as session:
                    await db.set_paused(session, chat_id, True)
                return Delivery.BLOCKED
            except TelegramAPIError as exc:
                log.warning("message to chat %s refused: %s", chat_id, exc)
                return Delivery.FAILED

    async def _mark_sent(self, match_ids: list[int]) -> None:
        async with self.sessions.begin() as session:
            await db.mark_sent(session, match_ids)

    def _split_open(
        self, pending: list[db.PendingMatch]
    ) -> tuple[list[db.PendingMatch], list[int]]:
        """Matches still taking offers, and ids of those whose deadline has passed."""
        now = self.clock()
        live = [p for p in pending if p.tender.end_date is None or p.tender.end_date > now]
        live_ids = {p.match_id for p in live}
        return live, [p.match_id for p in pending if p.match_id not in live_ids]

    async def _send_bundle(self, chat_id: int, tenders: list[Tender], *, digest: bool) -> Delivery:
        """One summary message; the full list follows as a workbook when it is long."""
        zone = self.settings.zone
        result = await self._deliver(
            chat_id,
            lambda: self.bot.send_message(chat_id, texts.digest_text(tenders, zone, digest=digest)),
        )
        if result is Delivery.OK and len(tenders) > texts.DIGEST_LIMIT:
            try:
                now = self.clock()
                data = build_xlsx([(now, t) for t in tenders], zone)
                name = f"prozorro-{now.astimezone(zone):%Y-%m-%d}.xlsx"
                await self._deliver(
                    chat_id,
                    lambda: self.bot.send_document(chat_id, BufferedInputFile(data, filename=name)),
                )
            except Exception:  # the summary is out; a broken attachment must not resend it
                log.exception("workbook for chat %s failed", chat_id)
        return result

    async def send_instant(self) -> int:
        async with self.sessions() as session:
            pending = await db.pending_matches(session, mode=db.INSTANT)
        by_user: dict[int, list[db.PendingMatch]] = {}
        for p in pending:
            by_user.setdefault(p.user_id, []).append(p)

        sent = 0
        for chat_id, matches in by_user.items():
            live, closed = self._split_open(matches)
            await self._mark_sent(closed)
            if len(live) > INSTANT_BURST:
                result = await self._send_bundle(chat_id, [p.tender for p in live], digest=False)
                if result is not Delivery.BLOCKED:
                    await self._mark_sent([p.match_id for p in live])
                    sent += len(live) if result is Delivery.OK else 0
                continue
            for p in live:
                result = await self._deliver(
                    chat_id,
                    lambda p=p, chat_id=chat_id: self.bot.send_message(
                        chat_id,
                        texts.tender_card(p.tender, self.settings.zone),
                        reply_markup=open_button(p.tender),
                    ),
                )
                if result is Delivery.BLOCKED:
                    break  # the rest waits until the user unblocks and resumes
                await self._mark_sent([p.match_id])
                sent += result is Delivery.OK
        return sent

    async def send_digest(self, chat_id: int) -> int:
        """Send one user's pending digest now. Returns how many tenders it carried."""
        async with self.sessions() as session:
            pending = await db.pending_matches(session, mode=db.DIGEST, user_id=chat_id)
        live, closed = self._split_open(pending)
        await self._mark_sent(closed)
        if not live:
            return 0
        result = await self._send_bundle(chat_id, [p.tender for p in live], digest=True)
        if result is Delivery.BLOCKED:
            return 0
        await self._mark_sent([p.match_id for p in live])
        return len(live) if result is Delivery.OK else 0

    async def send_digests(self) -> int:
        local = self.clock().astimezone(self.settings.zone)
        async with self.sessions() as session:
            due = await db.users_due_for_digest(session, local.date(), local.hour)
        total = 0
        for chat_id in due:
            total += await self.send_digest(chat_id)
            async with self.sessions.begin() as session:
                await db.mark_digest_done(session, chat_id, local.date())
        return total

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            self._wake.clear()  # before the pass, so a nudge during it is not lost
            for step in (self.send_instant, self.send_digests):
                try:
                    await step()
                except Exception:  # one failing pass must not end delivery
                    log.exception("notifier %s failed", step.__name__)
            waiter = asyncio.ensure_future(self._wake.wait())
            stopper = asyncio.ensure_future(stop.wait())
            await asyncio.wait({waiter, stopper}, timeout=TICK, return_when=asyncio.FIRST_COMPLETED)
            for task in (waiter, stopper):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
