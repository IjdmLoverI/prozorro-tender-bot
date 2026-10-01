"""Entry point: the feed poller, the notifier and the Telegram bot in one event loop."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from tenderbot import db
from tenderbot.bot import build_router
from tenderbot.config import Settings, get_settings
from tenderbot.notifier import Notifier
from tenderbot.poller import Poller
from tenderbot.prozorro import ProzorroClient

log = logging.getLogger("tenderbot")

COMMANDS = [
    BotCommand(command="start", description="Меню"),
    BotCommand(command="help", description="Як це працює"),
]


async def main(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    token = settings.bot_token.get_secret_value()
    if not token:
        raise SystemExit("BOT_TOKEN is not set: copy .env.example to .env and fill it in")

    engine = db.make_engine(settings.database_url)
    await db.init_db(engine)
    sessions = db.make_sessionmaker(engine)

    bot = Bot(
        token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )
    notifier = Notifier(bot, sessions, settings)
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.include_router(build_router())
    dispatcher["sessions"] = sessions
    dispatcher["settings"] = settings
    dispatcher["notifier"] = notifier

    stop = asyncio.Event()
    async with ProzorroClient(settings.api_url) as client:
        poller = Poller(client, sessions, settings, on_match=notifier.nudge)
        tasks = [
            asyncio.create_task(poller.run(stop), name="poller"),
            asyncio.create_task(notifier.run(stop), name="notifier"),
        ]
        try:
            await bot.set_my_commands(COMMANDS)
            log.info("bot started")
            # SIGTERM (docker stop) ends polling cleanly; the session closes after the tasks.
            await dispatcher.start_polling(bot, close_bot_session=False)
        finally:
            stop.set()
            await asyncio.gather(*tasks, return_exceptions=True)
            await bot.session.close()
            await engine.dispose()


def run() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())


if __name__ == "__main__":
    run()
