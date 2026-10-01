from datetime import UTC, date, datetime, timedelta

import pytest

from conftest import load
from tenderbot import db
from tenderbot.matcher import Filter
from tenderbot.models import parse_tender


@pytest.fixture
async def sessions(tmp_path):
    engine = db.make_engine(f"sqlite+aiosqlite:///{tmp_path / 'sub' / 'test.db'}")
    await db.init_db(engine)
    yield db.make_sessionmaker(engine)
    await engine.dispose()


async def test_sqlite_folder_is_created(tmp_path, sessions):
    assert (tmp_path / "sub" / "test.db").exists()


async def test_filters_roundtrip_and_ownership(sessions):
    f = Filter(keywords=("насос",), cpv_prefixes=("4212",), regions=("Львівська область",))
    async with sessions.begin() as s:
        fid = await db.add_filter(s, 1, f)
        await db.add_filter(s, 2, Filter(keywords=("принтер",)))
    async with sessions.begin() as s:
        rows = await db.list_filters(s, 1)
        assert [r.to_filter() for r in rows] == [f]
        assert not await db.delete_filter(s, 2, fid)  # someone else's filter
        assert await db.delete_filter(s, 1, fid)
        assert await db.list_filters(s, 1) == []


async def test_active_filters_skip_paused_users(sessions):
    async with sessions.begin() as s:
        await db.add_filter(s, 1, Filter(keywords=("a",)))
        await db.add_filter(s, 2, Filter(keywords=("b",)))
        await db.set_paused(s, 2, True)
    async with sessions() as s:
        assert [af.user_id for af in await db.active_filters(s)] == [1]


async def test_tenders_matches_and_pending(sessions):
    payload = load("tender_aboveThreshold_active_tendering.json")
    tender = parse_tender(payload)
    async with sessions.begin() as s:
        fid = await db.add_filter(s, 1, Filter())
        await db.save_tender(s, tender, payload)
        await db.save_tender(s, tender, payload)  # duplicates are ignored
        await db.add_match(s, 1, fid, tender.id)
        await db.add_match(s, 1, fid, tender.id)
    async with sessions.begin() as s:
        assert await db.known_tender_ids(s, [tender.id, "other"]) == {tender.id}
        pending = await db.pending_matches(s, mode=db.INSTANT)
        assert [(p.user_id, p.tender.tender_id) for p in pending] == [(1, tender.tender_id)]
        assert await db.pending_matches(s, mode=db.DIGEST) == []
        await db.mark_sent(s, [p.match_id for p in pending])
    async with sessions() as s:
        assert await db.pending_matches(s, mode=db.INSTANT) == []
        assert await db.count_matches(s, 1) == 1
        since = datetime.now(UTC) - timedelta(days=7)
        [(created, again)] = await db.matches_since(s, 1, since)
        assert again.title == tender.title
        assert created.tzinfo is not None


async def test_digest_due(sessions):
    today = date(2026, 10, 1)
    async with sessions.begin() as s:
        await db.set_mode(s, 1, db.DIGEST, hour=9)
        await db.set_mode(s, 2, db.DIGEST, hour=18)
        await db.get_user(s, 3)  # instant by default
    async with sessions.begin() as s:
        assert await db.users_due_for_digest(s, today, 8) == []
        assert await db.users_due_for_digest(s, today, 10) == [1]
        await db.mark_digest_done(s, 1, today)
    async with sessions() as s:
        assert await db.users_due_for_digest(s, today, 19) == [2]
        assert sorted(await db.users_due_for_digest(s, date(2026, 10, 2), 19)) == [1, 2]


async def test_offset(sessions):
    async with sessions.begin() as s:
        assert await db.get_offset(s) is None
        await db.set_offset(s, "a")
    async with sessions.begin() as s:
        await db.set_offset(s, "b")
    async with sessions() as s:
        assert await db.get_offset(s) == "b"
