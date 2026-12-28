"""What a chat looked like, rebuilt from the Bot API calls the handlers made."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from aiogram.types import (
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
)

from tenderbot.demo.recording import RecordingSession


@dataclass
class Bubble:
    id: int
    text: str  # Telegram HTML, exactly as the bot sent it
    buttons: list[list[str]] = field(default_factory=list)  # inline buttons, by label
    callbacks: dict[str, str] = field(default_factory=dict)  # label -> callback data
    links: dict[str, str] = field(default_factory=dict)  # label -> url
    menu: list[list[str]] = field(default_factory=list)  # reply keyboard set by this message
    file: tuple[str, int] | None = None  # name and size of an attached document
    edited: bool = False


@dataclass(frozen=True)
class Note:
    text: str


@dataclass(frozen=True)
class Typed:
    text: str


@dataclass(frozen=True)
class Pressed:
    label: str


@dataclass(frozen=True)
class Sent:
    bubble: Bubble


@dataclass(frozen=True)
class Edited:
    bubble: Bubble


Event = Note | Typed | Pressed | Sent | Edited


class Transcript:
    """An ordered list of events. `absorb` turns new recorded calls into events."""

    def __init__(self, session: RecordingSession) -> None:
        self.events: list[Event] = []
        self.bubbles: dict[int, Bubble] = {}
        self._session = session
        self._seen = 0

    def add(self, event: Event) -> None:
        self.events.append(event)

    def latest_with_button(self, label: str) -> Bubble | None:
        for bubble in reversed(list(self.bubbles.values())):
            if label in bubble.callbacks:
                return bubble
        return None

    def absorb(self) -> None:
        calls, ids = self._session.calls, self._session.message_ids
        for method, message_id in zip(calls[self._seen :], ids[self._seen :], strict=True):
            self._apply(type(method).__name__, method, message_id)
        self._seen = len(calls)

    def _apply(self, kind: str, method, message_id: int | None) -> None:
        if kind in ("SendMessage", "SendDocument") and message_id is not None:
            bubble = Bubble(message_id, getattr(method, "text", None) or method.caption or "")
            if kind == "SendDocument":
                data = getattr(method.document, "data", b"")
                bubble.file = (method.document.filename or "file", len(data))
            _fill_markup(bubble, method.reply_markup)
            self.bubbles[message_id] = bubble
            self.add(Sent(replace(bubble)))  # a snapshot: later edits do not rewrite history
        elif kind in ("EditMessageText", "EditMessageReplyMarkup"):
            bubble = self.bubbles.get(method.message_id)
            if bubble is None:
                return
            bubble.buttons, bubble.callbacks, bubble.links = [], {}, {}
            _fill_markup(bubble, method.reply_markup)
            if kind == "EditMessageText":
                bubble.text = method.text
                bubble.edited = True
                self.add(Edited(replace(bubble)))


def _fill_markup(bubble: Bubble, markup) -> None:
    if isinstance(markup, InlineKeyboardMarkup):
        for row in markup.inline_keyboard:
            bubble.buttons.append([b.text for b in row])
            for b in row:
                if b.callback_data:
                    bubble.callbacks[b.text] = b.callback_data
                if b.url:
                    bubble.links[b.text] = b.url
    elif isinstance(markup, ReplyKeyboardMarkup):
        bubble.menu = [[b.text for b in row] for row in markup.keyboard]
