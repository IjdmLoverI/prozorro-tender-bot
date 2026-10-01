"""Telegram handlers.

The bot works in private chats only. There the menu goes first, so its buttons work in the
middle of the wizard; anything left unhandled gets help, and a button that no longer belongs
to an active step (an old message, a restart) gets a short answer instead of a spinner.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from tenderbot import texts
from tenderbot.bot import menu, wizard


async def unknown(message: Message) -> None:
    await message.answer(texts.HELP)


async def stale_button(query: CallbackQuery) -> None:
    await query.answer(texts.STALE_BUTTON, show_alert=True)


async def private_only(message: Message) -> None:
    await message.answer(texts.PRIVATE_ONLY)


async def ignore(message: Message) -> None:
    return None


def build_router() -> Router:
    """A fresh tree of routers: aiogram lets a router belong to one parent only."""
    groups = Router(name="groups")
    groups.message.filter(F.chat.type != ChatType.PRIVATE)
    groups.message.register(private_only, CommandStart())
    groups.message.register(ignore)

    private = Router(name="private")
    private.include_router(menu.make_router())
    private.include_router(wizard.make_router())

    fallback = Router(name="fallback")
    fallback.message.register(unknown, F.text)
    fallback.callback_query.register(stale_button)

    root = Router(name="root")
    root.include_routers(groups, private, fallback)
    return root
