"""Reply and inline keyboards, and the callback data they carry."""

from __future__ import annotations

from collections.abc import Iterable

from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from tenderbot import texts
from tenderbot.regions import REGIONS, short_name

DIGEST_HOURS = (7, 8, 9, 12, 15, 18, 21)


class WizardCb(CallbackData, prefix="wz"):
    action: str  # skip | cancel | save


class RegionCb(CallbackData, prefix="rg"):
    action: str  # toggle | all | done
    index: int = -1


class FilterCb(CallbackData, prefix="fl"):
    action: str  # delete
    id: int


class ModeCb(CallbackData, prefix="md"):
    mode: str  # instant | digest
    hour: int = -1


def main_menu(paused: bool) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=texts.NEW_FILTER), KeyboardButton(text=texts.MY_FILTERS)],
            [KeyboardButton(text=texts.MODE), KeyboardButton(text=texts.EXPORT)],
            [KeyboardButton(text=texts.RESUME if paused else texts.PAUSE)],
        ],
        resize_keyboard=True,
    )


def _button(text: str, data: CallbackData) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data.pack())


def skip_cancel(skip: bool = True) -> InlineKeyboardMarkup:
    row = [_button(texts.SKIP, WizardCb(action="skip"))] if skip else []
    row.append(_button(texts.CANCEL, WizardCb(action="cancel")))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def save_cancel() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(texts.SAVE, WizardCb(action="save")),
                _button(texts.CANCEL, WizardCb(action="cancel")),
            ]
        ]
    )


def regions(selected: Iterable[str]) -> InlineKeyboardMarkup:
    chosen = set(selected)
    buttons = [
        _button(("✅ " if r in chosen else "") + short_name(r), RegionCb(action="toggle", index=i))
        for i, r in enumerate(REGIONS)
    ]
    rows = [buttons[i : i + 3] for i in range(0, len(buttons), 3)]
    rows.append(
        [
            _button(texts.ALL_UKRAINE, RegionCb(action="all")),
            _button(f"{texts.DONE} ({len(chosen)})", RegionCb(action="done")),
        ]
    )
    rows.append([_button(texts.CANCEL, WizardCb(action="cancel"))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def delete_filter(filter_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button("🗑 Видалити", FilterCb(action="delete", id=filter_id))]]
    )


def modes() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("⚡ Одразу", ModeCb(mode="instant")),
                _button("🗓 Раз на день", ModeCb(mode="digest")),
            ]
        ]
    )


def hours() -> InlineKeyboardMarkup:
    buttons = [_button(f"{h}:00", ModeCb(mode="digest", hour=h)) for h in DIGEST_HOURS]
    return InlineKeyboardMarkup(inline_keyboard=[buttons[:4], buttons[4:]])
