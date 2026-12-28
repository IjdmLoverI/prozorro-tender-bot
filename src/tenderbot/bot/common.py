"""Small helpers that keep callback handlers safe.

Telegram may hand back a callback whose message is no longer accessible (too old, deleted),
and an edit can fail ("message is not modified"). Neither may break the dialogue.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from datetime import datetime

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

# Handlers that look at the time take `clock` from the dispatcher; the demo sets it to the
# day its recorded tenders were taken, when their deadlines were still ahead.
Clock = Callable[[], datetime]


async def edit_or_send(
    query: CallbackQuery,
    bot: Bot,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Replace the callback's message with `text`, or post it anew when that is impossible."""
    if isinstance(query.message, Message):
        with suppress(TelegramBadRequest):
            await query.message.edit_text(text, reply_markup=reply_markup)
            return
    await bot.send_message(query.from_user.id, text, reply_markup=reply_markup)


async def set_markup(query: CallbackQuery, markup: InlineKeyboardMarkup | None) -> None:
    if isinstance(query.message, Message):
        with suppress(TelegramBadRequest):
            await query.message.edit_reply_markup(reply_markup=markup)
