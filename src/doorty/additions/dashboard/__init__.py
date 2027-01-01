"""
The dashboard: people sign in with Telegram and see their groups.

It has settings and statistics of groups, statistics of all bots for the owner
of the service, and messages about problems.
"""

__all__ = ("Dashboard", "DashboardPart")

import time
from typing import TYPE_CHECKING

from aiogram.types import InlineKeyboardButton, MenuButtonWebApp, WebAppInfo
from loguru import logger

from doorty.additions import Addition, Job
from doorty.config import EVERYONE
from doorty.utils.telegram_errors import TEMPORARY_ERRORS
from doorty.web import Response

from .alerts import WEEK_HOUR, check_limit, check_main_bot, send_week
from .api import answer_api
from .errors import ApiError
from .groups import check_old_groups, handle_event, handle_newcomers
from .login import finish_login, start_login
from .parts import DashboardPart
from .rights import Rights
from .settings import DashboardSettings
from .stats import (
    count_request,
    delete_old,
    get_public_numbers,
    save_update_time,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from doorty.additions import GroupEvent, NewcomerEvent
    from doorty.door import Door
    from doorty.house import House
    from doorty.web import Request

MINUTE = 60  # seconds
HOUR = 60 * MINUTE
DAY = 24 * HOUR
# The site asks for the numbers without a sign-in, so they are not counted again
# for every visitor
PUBLIC_TIME = 5 * MINUTE
BUTTON = {"en": "Open dashboard", "uk": "Відкрити панель"}
# Telegram has only one text for all languages, the pages are in English too
MENU_BUTTON = "Dashboard"


class Dashboard(Addition):
    """The pages are in the folder "pages", Cloudflare shows them itself."""

    settings_type = DashboardSettings
    needs_web = True

    def __init__(self):
        self.public: dict = {}
        self.public_until = 0.0
        self.rights = Rights()

    def get_address(self, house: "House") -> str:
        return house.read(DashboardSettings).address

    def get_buttons(
        self, house: "House", language: str
    ) -> list[list[InlineKeyboardButton]]:
        text = BUTTON.get(language, BUTTON["en"])
        return [[InlineKeyboardButton(text=text, url=self.get_address(house))]]

    def get_menu_button(self, house: "House") -> MenuButtonWebApp:
        address = WebAppInfo(url=self.get_address(house))
        return MenuButtonWebApp(text=MENU_BUTTON, web_app=address)

    async def on_event(self, door: "Door", event: "GroupEvent"):
        await handle_event(door, event)

    async def on_events(
        self, house: "House", events: "Sequence[NewcomerEvent]"
    ):
        await handle_newcomers(house, events)

    async def is_blocked(self, house: "House", chat_id: int) -> bool:
        return bool(await house.database.run(
            "SELECT 1 FROM blocks WHERE kind = 'group' AND id = ?", chat_id
        ))

    async def count_request(
        self, house: "House", bot_id: int | None, chat_id: int | None
    ):
        if bot_id:
            await save_update_time(house, bot_id)
        await count_request(house, bot_id, chat_id)

    async def on_request(
        self, house: "House", request: "Request"
    ) -> Response | None:
        try:
            return await self.answer(house, request)
        except ApiError as e:
            return Response.json({"error": e.reason}, e.status)
        except TEMPORARY_ERRORS as e:
            logger.warning(f"Telegram does not answer: {type(e).__name__}")
            return Response.json({"error": "telegram"}, 502)
        except Exception as e:
            if not request.path.startswith("/api/"):
                raise
            # Without the text, it can have something private
            logger.error(f"The request failed: {type(e).__name__}")
            return Response.json({"error": "failed"}, 500)

    async def answer(
        self, house: "House", request: "Request"
    ) -> Response | None:
        """
        Answer a request, None if the address is not from the dashboard.
        """
        route = (request.method, request.path)
        if route in (("GET", "/login"), ("GET", "/login/callback")):
            if await house.web.is_too_often("VISIT", request.visitor):
                return Response(
                    429, "Too many attempts. Try again in a minute."
                )
            if request.path == "/login":
                return start_login(house)
            return await finish_login(house, request)
        if route == ("GET", "/api/public"):
            if self.public_until <= time.time():
                # While Telegram or the database fails, nothing is remembered.
                # Everybody can ask for it, so all share one counter
                if await house.web.is_too_often("API", "public"):
                    raise ApiError(429, "too_often")
                self.public = await self.get_public(house)
                self.public_until = time.time() + PUBLIC_TIME
            # The site is on another address. There is nothing private here
            return Response.json(self.public, headers=[
                ("Access-Control-Allow-Origin", "*"),
                ("Cache-Control", f"public, max-age={PUBLIC_TIME}"),
            ])
        if request.path.startswith("/api/"):
            return await answer_api(house, request, self.rights)
        return None

    @staticmethod
    async def get_public(house: "House") -> dict:
        """
        Tell the site about the bot and how much it does.
        """
        # A private bot does not tell whose it is and how many groups it has
        is_public = house.settings.administrators == EVERYONE
        data = {
            "can_anyone_add": is_public,
            "bot": None,
            "groups": None,
            "today": None,
            "total": None,
        }
        if is_public:
            me = await house.main.bot.me()
            data["bot"] = {"username": me.username, "name": me.first_name}
            data |= await get_public_numbers(house)
        return data

    def get_jobs(self) -> "Sequence[Job]":
        return (
            Job("dashboard.connection", check_connection, 10 * MINUTE),
            Job("dashboard.groups", check_old_groups, HOUR),
            Job("dashboard.cleaning", delete_old, DAY, offset=3 * HOUR),
            Job(
                "dashboard.week",
                send_week,
                7 * DAY,
                # From Thursday to Monday. A minute more, because it starts in
                # another object, and the time there can be a bit behind
                offset=4 * DAY + WEEK_HOUR * HOUR + MINUTE,
            ),
        )


async def check_connection(house: "House"):
    """
    Do what can't wait for longer than 10 minutes.

    It is the most frequent job, so it does not read anything for each group.
    """
    for task in (delete_sessions, check_main_bot, check_limit):
        try:
            await task(house)
        except Exception as e:
            logger.error(f"{task.__name__} failed: {e}")


async def delete_sessions(house: "House"):
    """
    Forget sign-ins that are over, PRIVACY.md promises it.
    """
    await house.database.run(
        "DELETE FROM sessions WHERE expires_at <= unixepoch()"
    )
