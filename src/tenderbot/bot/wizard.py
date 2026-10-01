"""The five-step "new filter" dialogue."""

from __future__ import annotations

from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tenderbot import db, texts
from tenderbot.bot import keyboards as kb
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


async def cancel(query: CallbackQuery, state: FSMContext):
    await state.clear()
    await query.message.edit_text(texts.CANCELLED)
    await query.answer()


# Step 1: keywords.


async def ask_minus(message: Message, state: FSMContext):
    await state.set_state(NewFilter.minus)
    await message.answer(texts.ASK_MINUS, reply_markup=kb.skip_cancel())


async def got_keywords(message: Message, state: FSMContext):
    await state.update_data(keywords=list(parse_list(message.text)))
    await ask_minus(message, state)


async def skip_keywords(query: CallbackQuery, state: FSMContext):
    await state.update_data(keywords=[])
    await query.answer()
    await ask_minus(query.message, state)


# Step 2: minus-words.


async def ask_cpv(message: Message, state: FSMContext):
    await state.set_state(NewFilter.cpv)
    await message.answer(texts.ASK_CPV, reply_markup=kb.skip_cancel())


async def got_minus(message: Message, state: FSMContext):
    await state.update_data(minus=list(parse_list(message.text)))
    await ask_cpv(message, state)


async def skip_minus(query: CallbackQuery, state: FSMContext):
    await query.answer()
    await ask_cpv(query.message, state)


# Step 3: ДК021 codes.


async def after_cpv(message: Message, state: FSMContext):
    data = await state.get_data()
    if not data.get("keywords") and not data.get("cpv"):
        await message.answer(texts.NEED_KEYWORDS_OR_CPV)
        await state.set_data({})
        await state.set_state(NewFilter.keywords)
        await message.answer(texts.ASK_KEYWORDS, reply_markup=kb.skip_cancel())
        return
    await state.set_state(NewFilter.regions)
    await state.update_data(regions=[])
    await message.answer(texts.ASK_REGIONS, reply_markup=kb.regions([]))


async def got_cpv(message: Message, state: FSMContext):
    good, bad = parse_cpv(message.text)
    if bad or not good:
        await message.answer(
            texts.BAD_CPV.format(bad=", ".join(bad) or message.text),
            reply_markup=kb.skip_cancel(),
        )
        return
    await state.update_data(cpv=list(good))
    await after_cpv(message, state)


async def skip_cpv(query: CallbackQuery, state: FSMContext):
    await query.answer()
    await after_cpv(query.message, state)


# Step 4: regions.


async def regions(query: CallbackQuery, callback_data: kb.RegionCb, state: FSMContext):
    data = await state.get_data()
    chosen: list[str] = data.get("regions", [])
    if callback_data.action == "toggle" and 0 <= callback_data.index < len(REGIONS):
        region = REGIONS[callback_data.index]
        chosen = [r for r in chosen if r != region] if region in chosen else [*chosen, region]
        await state.update_data(regions=chosen)
        await query.message.edit_reply_markup(reply_markup=kb.regions(chosen))
        await query.answer()
        return
    if callback_data.action == "all":
        await state.update_data(regions=[])
    await query.answer()
    await query.message.edit_reply_markup(reply_markup=None)
    await state.set_state(NewFilter.budget)
    await query.message.answer(texts.ASK_BUDGET, reply_markup=kb.skip_cancel())


# Step 5: budget, then confirmation.


async def ask_confirm(message: Message, state: FSMContext):
    await state.set_state(NewFilter.confirm)
    summary = texts.filter_summary(draft_filter(await state.get_data()))
    await message.answer(f"<b>Перевірте фільтр</b>\n{summary}", reply_markup=kb.save_cancel())


async def got_budget(message: Message, state: FSMContext):
    try:
        low, high = parse_budget(message.text)
    except ValueError:
        await message.answer(texts.BAD_BUDGET, reply_markup=kb.skip_cancel())
        return
    await state.update_data(min_amount=low, max_amount=high)
    await ask_confirm(message, state)


async def skip_budget(query: CallbackQuery, state: FSMContext):
    await query.answer()
    await ask_confirm(query.message, state)


async def save(
    query: CallbackQuery,
    state: FSMContext,
    sessions: async_sessionmaker[AsyncSession],
    notifier: Notifier,
):
    f = draft_filter(await state.get_data())
    await state.clear()
    await query.message.edit_reply_markup(reply_markup=None)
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
    await query.answer()
    text = texts.SAVED_WITH_BACKLOG.format(count=backlog) if backlog else texts.SAVED
    await query.message.answer(text)
    notifier.nudge()


async def not_text(message: Message):
    await message.answer("Надішліть, будь ласка, текстом або скористайтеся кнопками.")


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
    router.message.register(not_text, StateFilter(NewFilter))
    return router
