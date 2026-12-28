"""The dialogue end to end: updates in, recorded Bot API calls out."""

import asyncio
import contextlib
import sqlite3
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest

from conftest import load
from telegram_fake import callback_update, make_bot, message_update
from tenderbot import db, texts
from tenderbot.bot import keyboards as kb
from tenderbot.bot import wizard
from tenderbot.config import Settings
from tenderbot.main import build_dispatcher
from tenderbot.matcher import Filter
from tenderbot.models import parse_tender
from tenderbot.notifier import Notifier
from tenderbot.regions import REGIONS

# The recorded tenders were open on this day; their deadlines are later in October 2026.
NOW = datetime.fromisoformat("2026-10-01T15:00:00+03:00")


@asynccontextmanager
async def running(tmp_path, clock):
    engine = db.make_engine(f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
    await db.init_db(engine)
    sessions = db.make_sessionmaker(engine)
    bot, tg = make_bot()
    settings = Settings(_env_file=None, admin_chat_id=1)
    dp = build_dispatcher(sessions, settings, Notifier(bot, sessions, settings), clock)

    async def send(update):
        await dp.feed_update(bot, update)

    try:
        yield send, tg, sessions
    finally:
        await engine.dispose()


@pytest.fixture
async def env(tmp_path):
    async with running(tmp_path, lambda: NOW) as parts:
        yield parts


@pytest.fixture
async def env_after_deadline(tmp_path):
    async with running(tmp_path, lambda: NOW + timedelta(days=30)) as parts:
        yield parts


def texts_sent(tg) -> list[str]:
    return [c.text for c in tg.calls if type(c).__name__ in ("SendMessage", "EditMessageText")]


async def test_start_shows_menu(env):
    send, tg, _ = env
    await send(message_update("/start"))
    [msg] = tg.sent("SendMessage")
    assert "Prozorro" in msg.text
    labels = [b.text for row in msg.reply_markup.keyboard for b in row]
    assert texts.NEW_FILTER in labels
    assert texts.PAUSE in labels


async def test_wizard_creates_a_filter_and_counts_backlog(env):
    send, tg, sessions = env
    payload = load("tender_aboveThreshold_active_tendering.json")
    async with sessions.begin() as s:  # a tender the bot saw earlier and that is still open
        tender = parse_tender(payload)
        await db.save_tender(s, tender, payload)
        await s.execute(
            db.update(db.TenderRow).values(seen_at=datetime.now(UTC) - timedelta(hours=1))
        )

    await send(message_update(texts.NEW_FILTER))
    await send(message_update("насос, компресор"))
    await send(callback_update(kb.WizardCb(action="skip").pack()))  # minus-words
    await send(message_update("4212, абв"))  # one bad code: asked again
    assert "абв" in texts_sent(tg)[-1]
    await send(message_update("4212"))
    hmel = REGIONS.index("Хмельницька область")
    await send(callback_update(kb.RegionCb(action="toggle", index=hmel).pack()))
    await send(callback_update(kb.RegionCb(action="done").pack()))
    await send(message_update("100 тис - 1 млн"))
    assert "Перевірте фільтр" in texts_sent(tg)[-1]
    await send(callback_update(kb.WizardCb(action="save").pack()))

    assert "<b>1</b>" in texts_sent(tg)[-1]  # the stored pumps tender fits
    async with sessions() as s:
        [row] = await db.list_filters(s, 1)
        assert row.to_filter() == Filter(
            keywords=("насос", "компресор"),
            cpv_prefixes=("4212",),
            regions=("Хмельницька область",),
            min_amount=100_000,
            max_amount=1_000_000,
        )
        # Backlog is recorded as already delivered: no burst of cards.
        assert await db.pending_matches(s, mode=db.INSTANT) == []
        assert await db.count_matches(s, 1) == 1


async def save_pumps_filter(send, sessions):
    payload = load("tender_aboveThreshold_active_tendering.json")
    async with sessions.begin() as s:
        await db.save_tender(s, parse_tender(payload), payload)
    await send(message_update(texts.NEW_FILTER))
    await send(message_update("насос"))
    await send(callback_update(kb.WizardCb(action="skip").pack()))  # minus-words
    await send(callback_update(kb.WizardCb(action="skip").pack()))  # codes
    await send(callback_update(kb.RegionCb(action="all").pack()))
    await send(callback_update(kb.WizardCb(action="skip").pack()))  # budget
    await send(callback_update(kb.WizardCb(action="save").pack()))


async def test_backlog_counts_tenders_open_on_the_bots_clock(env):
    # The tender takes offers until 19 Oct 2026; on 1 Oct the new filter finds it.
    send, tg, _ = env
    await save_pumps_filter(send, env[2])
    assert "<b>1</b>" in texts_sent(tg)[-1]


async def test_backlog_skips_tenders_closed_on_the_bots_clock(env_after_deadline):
    # A month later the same tender is closed: there is nothing to count.
    send, tg, sessions = env_after_deadline
    await save_pumps_filter(send, sessions)
    assert texts_sent(tg)[-1] == texts.SAVED


async def test_matching_a_new_filter_blocks_nobody(env, monkeypatch, tmp_path):
    send, tg, sessions = env
    threads = []

    def matches_while_another_writes(tender, f, *, now):
        threads.append(threading.current_thread())
        with contextlib.closing(sqlite3.connect(tmp_path / "t.db", timeout=0)) as other:
            other.execute("UPDATE tenders SET seen_at = seen_at")
            other.commit()
        return True

    monkeypatch.setattr(wizard, "matches", matches_while_another_writes)
    await save_pumps_filter(send, sessions)
    assert "<b>1</b>" in texts_sent(tg)[-1]
    assert threads
    assert threading.main_thread() not in threads


async def test_a_tender_stored_during_matching_is_not_lost(env, monkeypatch):
    send, tg, sessions = env

    async def nothing_stored_yet(session, now):
        return {}

    monkeypatch.setattr(db, "open_payloads", nothing_stored_yet)
    await save_pumps_filter(send, sessions)
    assert "<b>1</b>" in texts_sent(tg)[-1]


async def test_a_failed_save_can_be_repeated_and_saves_once(env, monkeypatch):
    send, tg, sessions = env
    add_filter = db.add_filter

    async def locked(*args):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(db, "add_filter", locked)
    with pytest.raises(RuntimeError):
        await save_pumps_filter(send, sessions)
    monkeypatch.setattr(db, "add_filter", add_filter)

    save = callback_update(kb.WizardCb(action="save").pack())
    await asyncio.gather(send(save), send(save))
    assert "<b>1</b>" in texts_sent(tg)[-1]
    async with sessions() as s:
        assert len(await db.list_filters(s, 1)) == 1


async def test_wizard_needs_keywords_or_codes(env):
    send, tg, _ = env
    await send(message_update(texts.NEW_FILTER))
    await send(callback_update(kb.WizardCb(action="skip").pack()))
    await send(callback_update(kb.WizardCb(action="skip").pack()))
    await send(callback_update(kb.WizardCb(action="skip").pack()))
    sent = texts_sent(tg)
    assert texts.NEED_KEYWORDS_OR_CPV in sent
    assert sent[-1] == texts.ASK_KEYWORDS


async def test_menu_button_leaves_the_wizard(env):
    send, tg, _ = env
    await send(message_update(texts.NEW_FILTER))
    await send(message_update(texts.MY_FILTERS))  # not taken as keywords
    assert texts_sent(tg)[-1] == texts.NO_FILTERS


async def test_cancel(env):
    send, tg, sessions = env
    await send(message_update(texts.NEW_FILTER))
    await send(callback_update(kb.WizardCb(action="cancel").pack()))
    assert texts_sent(tg)[-1] == texts.CANCELLED
    async with sessions() as s:
        assert await db.list_filters(s, 1) == []


async def test_list_and_delete(env):
    send, tg, sessions = env
    async with sessions.begin() as s:
        fid = await db.add_filter(s, 1, Filter(keywords=("принтер",)))
    await send(message_update(texts.MY_FILTERS))
    msg = tg.sent("SendMessage")[-1]
    assert "принтер" in msg.text
    await send(callback_update(kb.FilterCb(action="delete", id=fid).pack()))
    assert texts_sent(tg)[-1] == texts.FILTER_DELETED
    async with sessions() as s:
        assert await db.list_filters(s, 1) == []


async def test_mode_digest_at_hour(env):
    send, tg, sessions = env
    await send(message_update(texts.MODE))
    await send(callback_update(kb.ModeCb(mode="digest").pack()))
    assert texts_sent(tg)[-1] == texts.ASK_HOUR
    await send(callback_update(kb.ModeCb(mode="digest", hour=18).pack()))
    assert "раз на день о 18:00" in texts_sent(tg)[-1]
    async with sessions() as s:
        user = await db.get_user(s, 1)
        assert (user.mode, user.digest_hour) == (db.DIGEST, 18)


async def test_pause_and_resume(env):
    send, tg, sessions = env
    await send(message_update(texts.PAUSE))
    msg = tg.sent("SendMessage")[-1]
    assert msg.text == texts.PAUSED
    assert msg.reply_markup.keyboard[-1][0].text == texts.RESUME
    await send(message_update(texts.RESUME))
    async with sessions() as s:
        assert not (await db.get_user(s, 1)).paused


async def test_export_without_matches(env):
    send, tg, _ = env
    await send(message_update(texts.EXPORT))
    assert texts_sent(tg)[-1] == texts.NO_MATCHES_FOR_EXPORT


async def test_export_sends_a_workbook(env):
    send, tg, sessions = env
    payload = load("tender_priceQuotation_active_tendering.json")
    async with sessions.begin() as s:
        fid = await db.add_filter(s, 1, Filter())
        tender = parse_tender(payload)
        await db.save_tender(s, tender, payload)
        await db.add_match(s, 1, fid, tender.id, sent=True)
    await send(message_update(texts.EXPORT))
    [doc] = tg.sent("SendDocument")
    assert doc.document.filename.endswith(".xlsx")
    assert doc.caption == texts.EXPORT_CAPTION.format(count=1)


async def test_digest_now_is_admin_only(env):
    send, tg, _ = env
    await send(message_update("/digest_now"))
    assert texts_sent(tg)[-1] == texts.DIGEST_EMPTY  # chat 1 is the admin in this test


async def test_unknown_text_gets_help(env):
    send, tg, _ = env
    await send(message_update("привіт"))
    assert texts_sent(tg)[-1] == texts.HELP
