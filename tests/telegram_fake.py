"""A Bot session that records API calls instead of talking to Telegram."""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import count
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import TelegramMethod
from aiogram.types import CallbackQuery, Chat, InaccessibleMessage, Message, Update, User

_ids = count(1)


class RecordingSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []
        self.forbidden_chats: set[int] = set()  # these users blocked the bot
        self.refusing_chats: set[int] = set()  # Telegram answers 400 for these

    async def make_request(self, bot: Bot, method: TelegramMethod[Any], timeout=None) -> Any:  # noqa: ASYNC109
        chat_id = getattr(method, "chat_id", None)
        if chat_id in self.forbidden_chats:
            raise TelegramForbiddenError(method=method, message="Forbidden: bot was blocked")
        if chat_id in self.refusing_chats:
            raise TelegramBadRequest(method=method, message="Bad Request: message is too long")
        self.calls.append(method)
        if method.__returning__ is Message or "Message" in str(method.__returning__):
            return Message(
                message_id=next(_ids),
                date=datetime.now(UTC),
                chat=Chat(id=chat_id or 0, type="private"),
                text=getattr(method, "text", None),
            )
        return True

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        raise NotImplementedError
        yield b""

    async def close(self) -> None:
        pass

    def sent(self, kind: str) -> list[TelegramMethod[Any]]:
        return [c for c in self.calls if type(c).__name__ == kind]


def make_bot() -> tuple[Bot, RecordingSession]:
    session = RecordingSession()
    return Bot("123456:TEST", session=session), session


USER = User(id=1, is_bot=False, first_name="Тест")
CHAT = Chat(id=1, type="private")
GROUP = Chat(id=-100, type="group")


def message_update(text: str, chat: Chat = CHAT) -> Update:
    n = next(_ids)
    msg = Message(message_id=n, date=datetime.now(UTC), chat=chat, from_user=USER, text=text)
    return Update(update_id=n, message=msg)


def callback_update(data: str, *, inaccessible: bool = False) -> Update:
    """A button press. `inaccessible` mimics Telegram dropping the original message."""
    n = next(_ids)
    if inaccessible:
        origin = InaccessibleMessage(chat=CHAT, message_id=n)
    else:
        origin = Message(message_id=n, date=datetime.now(UTC), chat=CHAT, text="…")
    query = CallbackQuery(id=str(n), from_user=USER, chat_instance="ci", data=data, message=origin)
    return Update(update_id=n, callback_query=query)
