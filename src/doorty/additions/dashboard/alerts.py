"""Messages to the owners of the service, the main bot sends them."""

__all__ = (
    "REMINDER_PAUSE",
    "alert_owners",
    "check_main_bot",
    "get_webhook",
    "get_webhook_url",
    "send_alerts",
    "write_to",
)

import asyncio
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
                text="Open statistics", url=f"{address}/overview/"
            ),
        ]]),
    )


async def alert_owners(house: "House", name: str, pause: int, text: str):
    """
    Write to all owners, but only once in "pause" seconds.
    """
    owners = house.read(DashboardSettings).owners
    if not owners:
        return
    is_time = await house.database.run(
        "INSERT INTO alerts VALUES (?, unixepoch()) "
        "ON CONFLICT DO UPDATE SET sent_at = excluded.sent_at "
        "WHERE sent_at <= excluded.sent_at - ? RETURNING name",
        name, pause,
    )
    if not is_time:
        return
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
        await house.database.run("DELETE FROM alerts WHERE name = ?", name)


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
    Connect the main bot again if its webhook is lost.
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
    if (
        info.url != get_webhook_url(house, door.bot.id)
        or not set(UPDATES) <= set(info.allowed_updates or [])
        or is_refused
    ):
        await set_up(door, house.read(DashboardSettings).address)


async def send_alerts(house: "House", now: datetime | None = None):
    """
    Look for problems and write about them, called by the timer.
    """
    if not house.read(DashboardSettings).owners:
        return
    now = now or datetime.now(UTC)
    webhook = await get_webhook(house)
    if webhook and webhook["waiting"] > MANY_UPDATES:
        await alert_owners(house, "webhook", 6 * HOUR, (
            "🔌 <b>Telegram can't deliver updates</b>\n"
            f"{webhook['waiting']:,} updates are waiting, so newcomers are "
            "not checked in time."
        ))

    _, [week], [state] = await house.database.batch(
        (
            "DELETE FROM alerts WHERE sent_at < unixepoch() - ?",
            30 * 24 * HOUR,
        ),
        (
            # 7 full days before today
            ('SELECT COALESCE(SUM("joined"), 0) AS joined, '
             'COALESCE(SUM("removed" + "banned"), 0) AS removed, '
             'COALESCE(SUM("group_added"), 0) AS added, '
             'COALESCE(SUM("group_removed"), 0) AS gone FROM stats '
             "WHERE day >= date('now', '-7 days') AND day < date('now')"),
        ),
        (
            ("SELECT date('now') AS day, "
             "(SELECT COUNT(*) FROM groups) AS groups, "
             "(SELECT COUNT(*) FROM group_state WHERE is_ready = 0) "
             "AS unguarded, "
             "(SELECT COALESCE(SUM(requests), 0) FROM stats "
             "WHERE day = date('now')) AS requests"),
        ),
    )
    limit = house.read(DashboardSettings).request_limit
    if limit and state["requests"] >= limit * LIMIT_SHARE:
        await alert_owners(house, f"limit:{state['day']}", 24 * HOUR, (
            f"📈 <b>{state['requests'] / limit:.0%} of the free daily limit "
            "is used</b>\n"
            "After 100% the bots stop until midnight UTC. A paid Cloudflare "
            "plan removes this limit."
        ))

    is_monday_morning = now.weekday() == 0 and now.hour >= 7
    if is_monday_morning and state["groups"]:
        lines = [
            "☕️ <b>Your week</b>",
            f"{week['joined']:,} knocked, {week['removed']:,} were shown out.",
            f"{week['added']:,} new groups, {week['gone']:,} left.",
        ]
        if state["unguarded"]:
            lines.append(
                f"Groups without the right to ban: {state['unguarded']:,}."
            )
        await alert_owners(
            house, f"week:{state['day']}", 24 * HOUR, "\n".join(lines)
        )
