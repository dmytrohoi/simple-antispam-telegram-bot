"""Statistics and actions only for the owners of the service."""

__all__ = ("answer_overview", "save_block")

import asyncio
import re
from typing import TYPE_CHECKING

from loguru import logger

from doorty.utils.telegram_errors import TEMPORARY_ERRORS
from doorty.web import Response

from .alerts import REMINDER_PAUSE, get_webhook, write_to
from .errors import ApiError, hidden, read_body
from .groups import forget_group
from .login import require_fresh
from .parts import get_parts
from .settings import DashboardSettings, is_owner
from .stats import SUMS, add_event, count, get_days, get_today, to_bool

if TYPE_CHECKING:
    from doorty.house import House
    from doorty.web import Request

    from .login import Session

ROWS_PER_PAGE = 50
# A Worker can do 50 requests at once on the free plan
REMINDERS = 40
ALL_SUMS = ", ".join(
    f'COALESCE(SUM({x}), 0) AS "{name}"' for name, x in SUMS.items()
)


async def answer_overview(
    house: "House",
    request: "Request",
    session: "Session",
    route: tuple[str, ...],
    days: int,
    offset: int,
) -> Response:
    """
    Answer a request that starts with "overview".

    For other people these addresses do not exist.
    """
    if not is_owner(house, session.user_id):
        raise hidden()
    match route:
        case ("GET", "overview"):
            return Response.json(await get_overview(house, session, days))
        case ("GET", "overview", "groups"):
            return Response.json(await get_all_groups(house, offset))
        case ("GET", "overview", "bots"):
            return Response.json(await get_all_bots(house, offset))
        case ("POST", "overview", "test"):
            return await send_test(house, session)
        case ("POST", "overview", "remind"):
            return Response.json({"sent": await remind(house)})
        case ("POST", "overview", "blocks"):
            await require_fresh(house, session)
            target = (await read_body(request)).get("target")
            await block(house, target.strip() if type(target) is str else "")
            return Response.json({"blocks": await get_blocks(house)})
        case ("DELETE", "overview", "blocks", "group" | "bot" as kind, name):
            await require_fresh(house, session)
            if not re.fullmatch(r"-?\d{1,15}", name):
                raise hidden()
            await house.database.run(
                "DELETE FROM blocks WHERE kind = ? AND id = ?", kind, int(name)
            )
            return Response.json({"blocks": await get_blocks(house)})
    raise hidden()


async def get_overview(
    house: "House", session: "Session", days: int
) -> dict:
    """
    Get numbers of the whole service, without names of people and groups.
    """
    settings, bot = house.read(DashboardSettings), house.main.bot
    try:
        # Usually it works already, this repairs it if it does not
        await house.web.start_timer()
    except Exception as e:
        logger.error(f"The timer is not started: {type(e).__name__}")

    async def can_write() -> bool:
        # An error if the person has not pressed Start. They see "typing..."
        try:
            await bot.send_chat_action(session.user_id, "typing")
        except Exception as e:
            logger.info(f"The bot can't write to the owner: {e}")
            return False
        return True

    numbers, rows, today, blocks, bots, webhook, is_writable = (
        await asyncio.gather(
            house.database.batch(
                (
                    ("SELECT COUNT(*) AS total, "
                     "COALESCE(SUM(created_at > unixepoch() - 2592000), 0) "
                     "AS new, "
                     "COALESCE(SUM(last_login_at > unixepoch() - 2592000), 0) "
                     "AS active FROM users"),
                ),
                (
                    ("SELECT COUNT(*) AS total, "
                     "COALESCE(SUM(timeout_action = 'ban'), 0) AS with_ban, "
                     "COALESCE(SUM(language = 'uk'), 0) AS in_ukrainian "
                     "FROM groups"),
                ),
                (
                    ("SELECT COUNT(*) AS total, "
                     "COALESCE(SUM(COALESCE(reminded_at, 0) "
                     "<= unixepoch() - ?), 0) AS can_remind "
                     "FROM group_state WHERE is_ready = 0"),
                    REMINDER_PAUSE,
                ),
                (
                    ("SELECT COALESCE(SUM(requests), 0) AS month, "
                     "COALESCE(SUM(IIF(day = date('now'), requests, 0)), 0) "
                     "AS today FROM stats WHERE day > date('now', '-30 days')"),
                ),
                (
                    f"SELECT {ALL_SUMS} FROM stats WHERE day = ''",
                ),
            ),
            get_days(house, days),
            get_today(house),
            get_blocks(house),
            get_all_bots(house, 0),
            get_webhook(house),
            can_write(),
        )
    )
    [users], [groups], [unguarded], [requests], [totals] = numbers
    return {
        "today": today,
        "days": rows,
        "totals": totals,
        "users": users,
        "groups": groups,
        "unguarded": unguarded,
        "requests": {**requests, "limit": settings.request_limit or None},
        "bots": bots["bots"],
        "next_bots": bots["next"],
        "main_bot": {
            "username": (await bot.me()).username,
            "webhook": webhook,
        },
        "blocks": blocks,
        "can_write": is_writable,
        "can_block": session.is_fresh,
    }


async def get_all_groups(house: "House", offset: int) -> dict:
    """
    Get groups of all bots with numbers of 30 days, the biggest ones first.

    There are only IDs: names of groups are not a business of the service.
    """
    rows = await house.database.run(
        f"SELECT groups.bot_id, groups.chat_id, is_ready, {ALL_SUMS}, "
        "COALESCE(SUM(requests), 0) AS requests FROM groups "
        "LEFT JOIN group_state USING (bot_id, chat_id) "
        "LEFT JOIN group_stats ON group_stats.bot_id = groups.bot_id "
        "AND group_stats.chat_id = groups.chat_id "
        "AND day > date('now', '-30 days') "
        "GROUP BY groups.bot_id, groups.chat_id "
        "ORDER BY joined DESC, requests DESC, groups.chat_id LIMIT ? OFFSET ?",
        ROWS_PER_PAGE, offset,
    )
    return {
        "groups": [
            {
                "bot_id": x["bot_id"],
                "chat_id": x["chat_id"],
                "is_ready": to_bool(x["is_ready"]),
                "month": {
                    name: x[name] for name in (*SUMS, "requests")
                },
            }
            for x in rows
        ],
        "next": offset + ROWS_PER_PAGE if len(rows) == ROWS_PER_PAGE else None,
    }


async def get_all_bots(house: "House", offset: int) -> dict:
    """
    Get all bots with their groups and numbers of 30 days.
    """
    bots, is_last = [], True
    if offset == 0:
        bot = house.main.bot
        bots.append({
            "id": bot.id,
            "username": (await bot.me()).username,
            "is_working": True,
        })
    for part in get_parts(house):
        rows = await part.get_bots(house, ROWS_PER_PAGE, offset)
        is_last = is_last and len(rows) < ROWS_PER_PAGE
        bots += rows
    if not bots:
        return {"bots": [], "next": None}
    marks = ", ".join("?" * len(bots))
    ids = [x["id"] for x in bots]
    groups, sums = await house.database.batch(
        (
            ("SELECT bot_id, COUNT(*) AS groups FROM groups "
             f"WHERE bot_id IN ({marks}) GROUP BY bot_id"),
            *ids,
        ),
        (
            (f"SELECT bot_id, {ALL_SUMS} FROM stats "
             f"WHERE day > date('now', '-30 days') AND bot_id IN ({marks}) "
             "GROUP BY bot_id"),
            *ids,
        ),
    )
    counts = {x["bot_id"]: x["groups"] for x in groups}
    months = {x.pop("bot_id"): x for x in sums}
    for x in bots:
        x["is_main"] = x["id"] == house.main.bot.id
        x["groups"] = counts.get(x["id"], 0)
        x["month"] = months.get(x["id"], dict.fromkeys(SUMS, 0))
    return {"bots": bots, "next": None if is_last else offset + ROWS_PER_PAGE}


async def send_test(house: "House", session: "Session") -> Response:
    """
    Check that the main bot can write to the owner.
    """
    try:
        await write_to(house, session.user_id, (
            "👋 <b>Messages work</b>\n"
            "I will write about problems, like a raid or a broken connection, "
            "and once a week with a summary."
        ))
    except TEMPORARY_ERRORS:
        raise
    except Exception as e:
        logger.warning(f"The test is not sent: {type(e).__name__}")
        raise ApiError(409, "press_start") from None
    return Response.json({})


async def remind(house: "House") -> int:
    """
    Tell groups again that the bot can't remove anybody there.

    Returns:
        int: How many groups got the message.

    """
    rows = await house.database.run(
        "UPDATE group_state SET reminded_at = unixepoch() WHERE rowid IN ("
        "SELECT rowid FROM group_state WHERE is_ready = 0 "
        "AND COALESCE(reminded_at, 0) <= unixepoch() - ? "
        "ORDER BY reminded_at LIMIT ?) RETURNING bot_id, chat_id",
        REMINDER_PAUSE, REMINDERS,
    )

    async def send(bot_id: int, chat_id: int) -> bool:
        try:
            door = await house.find_door(bot_id)
            if door is None:
                return False
            group = await door.groups.get(chat_id)
            text = group.texts.missing_rights_text
            await door.bot.send_message(chat_id, text)
        except Exception as e:
            logger.warning(f"The group is not reminded: {e}")
            return False
        return True

    return sum(await asyncio.gather(
        *(send(x["bot_id"], x["chat_id"]) for x in rows)
    ))


# ---- blocking


async def get_blocks(house: "House") -> list[dict]:
    """
    Get what is blocked, new ones first.
    """
    return await house.database.run(
        "SELECT kind, id, label, created_at FROM blocks "
        "ORDER BY created_at DESC LIMIT 100"
    )


async def save_block(
    house: "House", kind: str, name: int, label: str, owner_id: int | None
):
    """
    Remember that a group or a bot is refused.
    """
    await house.database.run(
        "INSERT OR IGNORE INTO blocks VALUES (?, ?, ?, ?, unixepoch())",
        kind, name, label, owner_id,
    )


async def block(house: "House", target: str):
    """
    Block a group by its ID, or what other additions know.
    """
    if re.fullmatch(r"-\d{1,15}", target):
        await block_group(house, int(target))
        return
    for part in get_parts(house):
        if await part.block(house, target):
            return
    raise ApiError(400, "unknown_target")


async def block_group(house: "House", chat_id: int):
    """
    Leave a group with all bots, they can't be added back.
    """
    # Saved first: if leaving fails, the bot leaves at the next event
    await save_block(house, "group", chat_id, "", None)
    rows = await house.database.run(
        "SELECT bot_id FROM groups WHERE chat_id = ?", chat_id
    )
    for row in rows:
        bot_id = row["bot_id"]
        await forget_group(house, bot_id, chat_id)
        await house.database.batch(
            (
                "DELETE FROM groups WHERE bot_id = ? AND chat_id = ?",
                bot_id, chat_id,
            ),
            count("group_removed", bot_id),
            add_event("group_removed", bot_id, chat_id),
        )
        try:
            if door := await house.find_door(bot_id):
                await door.bot.leave_chat(chat_id)
        except Exception as e:
            logger.warning(f"The blocked group is not left: {e}")
