"""
The API of the page.

Nothing is allowed because the page shows it: every request checks the session,
and then the person. People see only groups where Telegram says that they can
ban users now, and bots that they connected themselves. Only the two lists can
be a minute old, see rights.py. An owner of the service sees numbers of all
bots, but not groups of other people.
"""

__all__ = ("answer_api",)

import asyncio
import json
import re
from typing import TYPE_CHECKING

from loguru import logger
from pydantic import ValidationError

from doorty.modules.groups import GroupSettingsUpdate
from doorty.utils.rights import can_ban
from doorty.utils.telegram_errors import TEMPORARY_ERRORS
from doorty.web import Response

from .bots import check_bot, connect_again, open_bot, show_bot
from .errors import ApiError, hidden, read_body, read_id
from .login import (
    get_session,
    login_inside_telegram,
    require_fresh,
    sign_out,
)
from .overview import answer_overview
from .parts import get_parts
from .rights import can_ban_now
from .settings import DashboardSettings, is_owner
from .stats import get_days, get_events, get_numbers, get_today

if TYPE_CHECKING:
    from doorty.door import Door
    from doorty.house import House
    from doorty.modules.groups import GroupSettings
    from doorty.web import Request

    from .login import Session
    from .rights import Rights

# Two requests to Telegram for each group, a Worker can do 50 of them at once
# on the free plan
GROUPS_PER_PAGE = 20
FEED_SIZE = 50
PERIODS = ("7", "30", "90")


async def answer_api(
    house: "House", request: "Request", rights: "Rights"
) -> Response:
    """
    Answer a request of the page.
    """
    address = house.read(DashboardSettings).address
    # Another site can't send changes with the cookie of the person
    if request.method != "GET" and request.headers.get("origin") != address:
        raise ApiError(403, "wrong_origin")
    if (request.method, request.path) == ("POST", "/api/telegram"):
        return await login_inside_telegram(house, request)

    session = await get_session(house, request)
    if session is None:
        raise ApiError(401, "signed_out")

    route = (request.method, *request.path.split("/")[2:])
    # Somebody with a stolen session can use up all requests of its person. So
    # the person can sign out before they are counted
    match route:
        case ("DELETE", "session"):
            return await sign_out(house, request, session, False)
        case ("DELETE", "sessions"):
            return await sign_out(house, request, session, True)
    if await house.web.is_too_often("API", str(session.user_id)):
        raise ApiError(429, "too_often")
    match route:
        case ("GET", "me"):
            return Response.json(await get_me(house, session))
        case ("GET", "groups"):
            offset = read_offset(request)
            return Response.json(
                await get_groups(house, session, rights, offset)
            )
        case ("GET", "feed"):
            return Response.json(
                {"events": await get_feed(house, session, rights)}
            )
        case ("GET", "groups", bot, chat):
            door, chat_id = await open_group(house, session, bot, chat)
            days = read_days(request)
            can_change = await is_admin(door, chat_id, session.user_id)
            return Response.json(
                {
                    **await show_group(door, chat_id, days),
                    "can_change": can_change,
                }
            )
        case ("PATCH", "groups", bot, chat):
            return await change_group(house, request, session, bot, chat)
        case ("GET", "bots", bot):
            door = await open_bot(house, session, bot)
            days = read_days(request)
            return Response.json(await show_bot(door, session, days))
        case ("GET", "bots", bot, "check"):
            door = await open_bot(house, session, bot)
            return Response.json(await check_bot(door))
        case ("POST", "bots", bot, "connect"):
            door = await open_bot(house, session, bot)
            if door.owner_id not in (None, session.user_id):
                # An owner of the service only looks at bots of other people
                raise hidden()
            await require_fresh(house, session)
            await connect_again(door)
            return Response.json({})
        case (_, "overview", *_):
            return await answer_overview(
                house, request, session, route,
                read_days(request), read_offset(request),
            )
    for part in get_parts(house):
        if response := await part.answer_api(house, request, session, route):
            return response
    raise hidden()


# ---- what the page has sent


def read_days(request: "Request") -> int:
    """
    Read the period, 30 days by default.
    """
    days = request.query.get("days", "30")
    if days not in PERIODS:
        raise ApiError(400, "wrong_request")
    return int(days)


def read_offset(request: "Request") -> int:
    """
    Read where the next part of a list starts.
    """
    text = request.query.get("from", "0")
    if not re.fullmatch(r"\d{1,9}", text):
        raise ApiError(400, "wrong_request")
    return int(text)


# ---- the person


async def get_me(house: "House", session: "Session") -> dict:
    """
    Tell who signed in and what they can do.
    """
    door = house.main
    me = await door.bot.me()
    answer = {
        "id": session.user_id,
        "name": session.name,
        "is_owner": is_owner(house, session.user_id),
        "bot": {
            "id": door.bot.id,
            "username": me.username,
            "name": me.first_name,
            "can_add": door.can_add(session.user_id),
        },
        # Another addition can replace it
        "bots": None,
    }
    for part in get_parts(house):
        answer |= await part.get_me(house, session)
    return answer


# ---- groups


async def is_admin(door: "Door", chat_id: int, user_id: int) -> bool:
    """
    Ask Telegram if the person can ban users in a group now.

    Errors that can pass by themselves go further: "try again" is better than
    "there is no such group".
    """
    try:
        return can_ban(await door.bot.get_chat_member(chat_id, user_id))
    except TEMPORARY_ERRORS:
        raise
    except Exception as e:
        logger.warning(f"The person is not checked: {e}")
        return False


async def open_group(
    house: "House", session: "Session", bot: str, chat: str
) -> tuple["Door", int]:
    """
    Find a group that the person can see.

    That is an administrator who can ban users there now, or the owner of the
    bot. For everybody else the group does not exist.
    """
    door = await house.find_door(read_id(bot))
    chat_id = read_id(chat)
    if (
        door is None
        or not await door.groups.is_known(chat_id)
        or (
            door.owner_id != session.user_id
            and not await is_admin(door, chat_id, session.user_id)
        )
    ):
        raise hidden()
    return door, chat_id


def dump_settings(group: "GroupSettings") -> dict:
    """
    Get settings that can be changed on the page.
    """
    return {x: getattr(group, x) for x in GroupSettingsUpdate.model_fields}


async def show_group(door: "Door", chat_id: int, days: int) -> dict:
    """
    Get everything about one group.
    """
    house, bot_id = door.house, door.bot.id
    group, (is_ready, _), today, rows, events = await asyncio.gather(
        door.groups.get(chat_id),
        can_ban_now(door, chat_id, bot_id),
        get_today(house),
        get_days(house, days, bot_id, chat_id),
        get_events(house, bot_id, chat_id, FEED_SIZE),
    )
    return {
        "bot_id": bot_id,
        "bot": (await door.bot.me()).username,
        "chat_id": chat_id,
        "title": group.title or None,
        "is_ready": is_ready,
        "settings": dump_settings(group),
        "today": today,
        "days": rows,
        "events": events,
    }


async def change_group(
    house: "House",
    request: "Request",
    session: "Session",
    bot: str,
    chat: str,
) -> Response:
    """
    Change settings, only for people who can do it with /settings too.
    """
    body = await read_body(request)
    try:
        changes = GroupSettingsUpdate.model_validate(body, strict=True)
    except ValidationError:
        raise ApiError(400, "wrong_request") from None
    if not changes.model_fields_set:
        raise ApiError(400, "wrong_request")
    door, chat_id = await open_group(house, session, bot, chat)
    # The owner of the bot sees the group, but may not be there any more
    if not await is_admin(door, chat_id, session.user_id):
        raise ApiError(403, "not_admin")
    await door.groups.change(chat_id, changes)
    return Response.json(
        {"settings": dump_settings(await door.groups.get(chat_id))}
    )


async def get_groups(
    house: "House", session: "Session", rights: "Rights", offset: int
) -> dict:
    """
    Get groups where the person can ban users.
    """
    rows = await house.database.run(
        "SELECT bot_id, chat_id, title, is_ready, reminded_at "
        "FROM group_admins JOIN groups USING (bot_id, chat_id) "
        "LEFT JOIN group_state USING (bot_id, chat_id) "
        "WHERE user_id = ? ORDER BY title, bot_id, chat_id LIMIT ? OFFSET ?",
        session.user_id, GROUPS_PER_PAGE, offset,
    )
    doors = await find_doors(house, {x["bot_id"] for x in rows})
    # About the person and about the bot
    asked = [
        (
            x,
            *(
                (x["bot_id"], x["chat_id"], user_id,
                 (x["is_ready"], x["reminded_at"]))
                for user_id in (session.user_id, x["bot_id"])
            ),
        )
        for x in rows
        if x["bot_id"] in doors
    ]
    can_ban_there = await rights.get(
        house, session.user_id, doors, [y for x in asked for y in x[1:]]
    )
    groups = [
        {
            "bot_id": x["bot_id"],
            "chat_id": x["chat_id"],
            "title": x["title"] or None,
            "bot": (await doors[x["bot_id"]].bot.me()).username,
            "is_ready": can_ban_there[bot],
        }
        for x, person, bot in asked
        if can_ban_there[person]
    ]
    numbers = await get_numbers(
        house, [(x["bot_id"], x["chat_id"]) for x in groups]
    )
    is_last = len(rows) < GROUPS_PER_PAGE
    return {
        "groups": [
            {**x, **numbers[x["bot_id"], x["chat_id"]]} for x in groups
        ],
        "next": None if is_last else offset + GROUPS_PER_PAGE,
    }


async def find_doors(house: "House", bot_ids: set[int]) -> dict[int, "Door"]:
    """
    Find several bots at once.
    """
    doors = await asyncio.gather(*(house.find_door(x) for x in bot_ids))
    return {x.bot.id: x for x in doors if x}


async def get_feed(
    house: "House", session: "Session", rights: "Rights"
) -> list[dict]:
    """
    Get last events of all groups and bots of the person.
    """
    own = {
        x
        for part in get_parts(house)
        for x in await part.get_bot_ids(house, session.user_id)
    }
    rows = await house.database.run(
        "SELECT time, found.name, bot_id, chat_id, title, is_ready, "
        "reminded_at FROM ("
        "SELECT events.* FROM group_admins CROSS JOIN events "
        "USING (bot_id, chat_id) WHERE user_id = ? UNION "
        "SELECT events.* FROM json_each(?) AS own CROSS JOIN events "
        # The newest ones first, so the rest is read only for them
        "ON bot_id = own.value ORDER BY time DESC, id DESC LIMIT ?) AS found "
        "LEFT JOIN group_state USING (bot_id, chat_id) "
        "LEFT JOIN groups USING (bot_id, chat_id) "
        "ORDER BY time DESC, found.id DESC",
        # Some of them can be in groups where the person has no rights now
        session.user_id, json.dumps(sorted(own)), FEED_SIZE * 2,
    )
    # What the bot has heard about its rights, it is not for the page
    heard = {
        (x["bot_id"], x["chat_id"]): (x.pop("is_ready"), x.pop("reminded_at"))
        for x in rows
    }
    # New ones first, so if there are too many groups the quiet ones wait
    asked = [x for x in heard if x[0] not in own][:GROUPS_PER_PAGE]
    doors = await find_doors(house, {bot_id for bot_id, _ in asked})
    can_ban_there = await rights.get(house, session.user_id, doors, [
        (*x, session.user_id, heard[x]) for x in asked if x[0] in doors
    ])
    allowed = {x[:2] for x, is_allowed in can_ban_there.items() if is_allowed}
    return [
        x
        for x in rows
        if x["bot_id"] in own or (x["bot_id"], x["chat_id"]) in allowed
    ][:FEED_SIZE]
