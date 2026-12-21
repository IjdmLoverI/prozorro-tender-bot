"""A Bot session that records API calls instead of talking to Telegram.

The demo and the tests both run the real handlers against it, so what they print or assert
is what the bot would have sent.
"""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import count
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.types import CallbackQuery, Chat, InaccessibleMessage, Message, Update, User

_ids = count(1)

USER = User(id=1, is_bot=False, first_name="Demo")
CHAT = Chat(id=1, type="private")


class RecordingSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []
        # The id Telegram would have given to what each call sent, or None.
        self.message_ids: list[int | None] = []

    async def make_request(self, bot: Bot, method: TelegramMethod[Any], timeout=None) -> Any:  # noqa: ASYNC109
        chat_id = getattr(method, "chat_id", None)
        self.calls.append(method)
        if method.__returning__ is Message or "Message" in str(method.__returning__):
            message = Message(
                message_id=next(_ids),
                date=datetime.now(UTC),
                chat=Chat(id=chat_id or 0, type="private"),
                text=getattr(method, "text", None),
            )
            self.message_ids.append(message.message_id)
            return message
        self.message_ids.append(None)
        return True

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        raise NotImplementedError
        yield b""

    async def close(self) -> None:
        pass

    def sent(self, kind: str) -> list[TelegramMethod[Any]]:
        return [c for c in self.calls if type(c).__name__ == kind]


def make_bot(session: RecordingSession | None = None) -> tuple[Bot, RecordingSession]:
    session = session or RecordingSession()
    return Bot("123456:TEST", session=session), session


def message_update(text: str, chat: Chat = CHAT) -> Update:
    n = next(_ids)
    msg = Message(message_id=n, date=datetime.now(UTC), chat=chat, from_user=USER, text=text)
    return Update(update_id=n, message=msg)


def callback_update(
    data: str, *, message_id: int | None = None, inaccessible: bool = False
) -> Update:
    """A button press on the bot's message `message_id`.

    `inaccessible` mimics Telegram dropping the original message.
    """
    n = next(_ids)
    origin_id = message_id or n
    if inaccessible:
        origin = InaccessibleMessage(chat=CHAT, message_id=origin_id)
    else:
        origin = Message(message_id=origin_id, date=datetime.now(UTC), chat=CHAT, text="…")
    query = CallbackQuery(
        id=str(n), from_user=USER, chat_instance="demo", data=data, message=origin
    )
    return Update(update_id=n, callback_query=query)
