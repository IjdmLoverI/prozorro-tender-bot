"""Telegram handlers. The menu goes first so its buttons work in the middle of the wizard."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import Message

from tenderbot import texts
from tenderbot.bot import menu, wizard


async def unknown(message: Message) -> None:
    await message.answer(texts.HELP)


def build_router() -> Router:
    """A fresh tree of routers: aiogram lets a router belong to one parent only."""
    root = Router(name="root")
    root.include_router(menu.make_router())
    root.include_router(wizard.make_router())
    fallback = Router(name="fallback")
    fallback.message.register(unknown, F.text)
    root.include_router(fallback)
    return root
