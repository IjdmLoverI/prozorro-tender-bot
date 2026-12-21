"""The scripted demo: a user builds a filter and gets a tender, with no token and no network.

Nothing here reimplements the bot. The script feeds Telegram updates to the same dispatcher
`main` builds, the same poller reads a feed (recorded, not live), and the same notifier
sends the cards. Only the two ends are replaced: the ProZorro client answers from files and
the Bot session records instead of calling Telegram.
"""

from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path

from aiogram import Bot, Dispatcher
from sqlalchemy import func, select

from tenderbot import db
from tenderbot.config import Settings
from tenderbot.demo.client import RecordedClient, load_recorded
from tenderbot.demo.recording import callback_update, make_bot, message_update
from tenderbot.demo.transcript import Note, Pressed, Transcript, Typed
from tenderbot.main import build_dispatcher
from tenderbot.notifier import Notifier
from tenderbot.poller import Poller

# The day the tenders were recorded. Their deadlines are in October 2026, so the demo runs
# its clock there; with the real date every one of them would count as closed.
DEMO_NOW = datetime.fromisoformat("2026-10-01T15:00:00+03:00")

PUMPS = "tender_aboveThreshold_active_tendering.json"
INSURANCE = "tender_belowThreshold_active_enquiries.json"
STAND = "tender_belowThreshold_active_tendering.json"
PRINTERS = "tender_priceQuotation_active_tendering.json"


class Demo:
    def __init__(self, dispatcher: Dispatcher, bot: Bot, transcript: Transcript) -> None:
        self.dispatcher = dispatcher
        self.bot = bot
        self.transcript = transcript

    async def say(self, text: str) -> None:
        """The user types `text` (or taps a menu button, which sends its label)."""
        self.transcript.add(Typed(text))
        await self.dispatcher.feed_update(self.bot, message_update(text))
        self.transcript.absorb()

    async def press(self, label: str) -> None:
        """The user taps the inline button `label` on the latest message that has it."""
        bubble = self.transcript.latest_with_button(label)
        if bubble is None:
            raise LookupError(f"no button {label!r} on screen")
        self.transcript.add(Pressed(label))
        update = callback_update(bubble.callbacks[label], message_id=bubble.id)
        await self.dispatcher.feed_update(self.bot, update)
        self.transcript.absorb()

    def note(self, text: str) -> None:
        self.transcript.add(Note(text))


async def run_demo(workdir: Path | None = None) -> Transcript:
    """Play the scenario once and return what the chat looked like."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = workdir or Path(tmp)
        engine = db.make_engine(f"sqlite+aiosqlite:///{folder / 'demo.db'}")
        try:
            return await _play(engine)
        finally:
            await engine.dispose()


async def _play(engine) -> Transcript:
    await db.init_db(engine)
    sessions = db.make_sessionmaker(engine)
    bot, session = make_bot()
    transcript = Transcript(session)
    clock = lambda: DEMO_NOW  # noqa: E731
    settings = Settings(_env_file=None, tz="Europe/Kyiv", bot_token="123456:DEMO")
    notifier = Notifier(bot, sessions, settings, clock=clock)
    demo = Demo(build_dispatcher(sessions, settings, notifier, clock), bot, transcript)

    recorded = {name: load_recorded(name) for name in (PUMPS, INSURANCE, STAND, PRINTERS)}
    tenders = {data["id"]: data for data in recorded.values()}
    ids = {name: data["id"] for name, data in recorded.items()}
    client = RecordedClient(
        tenders,
        backfill_ids=[ids[PUMPS], ids[INSURANCE], ids[STAND]],
        pages={"p0": [ids[PRINTERS]]},
    )
    poller = Poller(client, sessions, settings, clock=clock, on_match=notifier.nudge)

    # 1. Start-up: the poller backfills the feed and stores what still takes offers.
    offset = await poller.ensure_offset()
    async with sessions() as s:
        stored = await s.scalar(select(func.count()).select_from(db.TenderRow))
    demo.note(
        f"The bot starts and reads the Prozorro feed. This demo uses {stored} tenders recorded "
        "on 1 Oct 2026; the live bot reads the real feed the same way."
    )

    # 2. A new user builds a filter in the five-step dialogue.
    await demo.say("/start")
    await demo.say("➕ Новий фільтр")
    demo.note("Step 1: keywords. Words match by their beginning, so «насос» also finds «насоси».")
    await demo.say("насос, стенд")
    await demo.press("Пропустити")
    demo.note(
        "Step 3: ДК021 codes. A short prefix covers a whole group: 302 is computer equipment."
    )
    await demo.say("302")
    await demo.press("🇺🇦 Уся Україна")
    await demo.say("до 1 млн")
    await demo.press("✅ Зберегти")
    demo.note("Tenders already in the database are counted, not sent one by one.")
    await demo.say("📊 Excel")

    # 3. A new tender arrives in the feed: poller, matcher and notifier do the rest.
    demo.note("A new tender appears in the feed. The poller stores it and matches it.")
    await poller.step(offset)
    await notifier.send_instant()
    transcript.absorb()
    demo.note("Tenders that match no filter, like the insurance one, are stored but never sent.")

    # 4. Settings.
    await demo.say("📋 Мої фільтри")
    await demo.say("⚙️ Режим")
    await demo.press("🗓 Раз на день")
    await demo.press("18:00")
    return transcript
