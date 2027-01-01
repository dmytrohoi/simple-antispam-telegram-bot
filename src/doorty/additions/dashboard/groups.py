"""What the dashboard remembers about groups."""

__all__ = (
    "check_old_groups",
    "forget_bot",
    "forget_group",
    "handle_event",
    "handle_newcomers",
)

import hashlib
import json
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING

from aiogram.exceptions import TelegramAPIError
from loguru import logger

from doorty.additions import NewcomerEvent
from doorty.utils.rights import can_ban
from doorty.utils.telegram_errors import TEMPORARY_ERRORS

from .alerts import choose_new, write_to_owners
from .parts import get_parts
from .stats import (
    COUNTERS,
    GROUP_COUNTERS,
    RAID_SIZE,
    add_event,
    count,
    save_newcomers,
)

if TYPE_CHECKING:
    from doorty.additions import GroupEvent
    from doorty.door import Door
    from doorty.house import House

RAID_PAUSE = 60 * 60  # seconds
# Every check is a request to Telegram, and a Worker can do 50 of them at once
# on the free plan
CHECKS_PER_RUN = 10
TABLES = ("group_admins", "group_state", "group_stats", "events")


async def handle_event(door: "Door", event: "GroupEvent"):
    """
    Remember what the base bot has no use for.
    """
    run, batch = door.house.database.run, door.house.database.batch
    bot_id, chat_id, name = door.bot.id, event.chat_id, event.name
    if name == "started":
        await run(
            "INSERT INTO bot_state (bot_id, started_at) "
            "VALUES (?, unixepoch()) "
            "ON CONFLICT DO UPDATE SET started_at = excluded.started_at",
            bot_id,
        )
    elif name == "rights":
        await set_ready(door, chat_id, bool(event.is_on))
    elif name == "admin":
        await set_admin(door, chat_id, event.user_id, bool(event.is_on))
    elif name == "group_moved":
        await move_group(door, chat_id, event.new_chat_id)
    elif name == "group_removed":
        await forget_group(door.house, bot_id, chat_id)
        await batch(count(name, bot_id), add_event(name, bot_id, chat_id))
    elif name == "group_added":
        await batch(count(name, bot_id), add_event(name, bot_id, chat_id))
        # The person waits for the group on the page. Telegram may not show
        # administrators to a bot that has no rights yet
        await set_admin(door, chat_id, event.user_id, is_admin=True)
    elif name in GROUP_COUNTERS:
        await handle_newcomers(
            door.house, [NewcomerEvent(int(time.time()), bot_id, chat_id, name)]
        )


async def handle_newcomers(house: "House", events: Sequence[NewcomerEvent]):
    """
    Remember what has happened to newcomers, and tell the owners about raids.
    """
    events = await move_lost_to_sums(house, events)
    if raids := await save_newcomers(house, events):
        try:
            await tell_about_raids(house, raids)
        except Exception as e:
            # Not raised: the events are saved, and would be counted once more
            logger.error(f"Owners are not told: {type(e).__name__}")


async def move_lost_to_sums(
    house: "House", events: Sequence[NewcomerEvent]
) -> list[NewcomerEvent]:
    """
    Give events of bots that are not here any more to bot 0, like forget_bot.

    They waited while the bot was disconnected. With its own number they would
    be there for its next owner.
    """
    here = {house.main.bot.id}
    if others := {x.bot_id for x in events} - here:
        for part in get_parts(house):
            here.update(await part.get_connected(house, list(others)))
    return [x if x.bot_id in here else x._replace(bot_id=0) for x in events]


async def tell_about_raids(house: "House", raids: Sequence[NewcomerEvent]):
    """
    Write to the owners of the service, without names of groups.

    It is one message for all raids: somebody can make many of them at once in
    their own groups, and a run of the clock can send only a few.
    """
    names = [
        "raid:" + hashlib.sha256(f"{x.bot_id}:{x.chat_id}".encode()).hexdigest()
        for x in raids
    ]
    if names := await choose_new(house, names, RAID_PAUSE):
        place = "one group" if len(names) == 1 else f"{len(names):,} groups"
        await write_to_owners(house, names, (
            f"🚨 <b>Raid in {place}</b>\n"
            f"{RAID_SIZE} accounts joined in less than 5 minutes. The bot asks "
            "all of them to press the button."
        ))


async def set_ready(door: "Door", chat_id: int, is_ready: bool):
    """
    Remember if the bot can remove people, and who can change settings.
    """
    database, bot_id = door.house.database, door.bot.id
    rows = await database.run(
        "SELECT is_ready FROM group_state WHERE bot_id = ? AND chat_id = ?",
        bot_id, chat_id,
    )
    if not rows or rows[0]["is_ready"] != int(is_ready):
        name = "rights_on" if is_ready else "rights_off"
        await database.batch(
            (
                # The group gets a message from the bot at the same time, so
                # it is a reminder too
                ("INSERT INTO group_state "
                 "(bot_id, chat_id, is_ready, reminded_at) "
                 "VALUES (?, ?, ?, unixepoch()) "
                 "ON CONFLICT DO UPDATE SET is_ready = excluded.is_ready, "
                 "reminded_at = excluded.reminded_at"),
                bot_id, chat_id, int(is_ready),
            ),
            add_event(name, bot_id, chat_id),
        )
    # Also without rights: the page tells these people how to give them
    await save_admins(door, chat_id)


async def save_admins(door: "Door", chat_id: int) -> bool:
    """
    Remember administrators of a group.

    Returns:
        bool: True if the bot itself can remove people.

    """
    bot_id = door.bot.id
    admins = await door.bot.get_chat_administrators(chat_id)
    people = [x.user.id for x in admins if not x.user.is_bot]
    await door.house.database.batch(
        (
            "DELETE FROM group_admins WHERE bot_id = ? AND chat_id = ?",
            bot_id, chat_id,
        ),
        (
            ("INSERT OR IGNORE INTO group_admins "
             "SELECT ?, ?, value FROM json_each(?)"),
            bot_id, chat_id, json.dumps(people),
        ),
    )
    return any(x.user.id == bot_id and can_ban(x) for x in admins)


async def set_admin(
    door: "Door", chat_id: int, user_id: int | None, is_admin: bool
):
    """
    Add or remove one administrator of a group that the bot knows.
    """
    if is_admin:
        await door.house.database.run(
            "INSERT OR IGNORE INTO group_admins "
            "SELECT bot_id, chat_id, ? FROM groups "
            "WHERE bot_id = ? AND chat_id = ?",
            user_id, door.bot.id, chat_id,
        )
    else:
        await door.house.database.run(
            "DELETE FROM group_admins "
            "WHERE user_id = ? AND bot_id = ? AND chat_id = ?",
            user_id, door.bot.id, chat_id,
        )


async def move_group(door: "Door", old_id: int, new_id: int | None):
    """
    Keep everything when a group becomes a supergroup, also a block.
    """
    await door.house.database.batch(
        *(
            (
                (f"UPDATE OR REPLACE {table} SET chat_id = ? "
                 "WHERE bot_id = ? AND chat_id = ?"),
                new_id, door.bot.id, old_id,
            )
            for table in TABLES
        ),
        (
            ("UPDATE OR REPLACE blocks SET id = ? "
             "WHERE kind = 'group' AND id = ?"),
            new_id, old_id,
        ),
    )


async def forget_group(house: "House", bot_id: int, chat_id: int):
    """
    Delete everything about a group.
    """
    await house.database.batch(*(
        (
            f"DELETE FROM {table} WHERE bot_id = ? AND chat_id = ?",
            bot_id, chat_id,
        )
        for table in TABLES
    ))


def forget_bot(bot_id: int, groups: int) -> list[tuple]:
    """
    Make statements that delete everything about a bot, for other additions.

    Its numbers stay only in the sums of the whole service, bot 0.
    """
    names = ", ".join(f'"{x}"' for x in COUNTERS)
    sums = ", ".join(f'"{x}" = "{x}" + excluded."{x}"' for x in COUNTERS)
    return [
        (
            (f"INSERT INTO stats (day, bot_id, {names}) "
             f"SELECT day, 0, {names} FROM stats WHERE bot_id = ? "
             f"ON CONFLICT DO UPDATE SET {sums}"),
            bot_id,
        ),
        *(
            (f"DELETE FROM {table} WHERE bot_id = ?", bot_id)
            for table in (*TABLES, "bot_state", "stats")
        ),
        count("group_removed", 0, groups),
    ]


async def check_old_groups(house: "House") -> bool:
    """
    Learn about groups that were there before the dashboard, a few at a time.

    Returns:
        bool: True if there can be more of them, or if one was not checked.

    """
    rows = await house.database.run(
        "SELECT bot_id, chat_id FROM groups "
        "LEFT JOIN group_state USING (bot_id, chat_id) "
        "WHERE is_ready IS NULL ORDER BY random() LIMIT ?",
        CHECKS_PER_RUN,
    )
    asked = failed = 0
    for row in rows:
        bot_id, chat_id = row["bot_id"], row["chat_id"]
        is_ready = False
        try:
            door = await house.find_door(bot_id)
            if door is None:
                # It is never checked, so it is not a reason to start again
                continue
            asked += 1
            is_ready = await save_admins(door, chat_id)
        except TEMPORARY_ERRORS as e:
            logger.warning(f"The group is not checked: {e}")
            failed += 1
            continue
        except TelegramAPIError as e:
            # After a final error the bot can't work there
            logger.warning(f"The bot can't look at the group: {e}")
        except Exception as e:
            # For example the database, Telegram has not said anything
            logger.error(f"The group is not checked: {type(e).__name__}")
            failed += 1
            continue
        await house.database.run(
            "INSERT INTO group_state (bot_id, chat_id, is_ready) "
            "VALUES (?, ?, ?) ON CONFLICT DO UPDATE "
            "SET is_ready = COALESCE(is_ready, excluded.is_ready)",
            bot_id, chat_id, int(is_ready),
        )
    return failed > 0 or (asked > 0 and len(rows) == CHECKS_PER_RUN)
