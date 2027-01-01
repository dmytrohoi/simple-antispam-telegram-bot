__all__ = ("Server",)

import asyncio
import signal
from dataclasses import replace
from typing import TYPE_CHECKING, ClassVar

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.utils.token import extract_bot_id
from aiogram.webhook.aiohttp_server import (
    SimpleRequestHandler,
    setup_application,
)
from aiohttp import web
from loguru import logger

from doorty.house import House
from doorty.modules.bot.setup import set_up
from doorty.modules.scheduler import SchedulerApp
from doorty.utils.telegram_errors import SafeSession

from .database import SqliteDatabase
from .newcomers import ScheduledNewcomers

if TYPE_CHECKING:
    from doorty.app import Doorty
    from doorty.config import Settings
    from doorty.door import Door


# Docker waits 10 seconds before it kills the bot
STOP_TIMEOUT = 8


class SetupError(Exception):
    """Telegram did not accept the bot or its address."""


class ServerSession(SafeSession, AiohttpSession):
    """Calls Telegram with aiohttp."""


class ServerHouse(House):
    """The place where the bot lives on your own server."""

    def make_bot(self, token: str) -> Bot:
        api_url = self.settings.telegram.api_url
        return Bot(
            token,
            session=ServerSession(api=TelegramAPIServer.from_base(api_url)),
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )


class Server:
    """Runs the bot on your own server."""

    # Saved jobs know only the path to their function, so they look here
    door: "ClassVar[Door | None]" = None

    def __init__(self, doorty: "Doorty", settings: "Settings"):
        if not settings.telegram.webhook_base_url:
            raise ValueError("doorty_telegram__webhook_base_url is not set")
        for addition in doorty.additions:
            if addition.needs_web:
                name = type(addition).__name__
                raise ValueError(f"{name} works only on Cloudflare for now")
        self.doorty = doorty
        self.settings = settings
        self.scheduler = SchedulerApp(config=settings.scheduler)
        self.database: SqliteDatabase | None = None

    async def open(self) -> "Door":
        """
        Open storages, start timers and make the door.
        """
        token = self.settings.telegram.token.get_secret_value()
        try:
            self.database = await SqliteDatabase.open(
                self.settings.groups.file_name, extract_bot_id(token)
            )
            house = ServerHouse(
                self.settings, self.database, self.doorty.additions
            )
            door = replace(
                house.main, newcomers=ScheduledNewcomers(self.scheduler)
            )
            Server.door = door
            self.scheduler.start()
        except BaseException:
            # An open database does not let the program end
            await self.close()
            raise
        return door

    async def close(self):
        """
        Stop timers and close storages.
        """
        self.scheduler.stop()
        if Server.door:
            await Server.door.bot.session.close()
            Server.door = None
        if self.database:
            await self.database.close()

    async def start(self):
        """
        Get updates until the program is stopped.
        """
        door = await self.open()
        telegram = self.settings.telegram

        async def on_startup():
            try:
                await set_up(door, telegram.webhook_base_url)
            except Exception as setup_error:
                logger.error(f"Error on startup: {setup_error}")
                raise SetupError from setup_error

        dispatcher = self.doorty.dispatcher
        dispatcher.startup.register(on_startup)
        app = web.Application()
        handler = SimpleRequestHandler(
            dispatcher=dispatcher,
            bot=door.bot,
            secret_token=telegram.webhook_secret,
            door=door,
        )
        handler.register(app, path=telegram.webhook_path)
        setup_application(app, dispatcher, bot=door.bot)

        is_stopped = asyncio.Event()
        loop = asyncio.get_running_loop()
        for name in (signal.SIGINT, signal.SIGTERM):
            # loop.add_signal_handler does not work on Windows
            signal.signal(
                name, lambda *_: loop.call_soon_threadsafe(is_stopped.set)
            )

        runner = web.AppRunner(app, shutdown_timeout=STOP_TIMEOUT / 2)
        try:
            await runner.setup()
            site = web.TCPSite(runner, telegram.host, telegram.port)
            await site.start()
            logger.info(f"Bot started on {telegram.host}:{telegram.port}")
            await is_stopped.wait()
            await site.stop()
            # Telegram already has the answer and will not repeat these updates
            if tasks := handler._background_feed_update_tasks:
                await asyncio.wait(tasks, timeout=STOP_TIMEOUT / 2)
        finally:
            await runner.cleanup()
            await self.close()
            logger.info("Bot stopped.")
