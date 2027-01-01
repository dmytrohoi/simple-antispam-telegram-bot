__all__ = ("WorkerHouse", "get_house")

import os
from functools import cache

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from js import Object
from workers import env, import_from_javascript

from doorty.bot import doorty
from doorty.config import OLD_PREFIX, PREFIX, Settings
from doorty.house import House

from . import NAMES
from .database import D1Database
from .session import FetchSession
from .web import WorkerWeb


class WorkerHouse(House):
    """The place where the bots live on Cloudflare."""

    def make_bot(self, token: str) -> Bot:
        api_url = self.settings.telegram.api_url
        return Bot(
            token,
            session=FetchSession(api=TelegramAPIServer.from_base(api_url)),
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )


@cache
def get_house() -> WorkerHouse:
    """
    Make the house once for every copy of the Worker.

    On Cloudflare settings are secrets of the Worker. Additions read theirs
    from the same place, see House.read.
    """
    # "env" does not tell its names, the original one does
    values = import_from_javascript("cloudflare:workers").env
    names = getattr(values, NAMES, None)
    for name in names.split(",") if names else Object.keys(values):
        if name.startswith((PREFIX, OLD_PREFIX)):
            os.environ[name] = getattr(values, name)
    return WorkerHouse(
        Settings(),  # type: ignore
        D1Database(env.DB),
        doorty.additions,
        WorkerWeb(env),
    )
