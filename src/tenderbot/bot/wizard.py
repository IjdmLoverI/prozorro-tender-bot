"""The five-step "new filter" dialogue."""

from __future__ import annotations

from datetime import UTC, datetime
from html import escape

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tenderbot import db, texts
from tenderbot.bot import keyboards as kb
from tenderbot.bot.common import edit_or_send, set_markup
from tenderbot.matcher import Filter, matches, parse_budget, parse_cpv, parse_list
from tenderbot.notifier import Notifier
from tenderbot.regions import REGIONS


class NewFilter(StatesGroup):
    keywords = State()
    minus = State()
    cpv = State()
    regions = State()
    budget = State()
    confirm = State()


def draft_filter(data: dict) -> Filter:
    return Filter(
        keywords=tuple(data.get("keywords", ())),
        minus_words=tuple(data.get("minus", ())),
        cpv_prefixes=tuple(data.get("cpv", ())),
        regions=tuple(data.get("regions", ())),
        min_amount=data.get("min_amount"),
        max_amount=data.get("max_amount"),
    )


async def begin(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(NewFilter.keywords)
    await message.answer(texts.ASK_KEYWORDS, reply_markup=kb.skip_cancel())


async def cancel(query: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await query.answer()
    await edit_or_send(query, bot, texts.CANCELLED)


# Each step's question goes out as a new message to the user's chat.


async def ask_minus(bot: Bot, chat_id: int, state: FSMContext):
    await state.set_state(NewFilter.minus)
    await bot.send_message(chat_id, texts.ASK_MINUS, reply_markup=kb.skip_cancel())


async def ask_cpv(bot: Bot, chat_id: int, state: FSMContext):
    await state.set_state(NewFilter.cpv)
    await bot.send_message(chat_id, texts.ASK_CPV, reply_markup=kb.skip_cancel())


async def ask_regions_or_restart(bot: Bot, chat_id: int, state: FSMContext):
    data = await state.get_data()
    if not data.get("keywords") and not data.get("cpv"):
        await state.set_data({})
        await state.set_state(NewFilter.keywords)
        await bot.send_message(chat_id, texts.NEED_KEYWORDS_OR_CPV)
        await bot.send_message(chat_id, texts.ASK_KEYWORDS, reply_markup=kb.skip_cancel())
        return
    await state.update_data(regions=[])
    await state.set_state(NewFilter.regions)
    await bot.send_message(chat_id, texts.ASK_REGIONS, reply_markup=kb.regions([]))


async def ask_budget(bot: Bot, chat_id: int, state: FSMContext):
    await state.set_state(NewFilter.budget)
    await bot.send_message(chat_id, texts.ASK_BUDGET, reply_markup=kb.skip_cancel())


async def ask_confirm(bot: Bot, chat_id: int, state: FSMContext):
    await state.set_state(NewFilter.confirm)
    summary = texts.filter_summary(draft_filter(await state.get_data()))
    await bot.send_message(
        chat_id, f"<b>Перевірте фільтр</b>\n{summary}", reply_markup=kb.save_cancel()
    )


# Step 1: keywords. Step 2: minus-words.


async def got_keywords(message: Message, state: FSMContext, bot: Bot):
    await state.update_data(keywords=list(parse_list(message.text)))
    await ask_minus(bot, message.chat.id, state)


async def skip_keywords(query: CallbackQuery, state: FSMContext, bot: Bot):
    await query.answer()
    await set_markup(query, None)
    await state.update_data(keywords=[])
    await ask_minus(bot, query.from_user.id, state)


async def got_minus(message: Message, state: FSMContext, bot: Bot):
    await state.update_data(minus=list(parse_list(message.text)))
    await ask_cpv(bot, message.chat.id, state)


async def skip_minus(query: CallbackQuery, state: FSMContext, bot: Bot):
    await query.answer()
    await set_markup(query, None)
    await ask_cpv(bot, query.from_user.id, state)


# Step 3: ДК021 codes.


async def got_cpv(message: Message, state: FSMContext, bot: Bot):
    good, bad = parse_cpv(message.text)
    if bad or not good:
        rejected = ", ".join(bad) or message.text[:80]
        await message.answer(
            texts.BAD_CPV.format(bad=escape(rejected)), reply_markup=kb.skip_cancel()
        )
        return
    await state.update_data(cpv=list(good))
    await ask_regions_or_restart(bot, message.chat.id, state)


async def skip_cpv(query: CallbackQuery, state: FSMContext, bot: Bot):
    await query.answer()
    await set_markup(query, None)
    await ask_regions_or_restart(bot, query.from_user.id, state)


# Step 4: regions.


async def regions(query: CallbackQuery, callback_data: kb.RegionCb, state: FSMContext, bot: Bot):
    await query.answer()
    data = await state.get_data()
    chosen: list[str] = data.get("regions", [])
    if callback_data.action == "toggle":
        if 0 <= callback_data.index < len(REGIONS):
            region = REGIONS[callback_data.index]
            chosen = [r for r in chosen if r != region] if region in chosen else [*chosen, region]
            await state.update_data(regions=chosen)
            await set_markup(query, kb.regions(chosen))
        return
    if callback_data.action == "all":
        await state.update_data(regions=[])
    await set_markup(query, None)
    await ask_budget(bot, query.from_user.id, state)


# Step 5: budget, then confirmation.


async def got_budget(message: Message, state: FSMContext, bot: Bot):
    try:
        low, high = parse_budget(message.text)
    except ValueError:
        await message.answer(texts.BAD_BUDGET, reply_markup=kb.skip_cancel())
        return
    await state.update_data(min_amount=low, max_amount=high)
    await ask_confirm(bot, message.chat.id, state)


async def skip_budget(query: CallbackQuery, state: FSMContext, bot: Bot):
    await query.answer()
    await set_markup(query, None)
    await ask_confirm(bot, query.from_user.id, state)


async def save(
    query: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    sessions: async_sessionmaker[AsyncSession],
    notifier: Notifier,
):
    await query.answer()
    f = draft_filter(await state.get_data())
    chat_id = query.from_user.id
    now = datetime.now(UTC)
    async with sessions.begin() as session:
        filter_id = await db.add_filter(session, chat_id, f)
        # Tenders already known and still open: record them without a flood of cards.
        backlog = 0
        for tender in await db.open_tenders(session, now):
            if matches(tender, f, now=now) and await db.add_match(
                session, chat_id, filter_id, tender.id, sent=True
            ):
                backlog += 1
    # Saved: only now is it safe to forget the dialogue and touch the old message.
    await state.clear()
    await set_markup(query, None)
    text = texts.SAVED_WITH_BACKLOG.format(count=backlog) if backlog else texts.SAVED
    await bot.send_message(chat_id, text)
    notifier.nudge()


async def use_buttons(message: Message):
    await message.answer(texts.USE_BUTTONS)


async def send_text(message: Message):
    await message.answer(texts.SEND_TEXT)


def make_router() -> Router:
    router = Router(name="wizard")
    skip = kb.WizardCb.filter(F.action == "skip")
    router.message.register(begin, F.text == texts.NEW_FILTER)
    router.callback_query.register(cancel, kb.WizardCb.filter(F.action == "cancel"))
    router.message.register(got_keywords, NewFilter.keywords, F.text)
    router.callback_query.register(skip_keywords, NewFilter.keywords, skip)
    router.message.register(got_minus, NewFilter.minus, F.text)
    router.callback_query.register(skip_minus, NewFilter.minus, skip)
    router.message.register(got_cpv, NewFilter.cpv, F.text)
    router.callback_query.register(skip_cpv, NewFilter.cpv, skip)
    router.callback_query.register(regions, NewFilter.regions, kb.RegionCb.filter())
    router.message.register(got_budget, NewFilter.budget, F.text)
    router.callback_query.register(skip_budget, NewFilter.budget, skip)
    router.callback_query.register(save, NewFilter.confirm, kb.WizardCb.filter(F.action == "save"))
    router.message.register(use_buttons, StateFilter(NewFilter.regions, NewFilter.confirm))
    router.message.register(send_text, StateFilter(NewFilter))
    return router
