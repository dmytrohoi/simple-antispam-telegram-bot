"""
The Worker, Cloudflare starts it from src/worker.py.

Every group has its own Durable Object, so its updates and timers are in one
place. Usual messages do not get there, only commands do.
"""

__all__ = ("Clock", "Default", "GroupGuard")

import sys
import time
from dataclasses import replace

from aiogram.types import Update
from loguru import logger
from pyodide.ffi import JsException
from workers import DurableObject, WorkerEntrypoint
from workers import Response as WorkerResponse

from doorty.bot import doorty
from doorty.modules.bot.remove_silent import remove_silent
from doorty.utils.telegram_errors import TEMPORARY_ERRORS
from doorty.web import Request, Response, answer

from . import clock
from .house import get_house
from .newcomers import RETRY_AFTER, DurableNewcomers

HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Strict-Transport-Security": "max-age=31536000",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}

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


class GroupGuard(DurableObject):
    """One group: people who wait at the door, and the timer."""

    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.newcomers = DurableNewcomers(self.ctx.storage)

    async def find_door(self, bot_id: int):
        """
        Find the bot, None if its owner took it away.
        """
        door = await get_house().find_door(bot_id)
        return door and replace(door, newcomers=self.newcomers)

    async def handle(self, bot_id: int, update: str):
        """
        Handle an update from Telegram.

        After an error Telegram sends the update again, so only errors that
        can pass by themselves go further.
        """
        # The timer has to know the bot too
        if await self.ctx.storage.get("bot_id") != bot_id:
            await self.ctx.storage.put("bot_id", bot_id)
        try:
            if door := await self.find_door(bot_id):
                await doorty.feed(door, Update.model_validate_json(update))
        except (*TEMPORARY_ERRORS, JsException):
            # JsException is a problem of Cloudflare, e.g. with the database
            raise
        except Exception as e:
            logger.error(f"Update skipped: {type(e).__name__}: {e}")

    async def alarm(self, *args):
        """
        Remove people whose time is over.
        """
        newcomers = await self.newcomers.get_due()
        try:
            door = await self.find_door(await self.ctx.storage.get("bot_id"))
            is_over = newcomers and (
                door is None
                or await door.house.is_blocked(newcomers[0].chat_id)
            )
        except Exception as e:
            # After errors Cloudflare starts an alarm only 6 times
            logger.error(f"The bot is not found, will retry: {e}")
            await self.newcomers.set_alarm(int(time.time()) + RETRY_AFTER)
            return
        if is_over:
            await self.newcomers.forget_group(newcomers[0].chat_id)
            return
        for newcomer in newcomers:
            try:
                await remove_silent(door, newcomer)
            except Exception as e:
                logger.error(f"Failed to remove, will retry: {e}")
                await self.newcomers.retry(newcomer)
        await self.newcomers.set_alarm()


class Clock(DurableObject):
    """
    Wakes additions every 10 minutes, there is only one for all bots.

    The timers of Cloudflare are only 5 for a whole account on the free plan.
    """

    async def start(self):
        await clock.start(self.ctx.storage)

    async def alarm(self, *args):
        await clock.tick(self.ctx.storage, wake_additions)


async def wake_additions():
    """
    Let additions do what they do every 10 minutes.
    """
    house = get_house()
    for addition in house.additions:
        try:
            await addition.on_timer(house)
        except Exception as e:
            logger.error(f"{type(addition).__name__} failed: {e}")


class Default(WorkerEntrypoint):
    """Everything that comes to the address of the Worker."""

    async def fetch(self, request):
        headers = {k.lower(): v for k, v in request.headers.items()}
        try:
            response = await answer(
                get_house(),
                Request(
                    method=str(request.method),
                    url=request.url,
                    headers=headers,
                    read=request.text,
                    visitor=headers.get("cf-connecting-ip") or "",
                ),
            )
        except Exception as e:
            # After an error Telegram sends the same update again
            logger.error(f"Request failed: {type(e).__name__}: {e}")
            response = Response(500, "Failed")
        names = {name for name, _ in response.headers}
        return WorkerResponse(
            response.body,
            status=response.status,
            headers=[
                ("Content-Type", response.content_type),
                *((k, v) for k, v in HEADERS.items() if k not in names),
                *response.headers,
            ],
        )

    async def scheduled(self, controller, env, ctx):
        """
        Called by a timer of Cloudflare. The configs have none, tests use it.
        """
        await wake_additions()
