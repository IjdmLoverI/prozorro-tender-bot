import asyncio
from datetime import datetime, timedelta

import pytest

from conftest import RECORDED, load
from tenderbot import db
from tenderbot.config import Settings
from tenderbot.matcher import Filter
from tenderbot.poller import Poller
from tenderbot.prozorro import FeedItem, FeedPage, ProzorroError

NOW = datetime.fromisoformat("2026-10-01T15:00:00+03:00")
TENDERS = {load(p.name)["id"]: load(p.name) for p in RECORDED.glob("tender_*.json")}
PUMPS = load("tender_aboveThreshold_active_tendering.json")["id"]
PRINTERS = load("tender_priceQuotation_active_tendering.json")["id"]


def item(tender_id: str, status="active.tendering", method="aboveThreshold") -> FeedItem:
    return FeedItem(tender_id, NOW, status, method)


class FakeClient:
    def __init__(self, pages: dict[str, FeedPage] | None = None, backfill_items=()):
        self.pages = pages or {}
        self.backfill_items = list(backfill_items)
        self.fetched: list[str] = []
        self.backfills = 0
        self.failing: set[str] = set()

    async def feed(self, offset, *, descending=False, limit=1000):
        return self.pages.get(offset, FeedPage([], offset, None))

    async def tender(self, tender_id):
        self.fetched.append(tender_id)
        if tender_id in self.failing:
            raise ProzorroError("boom")
        return TENDERS[tender_id]

    async def backfill(self, since, *, limit=1000):
        self.backfills += 1
        return self.backfill_items, "start"


@pytest.fixture
async def sessions(tmp_path):
    engine = db.make_engine(f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
    await db.init_db(engine)
    yield db.make_sessionmaker(engine)
    await engine.dispose()


def make_poller(client, sessions, **kw):
    return Poller(client, sessions, Settings(_env_file=None), clock=lambda: NOW, **kw)


async def add_filters(sessions):
    async with sessions.begin() as s:
        await db.add_filter(s, 1, Filter(keywords=("насос",)))
        await db.add_filter(s, 1, Filter(cpv_prefixes=("4212",)))  # same tender, second filter
        await db.add_filter(s, 2, Filter(cpv_prefixes=("302",)))


async def test_backfill_on_first_start_then_offset_is_kept(sessions):
    await add_filters(sessions)
    client = FakeClient(backfill_items=[item(PUMPS), item(PRINTERS, method="priceQuotation")])
    poller = make_poller(client, sessions)

    assert await poller.ensure_offset() == "start"
    assert await poller.ensure_offset() == "start"  # second call reads the saved one
    assert client.backfills == 1

    async with sessions() as s:
        pending = await db.pending_matches(s, mode=db.INSTANT)
    got = sorted((p.user_id, p.tender.id) for p in pending)
    assert got == [(1, PUMPS), (2, PRINTERS)]  # one match per user even with two filters


async def test_step_filters_statuses_and_types(sessions):
    await add_filters(sessions)
    page = FeedPage(
        [
            item(PUMPS, status="active.awarded"),  # no longer takes offers
            item(PRINTERS, method="reporting"),  # not a competitive procedure
            item(PUMPS),
            item(PUMPS),  # same tender twice in one page
        ],
        "next",
        None,
    )
    client = FakeClient({"o1": page})
    poller = make_poller(client, sessions)

    assert await poller.step("o1") == ("next", 4)
    assert client.fetched == [PUMPS]
    async with sessions() as s:
        assert await db.get_offset(s) == "next"


async def test_known_tenders_are_not_fetched_again(sessions):
    await add_filters(sessions)
    client = FakeClient()
    poller = make_poller(client, sessions)
    assert (await poller.process([item(PUMPS)])).matches == 1
    assert (await poller.process([item(PUMPS)])).matches == 0  # a restart, same page
    assert client.fetched == [PUMPS]


async def test_empty_page_keeps_offset(sessions):
    poller = make_poller(FakeClient(), sessions)
    assert await poller.step("same") == ("same", 0)


async def test_a_failing_tender_does_not_block_the_rest(sessions):
    await add_filters(sessions)
    client = FakeClient()
    client.failing = {PUMPS}
    poller = make_poller(client, sessions)
    outcome = await poller.process([item(PUMPS), item(PRINTERS, method="priceQuotation")])
    assert outcome.matches == 1


async def test_tender_past_its_deadline_is_not_matched(sessions):
    await add_filters(sessions)
    late = Poller(
        FakeClient(),
        sessions,
        Settings(_env_file=None),
        clock=lambda: NOW + timedelta(days=60),
    )
    assert (await late.process([item(PUMPS)])).matches == 0


async def test_on_match_is_called(sessions):
    await add_filters(sessions)
    calls = []
    poller = make_poller(FakeClient(), sessions, on_match=lambda: calls.append(1))
    await poller.process([item(PUMPS)])
    assert calls == [1]


async def test_old_ended_tenders_are_deleted_once_a_day(sessions):
    now = NOW

    async def store(tender_id, *, seen, ended):
        async with sessions.begin() as s:
            await s.execute(
                db.TenderRow.__table__.insert().values(
                    id=tender_id,
                    tender_id=tender_id,
                    seen_at=now - timedelta(days=seen),
                    end_date=now - timedelta(days=ended),
                    payload={},
                )
            )
            filter_id = await db.add_filter(s, 1, Filter(keywords=("насос",)))
            await db.add_match(s, 1, filter_id, tender_id)

    async def stored():
        async with sessions() as s:
            return (
                set(await s.scalars(db.select(db.TenderRow.id))),
                set(await s.scalars(db.select(db.Match.tender_id))),
            )

    await store("old", seen=31, ended=5)
    await store("still open", seen=31, ended=-1)
    await store("recent", seen=29, ended=5)
    poller = Poller(FakeClient(), sessions, Settings(_env_file=None), clock=lambda: now)
    await poller.clean_up()
    assert await stored() == ({"still open", "recent"},) * 2

    await store("old", seen=31, ended=5)
    now += timedelta(hours=23)
    await poller.clean_up()
    assert "old" in (await stored())[0]
    now += timedelta(hours=1)
    await poller.clean_up()
    assert "old" not in (await stored())[0]


async def test_run_stops_on_event(sessions):
    poller = make_poller(FakeClient(), sessions)
    poller.settings.poll_interval = 0.01
    stop = asyncio.Event()
    task = asyncio.create_task(poller.run(stop))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=1)
