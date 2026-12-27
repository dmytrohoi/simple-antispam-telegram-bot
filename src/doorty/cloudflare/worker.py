"""
The Worker, Cloudflare starts it from src/worker.py.

Every group has its own Durable Object, so its updates and timers are in one
place. Usual messages do not get there, only commands do.
"""

__all__ = ("Default", "GroupGuard")

import hmac
import json
import os
import re
import sys
from functools import cache
from urllib.parse import urlsplit

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    TelegramNotFound,
    TelegramUnauthorizedError,
)
from aiogram.types import Update
from aiogram.utils.token import TokenValidationError
from js import Object
from loguru import logger
from pyodide.ffi import JsException
from workers import DurableObject, Response, WorkerEntrypoint, import_from_javascript

from doorty.bot import doorty
from doorty.config import OLD_PREFIX, PREFIX, Settings
from doorty.door import Door
from doorty.modules.bot.remove_silent import remove_silent
from doorty.modules.bot.setup import set_up
from doorty.modules.groups import Groups
from doorty.utils.telegram_errors import TEMPORARY_ERRORS

from . import NAMES
from .database import D1Database
from .newcomers import DurableNewcomers
from .session import FetchSession

COMMAND = re.compile(r"/(settings|start)(@|\s|$)")

# NOTE: diagnose prints values of variables in tracebacks, including the bot
#       token, so it must stay disabled
logger.remove()
logger.add(
    sys.stdout,
    format="{level} {name}: {message}",
    level="INFO",
    diagnose=False,
    backtrace=False,
)


@cache
def get_settings() -> Settings:
    """
    Read settings, on Cloudflare they are secrets of the Worker.
    """
    env = import_from_javascript("cloudflare:workers").env
    names = getattr(env, NAMES, None)
    for name in names.split(",") if names else Object.keys(env):
        if name.startswith((PREFIX, OLD_PREFIX)):
            os.environ[name] = getattr(env, name)
    return Settings()  # type: ignore


@cache
def get_bot() -> Bot:
    """
    Make the bot once, it remembers its name after the first question.
    """
    telegram = get_settings().telegram
    return Bot(
        telegram.token.get_secret_value(),
        session=FetchSession(api=TelegramAPIServer.from_base(telegram.api_url)),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def get_chat_id(update: dict) -> int | None:
    """
    Find the chat of an update, None if the bot has nothing to do there.
    """
    message = update.get("message")
    event = (
        update.get("my_chat_member")
        or update.get("chat_member")
        or (update.get("callback_query") or {}).get("message")
        or message
    )
    if not event:
        return None
    # An administrator gets all messages of a group, only commands are used
    if (
        message
        and not message.get("migrate_to_chat_id")
        and not COMMAND.match(message.get("text") or "")
    ):
        return None
    return event["chat"]["id"]


class GroupGuard(DurableObject):
    """One group: people who wait at the door, and the timer."""

    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        settings, bot = get_settings(), get_bot()
        self.newcomers = DurableNewcomers(self.ctx.storage)
        self.door = Door(
            bot=bot,
            settings=settings,
            groups=Groups(D1Database(self.env.DB), bot.id, settings),
            newcomers=self.newcomers,
            additions=doorty.additions,
        )

    async def handle(self, update: str):
        """
        Handle an update from Telegram.

        After an error Telegram sends the update again, so only errors that
        can pass by themselves go further.
        """
        try:
            await doorty.feed(self.door, Update.model_validate_json(update))
        except (*TEMPORARY_ERRORS, JsException):
            # JsException is a problem of Cloudflare, e.g. with the database
            raise
        except Exception as e:
            logger.error(f"Update skipped: {type(e).__name__}: {e}")

    async def alarm(self, *args):
        """
        Remove people whose time is over.
        """
        for newcomer in await self.newcomers.get_due():
            try:
                await remove_silent(self.door, newcomer)
            except Exception as e:
                logger.error(f"Failed to remove, will retry: {e}")
                await self.newcomers.retry(newcomer)
        await self.newcomers.set_alarm()


class Default(WorkerEntrypoint):
    """Everything that comes to the address of the Worker."""

    async def fetch(self, request):
        try:
            status, text = await self.answer(request)
        except Exception as e:
            # After an error Telegram sends the same update again
            logger.error(f"Request failed: {type(e).__name__}: {e}")
            status, text = 500, "Failed"
        return Response(
            text,
            status=status,
            headers={
                "Content-Type": "text/plain; charset=utf-8",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Strict-Transport-Security": "max-age=31536000",
                "Content-Security-Policy": (
                    "default-src 'none'; frame-ancestors 'none'"
                ),
            },
        )

    async def answer(self, request) -> tuple[int, str]:
        """
        Choose what to do with a request.
        """
        url = urlsplit(request.url)
        telegram = get_settings().telegram
        if url.path == telegram.webhook_path:
            if request.method != "POST":
                return 405, "Only for Telegram"
            secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
            if not hmac.compare_digest(
                (secret or "").encode(), telegram.webhook_secret.encode()
            ):
                return 401, "Wrong secret"
            text = await request.text()
            chat_id = get_chat_id(json.loads(text))
            if chat_id is not None:
                guard = self.env.GUARD.getByName(f"{get_bot().id}:{chat_id}")
                await guard.handle(text)
            return 200, ""
        if url.path == "/" and request.method == "GET":
            return await self.connect(request, url.netloc)
        return 404, "Not found"

    async def connect(self, request, host: str) -> tuple[int, str]:
        """
        Tell Telegram that the bot is here.

        Everybody can open this page, so it does not say whose bot it is.
        """
        visitor = request.headers.get("CF-Connecting-IP") or ""
        limit = await self.env.VISIT_LIMIT.limit({"key": visitor})
        if not limit["success"]:
            return 429, "Too many attempts. Try again in a minute."
        settings = get_settings()
        try:
            await set_up(
                get_bot(),
                settings,
                f"https://{host}{settings.telegram.webhook_path}",
            )
        except (
            TelegramUnauthorizedError,
            TelegramNotFound,
            TokenValidationError,
        ):
            return 502, (
                "❌ Telegram does not accept the token.\n\n"
                "Check doorty_telegram__token in .env and deploy again."
            )
        except Exception as e:
            logger.error(f"The bot is not connected: {e}")
            return 502, (
                "❌ The bot is not connected.\n\n"
                "Open this page again in a minute."
            )
        return 200, (
            "✅ The bot is connected.\n\n"
            "Press Start in your bot, then add it to your group."
        )
