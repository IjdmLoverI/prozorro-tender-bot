"""Everything the bot says, in Ukrainian, and how it formats tenders and filters."""

from __future__ import annotations

from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from tenderbot.matcher import Filter
from tenderbot.models import Tender
from tenderbot.regions import canonical_region, short_name

# Main menu buttons.
NEW_FILTER = "➕ Новий фільтр"
MY_FILTERS = "📋 Мої фільтри"
MODE = "⚙️ Режим"
EXPORT = "📊 Excel"
PAUSE = "⏸ Пауза"
RESUME = "▶️ Відновити"

SKIP = "Пропустити"
CANCEL = "Скасувати"
SAVE = "✅ Зберегти"
ALL_UKRAINE = "🇺🇦 Уся Україна"
DONE = "Готово"
OPEN_ON_PROZORRO = "Відкрити на Prozorro"

DIGEST_LIMIT = 15

START = (
    "Привіт! Я стежу за новими тендерами на <b>Prozorro</b> і надсилаю ті, що підходять "
    "під ваші фільтри.\n\n"
    "Фільтр — це ключові слова або коди ДК021, плюс за бажанням області й бюджет. "
    "Приходять лише закупівлі, які ще приймають пропозиції.\n\n"
    f"Почніть з кнопки «{NEW_FILTER}»."
)
HELP = (
    "<b>Як це працює</b>\n"
    "• Кожні кілька хвилин я читаю стрічку змін Prozorro.\n"
    "• Нова відкрита закупівля, що підходить під фільтр, приходить вам одразу "
    "або в щоденному дайджесті — див. «⚙️ Режим».\n"
    "• Ключові слова шукаються в назві, позиціях і описі коду ДК021; "
    "«ноутбук» знайде й «ноутбуків».\n"
    "• Ключові слова та коди ДК021 — альтернативи: досить збігу з будь-чим.\n"
    "• «📊 Excel» — усі збіги за 7 днів одним файлом.\n\n"
    "/start — меню, /help — ця довідка."
)

ASK_KEYWORDS = (
    "Крок 1/5. <b>Ключові слова</b> через кому.\n"
    "Наприклад: <i>ноутбук, комп'ютер, принтер</i>\n"
    "Фраза з кількох слів спрацює, коли в тендері є всі її слова.\n\n"
    "Якщо шукаєте лише за кодом ДК021 — натисніть «Пропустити»."
)
ASK_MINUS = (
    "Крок 2/5. <b>Мінус-слова</b> через кому — тендери з ними я пропущу.\n"
    "Наприклад: <i>ремонт, б/в</i>"
)
ASK_CPV = (
    "Крок 3/5. <b>Коди ДК021</b> через кому, повністю або початком.\n"
    "Наприклад: <i>30230000-0</i> або <i>302</i> (уся комп'ютерна техніка)."
)
ASK_REGIONS = "Крок 4/5. <b>Області</b>. Позначте потрібні або оберіть «Уся Україна»."
ASK_BUDGET = (
    "Крок 5/5. <b>Бюджет</b> закупівлі в гривнях.\n"
    "Наприклад: <i>100000-500000</i>, <i>від 50 тис</i>, <i>до 1 млн</i>."
)
NEED_KEYWORDS_OR_CPV = "Потрібні ключові слова або хоча б один код ДК021. Почнімо спочатку."
BAD_CPV = "Не розібрав коди: {bad}. Код ДК021 — це цифри, наприклад 30230000-0 або 302."
BAD_BUDGET = "Не розібрав бюджет. Приклади: 100000-500000, від 50 тис, до 1 млн."
CANCELLED = "Скасовано."
SAVED = "Фільтр збережено. Нові тендери за ним прийдуть, щойно з'являться на Prozorro."
SAVED_WITH_BACKLOG = (
    "Фільтр збережено. Серед уже відомих мені відкритих тендерів під нього підходить: "
    "<b>{count}</b>. Їх можна забрати одним файлом — «📊 Excel». Нові приходитимуть самі."
)
NO_FILTERS = f"Фільтрів ще немає. Створіть перший — «{NEW_FILTER}»."
FILTER_DELETED = "Фільтр видалено."
PAUSED = f"Пауза: сповіщення не надходять, фільтри збережено. «{RESUME}» — щоб продовжити."
RESUMED = "Сповіщення знову увімкнено."
MODE_NOW = "Зараз: <b>{mode}</b>. Як надсилати тендери?"
MODE_INSTANT = "одразу"
MODE_DIGEST = "раз на день о {hour}:00"
ASK_HOUR = "О котрій надсилати дайджест (київський час)?"
MODE_SET = "Готово: тендери приходитимуть <b>{mode}</b>."
NO_MATCHES_FOR_EXPORT = "За останні 7 днів збігів ще немає."
EXPORT_CAPTION = "Збіги за 7 днів: {count}."
DIGEST_EMPTY = "Нових тендерів за вашими фільтрами поки немає."
NOT_ADMIN = "Ця команда лише для власника бота."
STALE_BUTTON = f"Ця кнопка вже неактивна. Почніть знову з «{NEW_FILTER}» або /start."
SEND_TEXT = "Надішліть, будь ласка, текстом."
USE_BUTTONS = "Скористайтеся кнопками під повідомленням вище."
PRIVATE_ONLY = "Я працюю лише в особистому чаті — напишіть мені напряму."


def money(amount: float | None, currency: str | None, vat: bool | None = None) -> str:
    if amount is None:
        return "сума не вказана"
    whole, frac = f"{amount:,.2f}".split(".")
    text = f"{whole.replace(',', ' ')},{frac}"
    unit = "грн" if currency in (None, "UAH") else currency
    vat_note = {True: " з ПДВ", False: " без ПДВ"}.get(vat, "")
    return f"{text} {unit}{vat_note}"


def local_time(value: datetime | None, zone: ZoneInfo) -> str:
    return value.astimezone(zone).strftime("%d.%m.%Y %H:%M") if value else "—"


def _regions_text(tender: Tender) -> str:
    region = canonical_region(tender.buyer_region) or tender.buyer_region
    return region or ", ".join(sorted(tender.regions)) or "—"


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _html(raw: str, limit: int) -> str:
    """Escape for Telegram HTML, then cut to `limit` characters without splitting an entity.

    Escaping can grow text fivefold ("&" -> "&amp;"), so the limit applies afterwards.
    """
    text = escape(raw)
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    amp = cut.rfind("&")
    if amp != -1 and ";" not in cut[amp:]:
        cut = cut[:amp]
    return cut.rstrip() + "…"


def tender_card(tender: Tender, zone: ZoneInfo) -> str:
    """At most about 2 000 characters whatever the API sends: Telegram's limit is 4 096."""
    lines = [
        f"<b>{_html(tender.title, 1200)}</b>",
        "",
        f"🏛 {_html(tender.buyer, 400)}",
        f"📍 {_html(_regions_text(tender), 100)}",
        f"💰 {money(tender.amount, tender.currency, tender.vat_included)}",
        f"⏳ пропозиції до {local_time(tender.end_date, zone)}",
    ]
    cpv = tender.main_cpv
    if cpv:
        code = _html(cpv.cpv_id or "", 20)
        lines.append(f"🏷 {code} {_html(cpv.cpv_description or '', 200)}".rstrip())
    lines.append(f"🆔 <code>{_html(tender.tender_id, 40)}</code>")
    return "\n".join(lines)


def digest_text(tenders: list[Tender], zone: ZoneInfo, *, digest: bool = True) -> str:
    shown = tenders[:DIGEST_LIMIT]
    head = "Дайджест Prozorro:" if digest else "Нові тендери за вашими фільтрами:"
    lines = [f"<b>{head}</b> {len(tenders)}", ""]
    for n, t in enumerate(shown, 1):
        lines.append(
            f'{n}. <a href="{escape(t.url)}">{_html(t.title, 150)}</a>\n'
            f"    {money(t.amount, t.currency)} · до {local_time(t.end_date, zone)}"
        )
    rest = len(tenders) - len(shown)
    if rest > 0:
        lines.append(f"\n…і ще {rest} — у файлі нижче.")
    return "\n".join(lines)


def filter_summary(f: Filter) -> str:
    """Bounded to well under a Telegram message even for long keyword lists."""
    parts = []
    if f.keywords:
        parts.append("🔎 " + _html(", ".join(f.keywords), 1200))
    if f.cpv_prefixes:
        parts.append("🏷 ДК021: " + _html(", ".join(f.cpv_prefixes), 400))
    if f.minus_words:
        parts.append("🚫 " + _html(", ".join(f.minus_words), 1200))
    parts.append("📍 " + (", ".join(short_name(r) for r in f.regions) or "уся Україна"))
    if f.min_amount is not None or f.max_amount is not None:
        low = money(f.min_amount, "UAH") if f.min_amount is not None else "0"
        high = money(f.max_amount, "UAH") if f.max_amount is not None else "∞"
        parts.append(f"💰 {low} — {high}")
    return "\n".join(parts)


def mode_label(mode: str, hour: int) -> str:
    return MODE_INSTANT if mode == "instant" else MODE_DIGEST.format(hour=hour)
