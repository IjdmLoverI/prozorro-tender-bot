"""The no-token demo: it plays the real dialogue, and its page is safe to serve."""

import asyncio
import http.client
import threading

import pytest

from tenderbot.demo import render, run_demo, to_html, to_text
from tenderbot.demo.server import make_server
from tenderbot.demo.transcript import Edited, Note, Pressed, Sent, Typed


@pytest.fixture(scope="module")
def transcript():
    return asyncio.run(run_demo())


def bubbles(transcript):
    return [e.bubble for e in transcript.events if isinstance(e, Sent)]


def test_backlog_counts_the_two_stored_tenders_that_fit(transcript):
    # Pumps and the alignment stand fit; the insurance tender does not.
    [saved] = [b for b in bubbles(transcript) if b.text.startswith("Фільтр збережено")]
    assert "<b>2</b>" in saved.text


def test_new_tender_arrives_as_a_card_with_a_link(transcript):
    # The printers tender is in the feed only after the filter exists: poller -> matcher ->
    # notifier. With the real date every recorded tender would be closed and nothing would
    # come, so this also proves the demo runs on the recording's clock.
    [card] = [b for b in bubbles(transcript) if "НУШ" in b.text]
    assert list(card.links) == ["Відкрити на Prozorro"]
    assert card.links["Відкрити на Prozorro"].startswith("https://prozorro.gov.ua/tender/")


def test_export_and_digest_choice_are_in_the_transcript(transcript):
    [doc] = [b for b in bubbles(transcript) if b.file]
    assert doc.file[0] == "prozorro-2026-10-01.xlsx"
    assert doc.file[1] > 1000
    assert any(isinstance(e, Edited) and "18:00" in e.bubble.text for e in transcript.events)


def test_events_cover_every_kind(transcript):
    # `press` raises when a button is not on screen, so a changed dialogue breaks the demo.
    kinds = {type(e) for e in transcript.events}
    assert {Note, Typed, Pressed, Sent, Edited} <= kinds


def test_terminal_text_is_plain(transcript):
    text = to_text(transcript)
    assert "<b>" not in text
    assert "you  > /start" in text
    assert "[ Відкрити на Prozorro ]" in text


async def test_demo_leaves_one_throwaway_file(tmp_path):
    await run_demo(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["demo.db"]


def test_html_keeps_telegram_formatting_and_drops_the_rest():
    html = render.safe_html(
        '<b>ok</b> <a href="javascript:alert(1)">x</a> <a href="https://prozorro.gov.ua">y</a>'
        "<script>alert(1)</script>&lt;img src=x&gt;"
    )
    assert "<b>ok</b>" in html
    assert "javascript" not in html
    assert '<a href="https://prozorro.gov.ua"' in html
    assert "<script>" not in html
    assert "&lt;img src=x&gt;" in html


def test_page_is_one_self_contained_document(transcript):
    page = to_html(transcript)
    assert page.startswith("<!doctype html>")
    assert "<script" not in page
    assert 'name="viewport"' in page


def test_server_answers_page_health_and_404():
    server = make_server("<html>demo</html>", "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)

    def get(path):
        conn.request("GET", path)
        response = conn.getresponse()
        return response, response.read()

    try:
        response, body = get("/")
        assert (response.status, body) == (200, b"<html>demo</html>")
        assert "default-src 'none'" in response.getheader("Content-Security-Policy")
        assert get("/healthz")[0].status == 200
        assert get("/?x=1")[0].status == 200
        assert get("/nope")[0].status == 404
        conn.request("POST", "/", body=b"x")
        post = conn.getresponse()
        post.read()
        assert post.status == 501  # read-only: there is no way to send anything in
    finally:
        conn.close()
        server.shutdown()
        server.server_close()
