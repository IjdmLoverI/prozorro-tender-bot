from datetime import datetime
from zoneinfo import ZoneInfo

from tenderbot import texts
from tenderbot.matcher import Filter
from tenderbot.regions import KYIV_CITY

KYIV = ZoneInfo("Europe/Kyiv")


def test_money():
    assert texts.money(266666.66, "UAH", False) == "266 666,66 грн без ПДВ"
    assert texts.money(1000, "UAH", True) == "1 000,00 грн з ПДВ"
    assert texts.money(5, "EUR") == "5,00 EUR"
    assert texts.money(None, "UAH") == "сума не вказана"


def test_local_time_converts_zone():
    utc_noon = datetime.fromisoformat("2026-10-19T06:00:00+00:00")
    assert texts.local_time(utc_noon, KYIV) == "19.10.2026 09:00"
    assert texts.local_time(None, KYIV) == "—"


def test_card(pumps):
    card = texts.tender_card(pumps, KYIV)
    assert card.startswith("<b>Насоси та компресори</b>")
    assert "Хмельницька область" in card
    assert "266 666,66 грн без ПДВ" in card
    assert "до 19.10.2026 09:00" in card
    assert "42120000-6 Насоси та компресори" in card
    assert "<code>UA-2026-10-01-007508-a</code>" in card


def test_card_escapes_html(pumps):
    from dataclasses import replace

    card = texts.tender_card(replace(pumps, title="<b>x</b> & y", buyer='ТОВ "A&B"'), KYIV)
    assert "&lt;b&gt;x&lt;/b&gt; &amp; y" in card
    assert "&quot;A&amp;B&quot;" in card


def test_digest_lists_and_cuts(pumps, printers):
    short = texts.digest_text([pumps, printers], KYIV)
    assert "Дайджест Prozorro:</b> 2" in short
    assert f'href="{pumps.url}"' in short
    assert "і ще" not in short

    many = texts.digest_text([pumps] * 20, KYIV)
    assert many.count("<a href=") == texts.DIGEST_LIMIT
    assert "і ще 5" in many
    assert len(many) < 4096  # Telegram message limit


def test_filter_summary():
    text = texts.filter_summary(
        Filter(
            keywords=("ноутбук", "принтер"),
            minus_words=("ремонт",),
            cpv_prefixes=("302",),
            regions=("Львівська область", KYIV_CITY),
            min_amount=100_000,
        )
    )
    assert "ноутбук, принтер" in text
    assert "ДК021: 302" in text
    assert "ремонт" in text
    assert "Львівська, Київ (місто)" in text
    assert "100 000,00 грн — ∞" in text
    assert "уся Україна" in texts.filter_summary(Filter(keywords=("x",)))


def test_mode_label():
    assert texts.mode_label("instant", 9) == "одразу"
    assert texts.mode_label("digest", 18) == "раз на день о 18:00"
