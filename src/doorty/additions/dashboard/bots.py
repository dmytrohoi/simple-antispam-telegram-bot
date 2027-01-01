"""Pages of bots: their owners see everything about them."""

__all__ = ("check_bot", "connect_again", "open_bot", "show_bot")

import asyncio
import time
from typing import TYPE_CHECKING

from aiogram.exceptions import TelegramNotFound, TelegramUnauthorizedError

from doorty.modules.bot.setup import set_up

from .alerts import get_webhook_url
from .errors import hidden, read_id
from .settings import DashboardSettings, is_owner
from .stats import get_days, get_events, get_numbers, get_today, to_bool

if TYPE_CHECKING:
    from aiogram.types import WebhookInfo

    from doorty.door import Door
    from doorty.house import House

    from .login import Session

GROUPS = 100
# Telegram remembers the last error forever, an old one does not matter
ERROR_TIME = 10 * 60  # seconds


async def open_bot(house: "House", session: "Session", bot: str) -> "Door":
    """
    Find a bot that the person can see: their own one.

    An owner of the service can see all bots. For everybody else the bot does
    not exist.
    """
    door = await house.find_door(read_id(bot))
    if door is None or (
        door.owner_id != session.user_id
        and not is_owner(house, session.user_id)
    ):
        raise hidden()
    return door


async def show_bot(door: "Door", session: "Session", days: int) -> dict:
    """
    Get numbers, groups and last events of a bot.
    """
    house, bot_id = door.house, door.bot.id
    me, today, rows, events = await asyncio.gather(
        door.bot.me(),
        get_today(house),
        get_days(house, days, bot_id),
        get_events(house, bot_id),
    )
    groups = None
    if door.owner_id == session.user_id:
        groups = await get_groups_of(door)
    else:
        # Names of groups of other people are not a business of the service
        events = [{**x, "title": None} for x in events]
    return {
        "id": bot_id,
        "username": me.username,
        "name": me.first_name,
        "today": today,
        "days": rows,
        "groups": groups,
        "events": events,
    }


async def get_groups_of(door: "Door") -> list[dict]:
    """
    Get groups of a bot with their numbers, without asking Telegram.
    """
    house, bot_id = door.house, door.bot.id
    rows = await house.database.run(
        "SELECT chat_id, title, is_ready FROM groups "
        "LEFT JOIN group_state USING (bot_id, chat_id) "
        "WHERE bot_id = ? ORDER BY title, chat_id LIMIT ?",
        bot_id, GROUPS,
    )
    numbers = await get_numbers(house, [(bot_id, x["chat_id"]) for x in rows])
    username = (await door.bot.me()).username
    return [
        {
            "bot_id": bot_id,
            "bot": username,
            "chat_id": x["chat_id"],
            "title": x["title"] or None,
            "is_ready": to_bool(x["is_ready"]),
            **numbers[bot_id, x["chat_id"]],
        }
        for x in rows
    ]


def get_state(info: "WebhookInfo", url: str) -> str:
    """
    Tell in one word if updates come here.
    """
    if not info.url:
        return "missing"
    if info.url != url:
        return "other"
    if (
        info.last_error_date
        and info.pending_update_count
        and info.last_error_date.timestamp() > time.time() - ERROR_TIME
    ):
        return "error"
    return "ok"


async def check_bot(door: "Door") -> dict:
    """
    Check everything that a bot needs to work.
    """
    bot_id, webhook, error = door.bot.id, "missing", None
    try:
        # Not bot.me(), it would give the saved answer
        await door.bot.get_me()
        info = await door.bot.get_webhook_info()
    except (TelegramUnauthorizedError, TelegramNotFound):
        is_accepted = False
    else:
        is_accepted = True
        webhook = get_state(info, get_webhook_url(door.house, bot_id))
        error = info.last_error_message if webhook == "error" else None
    [state], [groups] = await door.house.database.batch(
        (
            # There is always one row, even if nothing is known yet
            ("SELECT MAX(started_at) AS started_at, "
             "MAX(last_update_at) AS last_update_at "
             "FROM bot_state WHERE bot_id = ?"),
            bot_id,
        ),
        (
            ("SELECT COUNT(*) AS groups, "
             "COALESCE(SUM(is_ready = 0), 0) AS groups_not_ready "
             "FROM groups LEFT JOIN group_state USING (bot_id, chat_id) "
             "WHERE bot_id = ?"),
            bot_id,
        ),
    )
    return {
        "token": is_accepted,
        "webhook": webhook,
        "webhook_error": error,
        **state,
        **groups,
    }


async def connect_again(door: "Door"):
    """
    Tell Telegram once more to send updates here.
    """
    await set_up(door, door.house.read(DashboardSettings).address)
