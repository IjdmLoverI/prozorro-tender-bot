"""Entry point: the feed poller, the notifier and the Telegram bot in one event loop."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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


def build_dispatcher(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    notifier: Notifier,
    clock: Callable[[], datetime] = db.utcnow,
) -> Dispatcher:
    """The dialogue, wired to its dependencies. The demo builds the very same one."""
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.include_router(build_router())
    dispatcher["sessions"] = sessions
    dispatcher["settings"] = settings
    dispatcher["notifier"] = notifier
    dispatcher["clock"] = clock
    return dispatcher


async def main(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    token = settings.bot_token.get_secret_value()
    if not token:
        raise SystemExit(
            "BOT_TOKEN is not set: copy .env.example to .env and fill it in.\n"
            "No token? See the bot work without one: python -m tenderbot demo"
        )

    engine = db.make_engine(settings.database_url)
    await db.init_db(engine)
    sessions = db.make_sessionmaker(engine)

    bot = Bot(
        token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )
    notifier = Notifier(bot, sessions, settings)
    dispatcher = build_dispatcher(sessions, settings, notifier)

    stop = asyncio.Event()
    crashed: list[str] = []
    pending: set[asyncio.Future] = set()  # keeps the stop request alive until it runs

    async def stop_polling() -> None:
        with contextlib.suppress(RuntimeError):  # polling may not have started yet
            await dispatcher.stop_polling()

    def watch(task: asyncio.Task) -> None:
        # The loops catch their own errors; if one still ends, a half-working bot that
        # answers but never polls is worse than a restart, so bring the process down.
        if stop.is_set() or task.cancelled():
            return
        log.critical("%s stopped unexpectedly: %r", task.get_name(), task.exception())
        crashed.append(task.get_name())
        request = asyncio.ensure_future(stop_polling())
        pending.add(request)
        request.add_done_callback(pending.discard)

    async with ProzorroClient(settings.api_url) as client:
        poller = Poller(client, sessions, settings, on_match=notifier.nudge)
        tasks = [
            asyncio.create_task(poller.run(stop), name="poller"),
            asyncio.create_task(notifier.run(stop), name="notifier"),
        ]
        for task in tasks:
            task.add_done_callback(watch)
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
    if crashed:
        raise SystemExit(f"background task failed: {', '.join(crashed)}")


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tenderbot",
        description="Telegram bot for ProZorro tenders. With no command it runs the bot "
        "(BOT_TOKEN required).",
    )
    commands = parser.add_subparsers(dest="command")
    demo = commands.add_parser(
        "demo", help="play a recorded conversation with the real bot logic: no token, no network"
    )
    demo.add_argument("--html", metavar="FILE", help="write the transcript as an HTML page")
    demo.add_argument("--serve", action="store_true", help="serve the HTML page over HTTP")
    demo.add_argument("--host", default="0.0.0.0", help="address for --serve")
    demo.add_argument("--port", type=int, default=8080, help="port for --serve")
    check = commands.add_parser("healthcheck", help="exit 0 if the demo server answers")
    check.add_argument("--url", default="http://127.0.0.1:8080/healthz")
    return parser


def run_demo_command(args: argparse.Namespace) -> None:
    from tenderbot.demo import run_demo, to_html, to_text

    transcript = asyncio.run(run_demo())
    if args.html:
        Path(args.html).write_text(to_html(transcript), encoding="utf-8")
        print(f"wrote {args.html}")
    if args.serve:
        from tenderbot.demo.server import serve

        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # docker stop
        serve(to_html(transcript), args.host, args.port)
    elif not args.html:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(to_text(transcript))


def run(argv: list[str] | None = None) -> None:
    args = make_parser().parse_args(argv)
    demo = args.command == "demo" and not args.serve
    logging.basicConfig(
        level=logging.WARNING if demo else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.command == "demo":
        run_demo_command(args)
    elif args.command == "healthcheck":
        from tenderbot.demo.server import healthcheck

        sys.exit(0 if healthcheck(args.url) else 1)
    else:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(main())


if __name__ == "__main__":
    run()
