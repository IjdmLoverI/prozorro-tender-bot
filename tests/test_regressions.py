"""Regression tests for problems found in code review, one per finding."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from io import BytesIO

import httpx
import pytest
from openpyxl import load_workbook

from telegram_fake import GROUP, callback_update, make_bot, message_update
from tenderbot import db, texts
from tenderbot import notifier as notifier_module
from tenderbot.bot import keyboards as kb
from tenderbot.config import Settings
from tenderbot.export import build_xlsx
from tenderbot.matcher import (
    Filter,
    cpv_prefix,
    matches,
    parse_budget,
    parse_list,
    phrase_matches,
    words,
)
from tenderbot.models import Item
from tenderbot.prozorro import FeedPage, ProzorroError
from test_bot import env, texts_sent  # noqa: F401 (fixture)
from test_notifier import NOW, notifier, seed, sessions  # noqa: F401 (fixtures)
from test_poller import PRINTERS, PUMPS, FakeClient, item, make_poller
from test_prozorro import feed_payload, make_client, row

# Matching and parsing.


def test_division_codes_keep_two_digits(pumps):
    assert cpv_prefix("30000000-9") == "30"
    assert cpv_prefix("50000000-5") == "50"
    assert cpv_prefix("30") == "30"
    pharma = replace(pumps, items=(Item("Ліки", "33600000-6", "Фармацевтична продукція"),))
    assert not matches(pharma, Filter(cpv_prefixes=("30",)))


@pytest.mark.parametrize("text", ["Закупівля 'ноутбуків'", "Закупівля ‘ноутбуків’", '"ноутбуків"'])
def test_quoted_words_still_match(text):
    assert phrase_matches("ноутбук", words(text))
    assert phrase_matches("'ноутбук'", words(text))
    assert "комп'ютер" in words("Комп’ютер")  # inner apostrophes stay


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("100-500 тис", (100_000, 500_000)),
        ("1-2 млн", (1_000_000, 2_000_000)),
        ("до 2 мільйонів", (None, 2_000_000)),
        ("1 мільйон", (1_000_000, None)),
        ("100.000", (100_000, None)),
        ("100000 500000", (100_000, 500_000)),
        ("1.5 млн", (1_500_000, None)),
        ("100000 - 1 млн", (100_000, 1_000_000)),
        ("500 тис - 2 млн", (500_000, 2_000_000)),
    ],
)
def test_budget_units_and_grouping(text, expected):
    assert parse_budget(text) == expected


def test_budget_ignores_other_currencies(pumps):
    in_euro = replace(pumps, currency="EUR", amount=100_000)
    assert not matches(in_euro, Filter(max_amount=1_000_000))
    assert matches(in_euro, Filter(keywords=("насос",)))  # no budget: currency is irrelevant


def test_lists_are_capped():
    many = ", ".join(f"слово{i}" for i in range(100))
    assert len(parse_list(many)) == 30
    assert len(parse_list("я" * 500)[0]) == 80


# API client.


async def test_html_with_200_is_retried_then_an_error():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, text="<html>maintenance</html>")

    client, _ = make_client(handler, retries=2)
    async with client:
        with pytest.raises(ProzorroError) as err:
            await client.feed("x")
    assert calls == 3
    assert err.value.retryable


async def test_404_is_not_retryable_and_missing_data_is_an_error():
    def handler(request):
        if request.url.path.endswith("/gone"):
            return httpx.Response(404)
        return httpx.Response(200, json={"nothing": 1})

    client, _ = make_client(handler)
    async with client:
        with pytest.raises(ProzorroError) as gone:
            await client.tender("gone")
        with pytest.raises(ProzorroError):
            await client.tender("empty")
    assert not gone.value.retryable


async def test_backfill_survives_one_out_of_order_row():
    now = datetime.fromisoformat("2026-10-01T12:00:00+03:00")
    stale = row(9, now - timedelta(days=1))  # a lagging dateModified on the first page
    pages = {
        None: feed_payload([row(0, now), stale, row(1, now - timedelta(minutes=5))], "b1", "fwd"),
        "b1": feed_payload([row(2, now - timedelta(hours=2))], "b2", "x"),
        "b2": feed_payload([row(3, now - timedelta(hours=9))], "b3", "x"),
    }

    def handler(request):
        return httpx.Response(200, json=pages[request.url.params.get("offset")])

    client, _ = make_client(handler)
    async with client:
        items, _ = await client.backfill(now - timedelta(hours=6))
    assert [i.id for i in items] == ["id2", "id1", "id0"]


# Poller.


class FlakyFeed(FakeClient):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.feed_calls = 0
        self.polled_again = asyncio.Event()

    async def feed(self, offset, *, descending=False, limit=1000):
        self.feed_calls += 1
        if self.feed_calls == 2:
            self.polled_again.set()
        if self.feed_calls == 1:
            raise ValueError("not json")
        return await super().feed(offset, descending=descending, limit=limit)


async def test_run_survives_unexpected_errors(sessions):  # noqa: F811
    client = FlakyFeed()
    poller = make_poller(client, sessions)
    poller.settings.poll_interval = 0.01
    async with sessions.begin() as s:
        await db.set_offset(s, "o")
    stop = asyncio.Event()
    task = asyncio.create_task(poller.run(stop))
    await asyncio.wait_for(client.polled_again.wait(), timeout=5)  # not a fixed sleep
    stop.set()
    await asyncio.wait_for(task, timeout=1)
    assert client.feed_calls >= 2  # kept polling after the first failure


class FailingTender(FakeClient):
    def __init__(self, *args, retryable=True, **kw):
        super().__init__(*args, **kw)
        self.retryable = retryable

    async def tender(self, tender_id):
        if tender_id == PUMPS:
            self.fetched.append(tender_id)
            raise ProzorroError("503", retryable=self.retryable)
        return await super().tender(tender_id)  # records the fetch itself


async def test_retryable_failure_holds_the_offset_then_gives_up(sessions):  # noqa: F811
    page = FeedPage([item(PUMPS), item(PRINTERS, method="priceQuotation")], "next", None)
    client = FailingTender({"o1": page})
    poller = make_poller(client, sessions)
    for _ in range(4):
        assert await poller.step("o1") == ("o1", 0)  # stays on the page
    async with sessions() as s:
        assert await db.get_offset(s) is None
        assert await db.known_tender_ids(s, [PRINTERS]) == {PRINTERS}  # the rest went through
    assert await poller.step("o1") == ("next", 2)  # fifth failure: given up
    assert client.fetched.count(PRINTERS) == 1


async def test_a_404_tender_does_not_hold_the_offset(sessions):  # noqa: F811
    page = FeedPage([item(PUMPS)], "next", None)
    poller = make_poller(FailingTender({"o1": page}, retryable=False), sessions)
    assert await poller.step("o1") == ("next", 1)


# Storage.


async def test_deleting_a_filter_drops_its_undelivered_matches(sessions):  # noqa: F811
    await seed(
        sessions,
        1,
        [
            "tender_aboveThreshold_active_tendering.json",
            "tender_priceQuotation_active_tendering.json",
        ],
    )
    async with sessions.begin() as s:
        [pending_first, *_] = await db.pending_matches(s, mode=db.INSTANT)
        await db.mark_sent(s, [pending_first.match_id])
        [f] = await db.list_filters(s, 1)
        assert await db.delete_filter(s, 1, f.id)
    async with sessions() as s:
        assert await db.pending_matches(s, mode=db.INSTANT) == []
        rows = (await s.execute(db.select(db.Match.filter_id))).scalars().all()
        assert rows == [None]  # the delivered one stays, unlinked (foreign keys are on)


# Delivery.


async def test_one_refused_message_does_not_block_others(sessions):  # noqa: F811
    await seed(sessions, 5, ["tender_aboveThreshold_active_tendering.json"])
    await seed(sessions, 6, ["tender_priceQuotation_active_tendering.json"])
    n, tg = notifier(sessions)
    tg.refusing_chats.add(5)
    assert await n.send_instant() == 1
    assert [m.chat_id for m in tg.sent("SendMessage")] == [6]
    async with sessions() as s:
        assert await db.pending_matches(s, mode=db.INSTANT) == []  # the refused one is dropped


async def test_closed_tenders_are_not_sent(sessions):  # noqa: F811
    await seed(sessions, 1, ["tender_priceQuotation_active_tendering.json"])
    bot, tg = make_bot()
    late = notifier_module.Notifier(
        bot,
        sessions,
        Settings(_env_file=None),
        clock=lambda: NOW + timedelta(days=30),
    )
    assert await late.send_instant() == 0
    assert tg.calls == []
    async with sessions() as s:
        assert await db.pending_matches(s, mode=db.INSTANT) == []


async def test_a_burst_goes_out_as_one_summary(sessions, monkeypatch):  # noqa: F811
    monkeypatch.setattr(notifier_module, "INSTANT_BURST", 1)
    await seed(
        sessions,
        1,
        [
            "tender_aboveThreshold_active_tendering.json",
            "tender_priceQuotation_active_tendering.json",
        ],
    )
    n, tg = notifier(sessions)
    assert await n.send_instant() == 2
    [msg] = tg.sent("SendMessage")
    assert "Нові тендери за вашими фільтрами:</b> 2" in msg.text


async def test_failed_workbook_does_not_resend_the_digest(sessions, monkeypatch):  # noqa: F811
    monkeypatch.setattr(texts, "DIGEST_LIMIT", 1)

    def broken(*args, **kwargs):
        raise ValueError("bad character")

    monkeypatch.setattr(notifier_module, "build_xlsx", broken)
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
    assert await n.send_digests() == 2
    assert await n.send_digests() == 0
    assert len(tg.sent("SendMessage")) == 1


def test_control_characters_do_not_break_the_workbook(pumps):
    from zoneinfo import ZoneInfo

    dirty = replace(pumps, title="Насос\x02 \x0bглибинний", buyer="КП\x1f")
    data = build_xlsx([(NOW, dirty)], ZoneInfo("Europe/Kyiv"))
    ws = load_workbook(BytesIO(data)).active
    assert ws.cell(row=2, column=3).value == "Насос глибинний"


def test_card_stays_under_the_telegram_limit(pumps):
    from zoneinfo import ZoneInfo

    huge = replace(pumps, title="Т" * 10_000, buyer="&" * 5_000)
    assert len(texts.tender_card(huge, ZoneInfo("Europe/Kyiv"))) < 4096


def test_summary_stays_under_the_telegram_limit():
    f = Filter(
        keywords=tuple("<" * 80 for _ in range(30)), minus_words=tuple("&" * 80 for _ in range(30))
    )
    assert len(texts.filter_summary(f)) < 4096


# Bot dialogue.


async def test_stale_button_is_answered(env):  # noqa: F811
    send, tg, _ = env
    await send(callback_update(kb.WizardCb(action="save").pack()))  # no wizard running
    [answer] = tg.sent("AnswerCallbackQuery")
    assert answer.text == texts.STALE_BUTTON


async def test_rejected_codes_are_escaped(env):  # noqa: F811
    send, tg, _ = env
    await send(message_update(texts.NEW_FILTER))
    await send(message_update("насос"))
    await send(callback_update(kb.WizardCb(action="skip").pack()))
    await send(message_update("<b>302"))
    assert "&lt;b&gt;302" in texts_sent(tg)[-1]


async def test_save_works_when_the_old_message_is_gone(env):  # noqa: F811
    send, tg, sessions_ = env
    await send(message_update(texts.NEW_FILTER))
    await send(message_update("насос"))
    for _ in range(2):  # minus-words, codes
        await send(callback_update(kb.WizardCb(action="skip").pack(), inaccessible=True))
    await send(callback_update(kb.RegionCb(action="all").pack(), inaccessible=True))
    await send(callback_update(kb.WizardCb(action="skip").pack(), inaccessible=True))  # budget
    await send(callback_update(kb.WizardCb(action="save").pack(), inaccessible=True))
    assert texts_sent(tg)[-1] == texts.SAVED
    async with sessions_() as s:
        assert len(await db.list_filters(s, 1)) == 1


async def test_groups_get_a_pointer_to_private_chat(env):  # noqa: F811
    send, tg, _ = env
    await send(message_update("/start", chat=GROUP))
    await send(message_update(texts.NEW_FILTER, chat=GROUP))
    assert texts_sent(tg) == [texts.PRIVATE_ONLY]


async def test_text_at_a_button_step_points_to_the_buttons(env):  # noqa: F811
    send, tg, _ = env
    await send(message_update(texts.NEW_FILTER))
    await send(message_update("насос"))
    await send(callback_update(kb.WizardCb(action="skip").pack()))
    await send(callback_update(kb.WizardCb(action="skip").pack()))
    await send(message_update("Львів"))  # regions are chosen with buttons
    assert texts_sent(tg)[-1] == texts.USE_BUTTONS
