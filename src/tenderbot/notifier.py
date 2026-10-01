"""Deliver matches: instantly, one card per tender, or once a day as a digest."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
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

    async def _deliver(self, chat_id: int, send: Callable[[], object]) -> bool:
        """Run one Bot call with rate limits. False when the user blocked the bot."""
        while True:
            await self._throttle(chat_id)
            try:
                await send()
                return True
            except TelegramRetryAfter as exc:
                log.warning("flood control, waiting %ss", exc.retry_after)
                await asyncio.sleep(exc.retry_after)
            except TelegramForbiddenError:
                log.info("chat %s blocked the bot, pausing it", chat_id)
                async with self.sessions.begin() as session:
                    await db.set_paused(session, chat_id, True)
                return False

    async def send_instant(self) -> int:
        async with self.sessions() as session:
            pending = await db.pending_matches(session, mode=db.INSTANT)
        sent = 0
        blocked: set[int] = set()
        for p in pending:
            if p.user_id in blocked:
                continue
            delivered = await self._deliver(
                p.user_id,
                lambda p=p: self.bot.send_message(
                    p.user_id,
                    texts.tender_card(p.tender, self.settings.zone),
                    reply_markup=open_button(p.tender),
                ),
            )
            if not delivered:
                blocked.add(p.user_id)  # its other matches wait for an unpause
                continue
            async with self.sessions.begin() as session:
                await db.mark_sent(session, [p.match_id])
            sent += 1
        return sent

    async def send_digest(self, chat_id: int) -> int:
        """Send one user's pending digest now. Returns how many tenders it carried."""
        async with self.sessions() as session:
            pending = await db.pending_matches(session, mode=db.DIGEST, user_id=chat_id)
        if not pending:
            return 0
        tenders = [p.tender for p in pending]
        zone = self.settings.zone
        ok = await self._deliver(
            chat_id, lambda: self.bot.send_message(chat_id, texts.digest_text(tenders, zone))
        )
        if ok and len(tenders) > texts.DIGEST_LIMIT:
            now = self.clock()
            data = build_xlsx([(now, t) for t in tenders], zone)
            name = f"prozorro-{now.astimezone(zone):%Y-%m-%d}.xlsx"
            await self._deliver(
                chat_id,
                lambda: self.bot.send_document(chat_id, BufferedInputFile(data, filename=name)),
            )
        async with self.sessions.begin() as session:
            await db.mark_sent(session, [p.match_id for p in pending])
        return len(tenders)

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
            try:
                await self.send_instant()
                await self.send_digests()
            except Exception:  # one bad send must not end the delivery loop
                log.exception("notifier pass failed")
            self._wake.clear()
            waiter = asyncio.ensure_future(self._wake.wait())
            stopper = asyncio.ensure_future(stop.wait())
            await asyncio.wait({waiter, stopper}, timeout=TICK, return_when=asyncio.FIRST_COMPLETED)
            for task in (waiter, stopper):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
