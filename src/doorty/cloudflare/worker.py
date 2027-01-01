"""
The Worker, Cloudflare starts it from src/worker.py.

Every group has its own Durable Object that handles its updates. Usual messages
do not get there, only commands do. One more object is the clock for all groups.
"""

__all__ = ("Clock", "Default", "GroupGuard")

import asyncio
import sys
from dataclasses import replace

from aiogram.types import Update
from loguru import logger
from pydantic import ValidationError
from pyodide.ffi import JsException
from workers import DurableObject, WorkerEntrypoint
from workers import Response as WorkerResponse

from doorty.bot import doorty
from doorty.utils.telegram_errors import TEMPORARY_ERRORS
from doorty.web import Request, Response, answer

from .clock import Schedule, do_jobs, get_clock
from .house import get_house
from .newcomers import ClockNewcomers, give_to_clock
from .timeout import timeout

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
    """One group: all its updates are handled here."""

    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.lock = asyncio.Lock()
        # It is not known yet, see give_to_clock
        self.has_old_list = True

    async def handle(self, bot_id: int, update: str):
        """
        Handle an update from Telegram.

        After an error Telegram sends the update again, so only errors that
        can pass by themselves go further.
        """
        await self.give_people_to_the_clock()
        try:
            if door := await get_house().find_door(bot_id):
                newcomers = ClockNewcomers(get_clock(self.env), bot_id)
                await doorty.feed(
                    replace(door, newcomers=newcomers),
                    Update.model_validate_json(update),
                )
        except (*TEMPORARY_ERRORS, JsException):
            # JsException is a problem of Cloudflare, e.g. with the database
            raise
        except ValidationError as e:
            # Its text would have parts of the update, with names of people
            logger.error(f"Update skipped: {e.error_count()} errors in it")
        except Exception as e:
            logger.error(f"Update skipped: {type(e).__name__}: {e}")

    async def alarm(self, *args):
        """
        Called only if the alarm was set before groups had one common clock.
        """
        await self.give_people_to_the_clock()

    async def give_people_to_the_clock(self):
        """
        Move the old list if there is one. Updates wait for it.
        """
        async with self.lock:
            if self.has_old_list:
                await give_to_clock(
                    self.ctx.storage,
                    get_clock(self.env),
                    get_house().main.bot.id,
                )
                self.has_old_list = False


class Clock(Schedule, DurableObject):
    """
    The clock of all bots, see clock.py.

    There are two such objects. "clock" is the real one, "hand" only does jobs
    of additions for it: they have their own limit of requests there and do not
    delay people. The internet can't call them, they have no address. Only
    Workers of the same Cloudflare account can, if their owner connects them.
    """

    def __init__(self, ctx, env):
        DurableObject.__init__(self, ctx, env)
        Schedule.__init__(
            self, self.ctx.storage, get_house(), self.ask_hand, timeout
        )

    async def ask_hand(self, names: list[str]) -> list[str]:
        """
        Let the other object do jobs.
        """
        return list(await get_clock(self.env, "hand").work(names))

    async def work(self, names: list[str]) -> list[str]:
        """
        Do jobs, called only for the "hand".
        """
        return await do_jobs(self.house, list(names))

    async def alarm(self, *args):
        await self.run()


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
                    ip=headers.get("cf-connecting-ip") or "",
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
        Do all jobs now. A timer of Cloudflare would call it, but the configs
        have none, only tests use it.
        """
        await do_jobs(get_house())
