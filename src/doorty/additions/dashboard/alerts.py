"""Messages to the owners of the service, the main bot sends them."""

__all__ = (
    "REMINDER_PAUSE",
    "WEEK_HOUR",
    "alert_owners",
    "check_limit",
    "check_main_bot",
    "choose_new",
    "get_webhook",
    "get_webhook_url",
    "send_week",
    "write_to",
    "write_to_owners",
)

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from loguru import logger

from doorty.modules.bot.setup import UPDATES, set_up
from doorty.utils.telegram_errors import TEMPORARY_ERRORS

from .settings import DashboardSettings

if TYPE_CHECKING:
    from doorty.house import House

HOUR = 60 * 60  # seconds
MANY_UPDATES = 20
LIMIT_SHARE = 0.8
# A group without rights gets a reminder only once in this time
REMINDER_PAUSE = 3 * 24 * HOUR
# The summary of the week comes on Monday from this hour, UTC
WEEK_HOUR = 7


async def write_to(house: "House", user_id: int, text: str):
    """
    Write to one owner. They have to press Start in the main bot first.
    """
    address = house.read(DashboardSettings).address
    await house.main.bot.send_message(
        user_id,
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="Open statistics", url=f"{address}/#/house"
            ),
        ]]),
    )


async def choose_new(
    house: "House", names: list[str], pause: int
) -> list[str]:
    """
    Choose what the owners were not told about in the last "pause" seconds.

    It is remembered that they are told now.
    """
    if not house.read(DashboardSettings).owners:
        return []
    rows = await house.database.run(
        "INSERT INTO alerts SELECT value, unixepoch() FROM json_each(?) WHERE 1 "
        "ON CONFLICT DO UPDATE SET sent_at = excluded.sent_at "
        "WHERE sent_at <= excluded.sent_at - ? RETURNING name",
        json.dumps(names), pause,
    )
    return [x["name"] for x in rows]


async def write_to_owners(house: "House", names: list[str], text: str) -> bool:
    """
    Write one message to all owners about everything that choose_new has chosen.

    Returns:
        bool: True if Telegram did not answer, so it can be sent again later.

    """
    owners = house.read(DashboardSettings).owners
    results = await asyncio.gather(
        *(write_to(house, x, text) for x in owners), return_exceptions=True
    )
    errors = [x for x in results if isinstance(x, BaseException)]
    if errors:
        logger.warning(f"Owners are not told: {errors}")
    if len(errors) == len(results) and all(
        isinstance(x, TEMPORARY_ERRORS) for x in errors
    ):
        # Try again later if Telegram did not answer at all
        await house.database.run(
            "DELETE FROM alerts WHERE name IN (SELECT value FROM json_each(?))",
            json.dumps(names),
        )
        return True
    return False


async def alert_owners(
    house: "House", name: str, pause: int, text: str
) -> bool:
    """
    Write to all owners, but only once in "pause" seconds.

    Returns:
        bool: True if Telegram did not answer, so it can be sent again later.

    """
    names = await choose_new(house, [name], pause)
    return bool(names) and await write_to_owners(house, names, text)


async def get_webhook(house: "House") -> dict | None:
    """
    Check if Telegram reaches the main bot, None if it is not known.
    """
    try:
        info = await house.main.bot.get_webhook_info()
    except Exception as e:
        logger.warning(f"The webhook is not checked: {e}")
        return None
    return {
        "is_set": info.url == get_webhook_url(house, house.main.bot.id),
        "waiting": info.pending_update_count,
        "last_error_at": (
            int(info.last_error_date.timestamp())
            if info.last_error_date
            else None
        ),
        "last_error": info.last_error_message,
    }


def get_webhook_url(house: "House", bot_id: int) -> str:
    """
    Get the whole address for updates of a bot.
    """
    address = house.read(DashboardSettings).address
    return f"{address}{house.get_webhook_path(bot_id)}"


async def check_main_bot(house: "House"):
    """
    Connect the main bot again if its webhook is lost, and write to the owners
    if updates do not come.
    """
    door = house.main
    info = await door.bot.get_webhook_info()
    # The Worker answers 401 if the token, and so the secret, is new. Telegram
    # remembers the last error forever, so only a recent one matters
    is_refused = (
        "401" in (info.last_error_message or "")
        and info.last_error_date is not None
        and info.last_error_date.timestamp() > time.time() - HOUR
    )
    try:
        if (
            info.url != get_webhook_url(house, door.bot.id)
            or not set(UPDATES) <= set(info.allowed_updates or [])
            or is_refused
        ):
            await set_up(door, house.read(DashboardSettings).address)
    finally:
        # Also if it can't be connected, then the owners have to know it most
        waiting = info.pending_update_count
        if waiting > MANY_UPDATES:
            await alert_owners(house, "webhook", 6 * HOUR, (
                "🔌 <b>Telegram can't deliver updates</b>\n"
                f"{waiting:,} updates are waiting, so newcomers are "
                "not checked in time."
            ))


async def check_limit(house: "House"):
    """
    Write to the owners when most requests of the day are used.
    """
    settings = house.read(DashboardSettings)
    limit = settings.request_limit
    if not limit or not settings.owners:
        return
    [today] = await house.database.run(
        "SELECT date('now') AS day, COALESCE(SUM(requests), 0) AS requests "
        "FROM stats WHERE day = date('now')"
    )
    if today["requests"] >= limit * LIMIT_SHARE:
        await alert_owners(house, f"limit:{today['day']}", 24 * HOUR, (
            f"📈 <b>{today['requests'] / limit:.0%} of the free daily limit "
            "is used</b>\n"
            "After 100% the bots stop until midnight UTC. A paid Cloudflare "
            "plan removes this limit. You have it already? Set "
            "<code>doorty_dashboard__request_limit=0</code> and deploy."
        ))


async def send_week(house: "House") -> bool:
    """
    Write to the owners on Monday what has happened in the last 7 days.

    Returns:
        bool: True if Telegram did not answer, so it has to be sent again.

    """
    now = datetime.fromtimestamp(time.time(), UTC)
    # A new job starts at once, on any day
    if now.weekday() != 0 or now.hour < WEEK_HOUR:
        return False
    if not house.read(DashboardSettings).owners:
        return False
    [week], [state] = await house.database.batch(
        (
            # 7 full days before today
            ('SELECT COALESCE(SUM("joined"), 0) AS joined, '
             'COALESCE(SUM("removed" + "banned"), 0) AS removed, '
             'COALESCE(SUM("group_added"), 0) AS added, '
             'COALESCE(SUM("group_removed"), 0) AS gone FROM stats '
             "WHERE day >= date('now', '-7 days') AND day < date('now')"),
        ),
        (
            ("SELECT (SELECT COUNT(*) FROM groups) AS groups, "
             "(SELECT COUNT(*) FROM group_state WHERE is_ready = 0) "
             "AS unguarded"),
        ),
    )
    if not state["groups"]:
        return False
    lines = [
        "☕️ <b>Your week</b>",
        f"{week['joined']:,} knocked, {week['removed']:,} were shown out.",
        f"{week['added']:,} new groups, {week['gone']:,} left.",
    ]
    if state["unguarded"]:
        lines.append(
            f"Groups without the right to ban: {state['unguarded']:,}."
        )
    return await alert_owners(
        house, f"week:{now.date()}", 24 * HOUR, "\n".join(lines)
    )
