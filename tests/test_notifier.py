from datetime import datetime

import pytest

from conftest import load
from telegram_fake import make_bot
from tenderbot import db, texts
from tenderbot.config import Settings
from tenderbot.matcher import Filter
from tenderbot.models import parse_tender
from tenderbot.notifier import Notifier

NOW = datetime.fromisoformat("2026-10-01T15:00:00+03:00")  # 15:00 in Kyiv


@pytest.fixture
async def sessions(tmp_path):
    engine = db.make_engine(f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
    await db.init_db(engine)
    yield db.make_sessionmaker(engine)
    await engine.dispose()


@pytest.fixture(autouse=True)
def no_throttle(monkeypatch):
    monkeypatch.setattr("tenderbot.notifier.GLOBAL_GAP", 0)
    monkeypatch.setattr("tenderbot.notifier.CHAT_GAP", 0)


async def seed(sessions, user_id: int, names: list[str], *, mode=db.INSTANT, hour=9):
    async with sessions.begin() as s:
        fid = await db.add_filter(s, user_id, Filter())
        await db.set_mode(s, user_id, mode, hour)
        for name in names:
            payload = load(name)
            tender = parse_tender(payload)
            await db.save_tender(s, tender, payload)
            await db.add_match(s, user_id, fid, tender.id)


def notifier(sessions):
    bot, session = make_bot()
    return Notifier(bot, sessions, Settings(_env_file=None), clock=lambda: NOW), session


async def test_instant_cards_are_sent_once(sessions):
    await seed(sessions, 1, ["tender_aboveThreshold_active_tendering.json"])
    n, tg = notifier(sessions)
    assert await n.send_instant() == 1
    assert await n.send_instant() == 0
    [msg] = tg.sent("SendMessage")
    assert msg.chat_id == 1
    assert "Насоси та компресори" in msg.text
    button = msg.reply_markup.inline_keyboard[0][0]
    assert button.url == "https://prozorro.gov.ua/tender/UA-2026-10-01-007508-a"


async def test_blocked_user_is_paused(sessions):
    await seed(
        sessions,
        7,
        [
            "tender_aboveThreshold_active_tendering.json",
            "tender_priceQuotation_active_tendering.json",
        ],
    )
    n, tg = notifier(sessions)
    tg.forbidden_chats.add(7)
    assert await n.send_instant() == 0
    async with sessions() as s:
        assert (await db.get_user(s, 7)).paused
        assert await db.pending_matches(s, mode=db.INSTANT) == []  # paused users wait


async def test_digest_waits_for_its_hour(sessions):
    await seed(
        sessions, 1, ["tender_aboveThreshold_active_tendering.json"], mode=db.DIGEST, hour=18
    )
    n, tg = notifier(sessions)
    assert await n.send_instant() == 0
    assert await n.send_digests() == 0  # 15:00 < 18:00
    assert tg.calls == []


async def test_digest_is_sent_once_a_day(sessions):
    await seed(
        sessions,
        1,
        [
            "tender_aboveThreshold_active_tendering.json",
            "tender_priceQuotation_active_tendering.json",
        ],
        mode=db.DIGEST,
        hour=9,
    )
    n, tg = notifier(sessions)
    assert await n.send_digests() == 2
    assert await n.send_digests() == 0
    [msg] = tg.sent("SendMessage")
    assert "Дайджест Prozorro:</b> 2" in msg.text
    assert tg.sent("SendDocument") == []


async def test_big_digest_comes_with_a_workbook(sessions, monkeypatch):
    monkeypatch.setattr(texts, "DIGEST_LIMIT", 1)
    await seed(
        sessions,
        1,
        [
            "tender_aboveThreshold_active_tendering.json",
            "tender_priceQuotation_active_tendering.json",
        ],
        mode=db.DIGEST,
    )
    n, tg = notifier(sessions)
    assert await n.send_digest(1) == 2
    [doc] = tg.sent("SendDocument")
    assert doc.document.filename == "prozorro-2026-10-01.xlsx"
