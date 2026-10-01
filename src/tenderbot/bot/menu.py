"""Start, help, the main-menu buttons other than the filter wizard, and service commands."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tenderbot import db, texts
from tenderbot.bot import keyboards as kb
from tenderbot.bot.common import edit_or_send
from tenderbot.config import Settings
from tenderbot.export import build_xlsx
from tenderbot.notifier import Notifier

log = logging.getLogger(__name__)


async def show_menu(message: Message, sessions: async_sessionmaker[AsyncSession], text: str):
    async with sessions.begin() as session:
        user = await db.get_user(session, message.chat.id)
        paused = user.paused
    await message.answer(text, reply_markup=kb.main_menu(paused))


async def start(message: Message, state: FSMContext, sessions: async_sessionmaker[AsyncSession]):
    await state.clear()
    log.info("/start from chat %s", message.chat.id)  # handy for setting ADMIN_CHAT_ID
    await show_menu(message, sessions, texts.START)


async def help_(message: Message):
    await message.answer(texts.HELP)


async def my_filters(
    message: Message, state: FSMContext, sessions: async_sessionmaker[AsyncSession]
):
    await state.clear()
    async with sessions() as session:
        rows = await db.list_filters(session, message.chat.id)
    if not rows:
        await message.answer(texts.NO_FILTERS)
        return
    for n, row in enumerate(rows, 1):
        await message.answer(
            f"<b>Фільтр {n}</b>\n{texts.filter_summary(row.to_filter())}",
            reply_markup=kb.delete_filter(row.id),
        )


async def delete_filter(
    query: CallbackQuery,
    callback_data: kb.FilterCb,
    bot: Bot,
    sessions: async_sessionmaker[AsyncSession],
):
    await query.answer()
    async with sessions.begin() as session:
        await db.delete_filter(session, query.from_user.id, callback_data.id)
    await edit_or_send(query, bot, texts.FILTER_DELETED)


async def mode(message: Message, state: FSMContext, sessions: async_sessionmaker[AsyncSession]):
    await state.clear()
    async with sessions.begin() as session:
        user = await db.get_user(session, message.chat.id)
        label = texts.mode_label(user.mode, user.digest_hour)
    await message.answer(texts.MODE_NOW.format(mode=label), reply_markup=kb.modes())


async def set_mode(
    query: CallbackQuery,
    callback_data: kb.ModeCb,
    bot: Bot,
    sessions: async_sessionmaker[AsyncSession],
    notifier: Notifier,
):
    await query.answer()
    if callback_data.mode == db.DIGEST and callback_data.hour < 0:
        await edit_or_send(query, bot, texts.ASK_HOUR, reply_markup=kb.hours())
        return
    if callback_data.mode not in (db.INSTANT, db.DIGEST):
        return
    hour = callback_data.hour if 0 <= callback_data.hour <= 23 else None
    async with sessions.begin() as session:
        await db.set_mode(session, query.from_user.id, callback_data.mode, hour)
        user = await db.get_user(session, query.from_user.id)
        label = texts.mode_label(user.mode, user.digest_hour)
    await edit_or_send(query, bot, texts.MODE_SET.format(mode=label))
    notifier.nudge()  # a digest backlog becomes one summary in instant mode


async def export(
    message: Message,
    state: FSMContext,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
):
    await state.clear()
    now = datetime.now(UTC)
    async with sessions() as session:
        rows = await db.matches_since(session, message.chat.id, now - timedelta(days=7))
    if not rows:
        await message.answer(texts.NO_MATCHES_FOR_EXPORT)
        return
    name = f"prozorro-{now.astimezone(settings.zone):%Y-%m-%d}.xlsx"
    await message.answer_document(
        BufferedInputFile(build_xlsx(rows, settings.zone), filename=name),
        caption=texts.EXPORT_CAPTION.format(count=len(rows)),
    )


async def pause(message: Message, state: FSMContext, sessions: async_sessionmaker[AsyncSession]):
    await state.clear()
    paused = message.text == texts.PAUSE
    async with sessions.begin() as session:
        await db.set_paused(session, message.chat.id, paused)
    await message.answer(
        texts.PAUSED if paused else texts.RESUMED, reply_markup=kb.main_menu(paused)
    )


async def digest_now(message: Message, settings: Settings, notifier: Notifier):
    if settings.admin_chat_id is None or message.chat.id != settings.admin_chat_id:
        await message.answer(texts.NOT_ADMIN)
        return
    if not await notifier.send_digest(message.chat.id):
        await message.answer(texts.DIGEST_EMPTY)


def make_router() -> Router:
    router = Router(name="menu")
    router.message.register(start, CommandStart())
    router.message.register(help_, Command("help"))
    router.message.register(digest_now, Command("digest_now"))
    router.message.register(my_filters, F.text == texts.MY_FILTERS)
    router.message.register(mode, F.text == texts.MODE)
    router.message.register(export, F.text == texts.EXPORT)
    router.message.register(pause, F.text.in_({texts.PAUSE, texts.RESUME}))
    router.callback_query.register(delete_filter, kb.FilterCb.filter(F.action == "delete"))
    router.callback_query.register(set_mode, kb.ModeCb.filter())
    return router
