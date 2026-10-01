from datetime import datetime, timedelta

import httpx
import pytest

from conftest import load
from tenderbot.prozorro import FEED_FIELDS, ProzorroClient, ProzorroError, parse_feed


def make_client(handler, **kw) -> tuple[ProzorroClient, list[float]]:
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    client = ProzorroClient(
        "https://api.test/api/2.5",
        transport=httpx.MockTransport(handler),
        sleep=fake_sleep,
        **kw,
    )
    return client, slept


def feed_payload(rows, next_offset="n1", prev_offset="p1"):
    return {
        "data": rows,
        "next_page": {"offset": next_offset},
        "prev_page": {"offset": prev_offset},
    }


def row(i: int, when: datetime) -> dict:
    return {
        "id": f"id{i}",
        "dateModified": when.isoformat(),
        "status": "active.tendering",
        "procurementMethodType": "aboveThreshold",
    }


def test_parse_recorded_feed_page():
    page = parse_feed(load("feed_page.json"))
    assert len(page.items) == 20
    assert page.next_offset and page.prev_offset
    assert page.items[0].date_modified >= page.items[-1].date_modified  # recorded descending


async def test_feed_sends_offset_fields_and_parses():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.url.params)
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(200, json=load("feed_page.json"))

    client, _ = make_client(handler)
    async with client:
        page = await client.feed("abc", limit=50)
    assert seen["offset"] == "abc"
    assert seen["limit"] == "50"
    assert seen["opt_fields"] == FEED_FIELDS
    assert "descending" not in seen
    assert seen["ua"].startswith("prozorro-tender-bot/")
    assert len(page.items) == 20


async def test_retries_429_honouring_retry_after():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json={"data": {"id": "t1"}})

    client, slept = make_client(handler, backoff=0.5)
    async with client:
        assert await client.tender("t1") == {"id": "t1"}
    assert calls == 3
    assert slept == [7.0, 7.0]


async def test_transport_errors_are_retried_then_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    client, slept = make_client(handler, retries=2, backoff=1)
    async with client:
        with pytest.raises(ProzorroError):
            await client.tender("t1")
    assert slept == [1, 2]


async def test_404_is_not_retried():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404, json={"status": "error"})

    client, slept = make_client(handler)
    async with client:
        with pytest.raises(ProzorroError, match="404"):
            await client.tender("missing")
    assert calls == 1
    assert slept == []


async def test_backfill_stops_at_since_and_returns_forward_offset():
    now = datetime.fromisoformat("2026-10-01T12:00:00+03:00")
    newest = [row(i, now - timedelta(minutes=i)) for i in range(3)]  # 12:00, 11:59, 11:58
    older = [row(i, now - timedelta(hours=1, minutes=i)) for i in range(3, 6)]  # ~11:00

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["descending"] == "1"
        if "offset" not in request.url.params:
            return httpx.Response(200, json=feed_payload(newest, "back1", "forward0"))
        assert request.url.params["offset"] == "back1"
        return httpx.Response(200, json=feed_payload(older, "back2", "ignored"))

    client, _ = make_client(handler)
    async with client:
        items, forward = await client.backfill(now - timedelta(minutes=30))
    assert forward == "forward0"
    assert [i.id for i in items] == ["id2", "id1", "id0"]  # oldest first, older page cut off


async def test_backfill_walks_several_pages():
    now = datetime.fromisoformat("2026-10-01T12:00:00+03:00")
    pages = {
        None: feed_payload([row(0, now), row(1, now - timedelta(minutes=10))], "b1", "fwd"),
        "b1": feed_payload([row(2, now - timedelta(minutes=20))], "b2", "x"),
        "b2": feed_payload([row(3, now - timedelta(hours=2))], "b3", "x"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pages[request.url.params.get("offset")])

    client, _ = make_client(handler)
    async with client:
        items, forward = await client.backfill(now - timedelta(hours=1))
    assert [i.id for i in items] == ["id2", "id1", "id0"]
    assert forward == "fwd"
