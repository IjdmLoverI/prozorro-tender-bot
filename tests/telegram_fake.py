"""A Bot session that records API calls instead of talking to Telegram."""

from __future__ import annotations

from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import TelegramMethod
from aiogram.types import Chat

from tenderbot.demo.recording import (
    CHAT,
    USER,
    RecordingSession,
    callback_update,
    message_update,
)
from tenderbot.demo.recording import make_bot as make_recording_bot

__all__ = [
    "CHAT",
    "GROUP",
    "USER",
    "FakeSession",
    "callback_update",
    "make_bot",
    "message_update",
]

GROUP = Chat(id=-100, type="group")


class FakeSession(RecordingSession):
    def __init__(self) -> None:
        super().__init__()
        self.forbidden_chats: set[int] = set()  # these users blocked the bot
        self.refusing_chats: set[int] = set()  # Telegram answers 400 for these

    async def make_request(self, bot: Bot, method: TelegramMethod[Any], timeout=None) -> Any:  # noqa: ASYNC109
        chat_id = getattr(method, "chat_id", None)
        if chat_id in self.forbidden_chats:
            raise TelegramForbiddenError(method=method, message="Forbidden: bot was blocked")
        if chat_id in self.refusing_chats:
            raise TelegramBadRequest(method=method, message="Bad Request: message is too long")
        return await super().make_request(bot, method, timeout)


def make_bot() -> tuple[Bot, FakeSession]:
    session = FakeSession()
    return make_recording_bot(session)
