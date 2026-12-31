"""
Numbers of days and the list of last events, without people.

"stats" has numbers of bots for the owner of the service. "group_stats" and
"events" are for people who can see the group, and are deleted with it.
"""

__all__ = (
    "DAYS",
    "RAID_SIZE",
    "add_event",
    "count",
    "count_request",
    "delete_old",
    "get_days",
    "get_events",
    "get_numbers",
    "get_public_numbers",
    "get_today",
    "save_newcomers",
    "save_update_time",
    "to_bool",
)

import json
import random
import time
from collections import defaultdict
from collections.abc import Sequence
from typing import TYPE_CHECKING

from doorty.additions import NewcomerEvent

if TYPE_CHECKING:
    from doorty.house import House

# "left" is a word of SQL, so names of columns are always in quotes
GROUP_COUNTERS = ("joined", "confirmed", "left", "removed", "banned", "failed")
COUNTERS = (*GROUP_COUNTERS, "group_added", "group_removed", "requests")
# What people see in short: a ban is a removal too
SUMS = {
    "joined": '"joined"',
    "confirmed": '"confirmed"',
    "left": '"left"',
    "removed": '"removed" + "banned"',
}

DAYS = 90
MONTH = 30
EVENTS_DAYS = 7
YEAR = 365
# One request of so many is saved, as so many requests at once
SAMPLE = 50
# So many newcomers in 5 minutes look like a raid
RAID_SIZE = 20
RAID_TIME = 5 * 60  # seconds
# How exact the time of the last update of a bot is
UPDATE_TIME = 10 * 60
# With fewer groups the public numbers would show what happens in one of them
MIN_PUBLIC_GROUPS = 5


# ---- counting


def count(name: str, bot_id: int, times: int = 1) -> tuple:
    """
    Add to the numbers of a bot for today, and of all bots for all time.
    """
    return (
        (f'INSERT INTO stats (day, bot_id, "{name}") '
         "VALUES (date('now'), ?, ?), ('', 0, ?) "
         f'ON CONFLICT DO UPDATE SET "{name}" = "{name}" + excluded."{name}"'),
        bot_id, times, times,
    )


def count_in_group(
    name: str, bot_id: int, chat_id: int, times: int = 1
) -> tuple:
    """
    Add to the numbers of a group, only if the bot knows it.
    """
    return (
        (f'INSERT INTO group_stats (bot_id, chat_id, day, "{name}") '
         "SELECT bot_id, chat_id, date('now'), ? FROM groups "
         "WHERE bot_id = ? AND chat_id = ? "
         f'ON CONFLICT DO UPDATE SET "{name}" = "{name}" + excluded."{name}"'),
        times, bot_id, chat_id,
    )


def add_event(name: str, bot_id: int, chat_id: int) -> tuple:
    """
    Add to the list of last events of a group.
    """
    return (
        ("INSERT INTO events (time, bot_id, chat_id, name) "
         "VALUES (unixepoch(), ?, ?, ?)"),
        bot_id, chat_id, name,
    )


# ---- events of newcomers, many of them together

# Their list as a table, "?" is JSON
NEWCOMERS = (
    "SELECT key, value ->> 0 AS time, value ->> 1 AS bot_id, "
    "value ->> 2 AS chat_id, value ->> 3 AS name FROM json_each(?)"
)
# Only in groups that the bot knows. A group could be removed meanwhile, then
# nothing about it may come back
KNOWN = f"({NEWCOMERS}) CROSS JOIN groups USING (bot_id, chat_id)"
NAMES = ", ".join(f'"{x}"' for x in GROUP_COUNTERS)
NUMBERS = ", ".join(f"SUM(name = '{x}')" for x in GROUP_COUNTERS)
# It needs WHERE before it, or SQLite takes ON for a part of a join
ADD = "ON CONFLICT DO UPDATE SET " + ", ".join(
    f'"{x}" = "{x}" + excluded."{x}"' for x in GROUP_COUNTERS
)

# Groups where somebody has joined: the last raid, and the times of the last
# joins before. They are in the list of events already, so nothing has to be
# written to count people. "?" is JSON with IDs of bots and groups
LAST_JOINS = (
    "SELECT g.bot_id, g.chat_id, "
    # The first versions counted joins in the same columns, and fewer were no
    # raid
    f"IIF(raid_joins < {RAID_SIZE}, 0, raid_since) AS last_raid, ("
    "SELECT json_group_array(time) FROM (SELECT time FROM events "
    "WHERE bot_id = g.bot_id AND chat_id = g.chat_id AND name = 'joined' "
    f"ORDER BY id DESC LIMIT {RAID_SIZE - 1})) AS times "
    "FROM json_each(?) AS asked CROSS JOIN groups AS g "
    "ON g.bot_id = asked.value ->> 0 AND g.chat_id = asked.value ->> 1 "
    "LEFT JOIN group_state USING (bot_id, chat_id)"
)

SAVE_NEWCOMERS = (
    # A day of a bot
    (f"INSERT INTO stats (day, bot_id, {NAMES}) "
     f"SELECT date(time, 'unixepoch'), bot_id, {NUMBERS} FROM ({NEWCOMERS}) "
     f"WHERE 1 GROUP BY 1, 2 {ADD}"),
    # All bots for all time
    (f"INSERT INTO stats (day, bot_id, {NAMES}) "
     f"SELECT '', 0, {NUMBERS} FROM ({NEWCOMERS}) "
     f"WHERE 1 GROUP BY 1, 2 {ADD}"),
    # A day of a group
    (f"INSERT INTO group_stats (bot_id, chat_id, day, {NAMES}) "
     f"SELECT bot_id, chat_id, date(time, 'unixepoch'), {NUMBERS} "
     f"FROM {KNOWN} WHERE 1 GROUP BY 1, 2, 3 {ADD}"),
    # The list of last events
    ("INSERT INTO events (time, bot_id, chat_id, name) "
     f"SELECT time, bot_id, chat_id, name FROM {KNOWN} ORDER BY key"),
    # Raids that are noticed now
    ("INSERT INTO group_state (bot_id, chat_id, raid_since, raid_joins) "
     f"SELECT bot_id, chat_id, time, {RAID_SIZE} FROM {KNOWN} "
     "WHERE name = 'raid' ON CONFLICT DO UPDATE SET "
     "raid_since = excluded.raid_since, raid_joins = excluded.raid_joins"),
)


async def save_newcomers(
    house: "House", events: Sequence[NewcomerEvent]
) -> list[NewcomerEvent]:
    """
    Save events of newcomers of all bots, in one transaction.

    Cloudflare limits how many rows can be written in a day. So all events of a
    day change one row of the bot and one row of the group, and the number of
    statements is always the same.

    Returns:
        list[NewcomerEvent]: Raids that have begun, they are events too.

    """
    raids = await find_raids(house, events)
    text = json.dumps([*events, *raids])
    await house.database.batch(*((sql, text) for sql in SAVE_NEWCOMERS))
    return raids


async def find_raids(
    house: "House", events: Sequence[NewcomerEvent]
) -> list[NewcomerEvent]:
    """
    Find groups where many people have joined in a short time.

    A raid is noticed only once in this time.
    """
    joins = defaultdict(list)
    for event in events:
        if event.name == "joined":
            joins[event.bot_id, event.chat_id].append(event.time)
    if not joins:
        return []
    raids = []
    for row in await house.database.run(LAST_JOINS, json.dumps([*joins])):
        group = row["bot_id"], row["chat_id"]
        last_raid = row["last_raid"] or 0
        # After an error events of many hours can come together, so it is not
        # enough to look at the last people
        times = sorted([*json.loads(row["times"]), *joins[group]])
        for first, last in zip(times, times[RAID_SIZE - 1:], strict=False):
            if last - first < RAID_TIME <= last - last_raid:
                raids.append(NewcomerEvent(last, *group, "raid"))
                last_raid = last
    return raids


# ---- requests

# When this copy of the Worker has saved the time of the last update of a bot
saved_at: dict[int, float] = {}


async def save_update_time(house: "House", bot_id: int):
    """
    Remember that a bot gets updates, but do not write it for each of them.
    """
    now = time.time()
    if saved_at.get(bot_id, 0) > now - UPDATE_TIME:
        return
    await house.database.run(
        "INSERT INTO bot_state (bot_id, last_update_at) "
        "VALUES (?, unixepoch()) "
        "ON CONFLICT DO UPDATE SET last_update_at = excluded.last_update_at",
        bot_id,
    )
    saved_at[bot_id] = now


async def count_request(
    house: "House", bot_id: int | None, chat_id: int | None
):
    """
    Count requests to the Worker, Cloudflare limits them on the free plan.

    Saving every request would cost more than the requests themselves, so this
    is an estimate.
    """
    if random.random() >= 1 / SAMPLE:
        return
    statements = [count("requests", bot_id or 0, SAMPLE)]
    if bot_id and chat_id:
        statements.append(count_in_group("requests", bot_id, chat_id, SAMPLE))
    await house.database.batch(*statements)


async def delete_old(house: "House"):
    """
    Forget old numbers, events, messages to the owners, and people who have not
    signed in for a year.
    """
    await house.database.batch(
        (
            "DELETE FROM events WHERE time < unixepoch() - ?",
            EVENTS_DAYS * 24 * 60 * 60,
        ),
        (
            "DELETE FROM group_stats WHERE day <= date('now', ?)",
            f"-{DAYS} days",
        ),
        (
            "DELETE FROM stats WHERE day != '' AND day < date('now', ?)",
            f"-{YEAR} days",
        ),
        (
            "DELETE FROM users WHERE last_login_at < unixepoch() - ?",
            YEAR * 24 * 60 * 60,
        ),
        (
            "DELETE FROM alerts WHERE sent_at < unixepoch() - ?",
            MONTH * 24 * 60 * 60,
        ),
    )


# ---- reading


def to_bool(value: int | None) -> bool | None:
    """
    Read a value from the database, None if it is not known yet.
    """
    return None if value is None else bool(value)


async def get_today(house: "House") -> str:
    """
    Get the current day of the statistics.
    """
    return (await house.database.run("SELECT date('now') AS day"))[0]["day"]


async def get_days(
    house: "House",
    days: int,
    bot_id: int | None = None,
    chat_id: int | None = None,
) -> list[dict]:
    """
    Get numbers of days: of a group, of a bot or of everything.

    Days without numbers are not there, the page adds them.
    """
    if chat_id is not None:
        table, counters = "group_stats", GROUP_COUNTERS
        where, values = "bot_id = ? AND chat_id = ?", (bot_id, chat_id)
    elif bot_id is not None:
        table, counters = "stats", COUNTERS
        where, values = "bot_id = ?", (bot_id,)
    else:
        table, counters, where, values = "stats", COUNTERS, "1", ()
    sums = ", ".join(f'SUM("{x}") AS "{x}"' for x in counters)
    return await house.database.run(
        f"SELECT day, {sums} FROM {table} "
        f"WHERE {where} AND day > date('now', ?) GROUP BY day ORDER BY day",
        *values, f"-{days} days",
    )


async def get_numbers(
    house: "House", groups: list[tuple[int, int]]
) -> dict[tuple[int, int], dict]:
    """
    Get short numbers of today and of 30 days for several groups.
    """
    sums = ", ".join(
        f'SUM({x}) AS "month_{name}", '
        f"SUM(IIF(day = date('now'), {x}, 0)) AS \"today_{name}\""
        for name, x in SUMS.items()
    )
    rows = await house.database.run(
        f"SELECT bot_id, chat_id, {sums} "
        "FROM json_each(?) AS asked CROSS JOIN group_stats "
        "ON bot_id = asked.value ->> 0 AND chat_id = asked.value ->> 1 "
        "WHERE day > date('now', ?) GROUP BY bot_id, chat_id",
        json.dumps(groups), f"-{MONTH} days",
    ) if groups else []
    found = {(x["bot_id"], x["chat_id"]): x for x in rows}
    return {
        key: {
            period: {
                name: found.get(key, {}).get(f"{period}_{name}", 0)
                for name in SUMS
            }
            for period in ("today", "month")
        }
        for key in groups
    }


async def get_events(
    house: "House", bot_id: int, chat_id: int | None = None, limit: int = 50
) -> list[dict]:
    """
    Get last events of a bot or of one its group, new ones first.
    """
    where, values = "bot_id = ?", [bot_id]
    if chat_id is not None:
        where += " AND chat_id = ?"
        values.append(chat_id)
    return await house.database.run(
        "SELECT time, found.name, bot_id, chat_id, title FROM ("
        # Newcomers are saved up to a minute later than others, so the order of
        # IDs is a bit different. To sort all events by time would read them all
        f"SELECT * FROM events WHERE {where} ORDER BY id DESC LIMIT ?"
        ") AS found LEFT JOIN groups USING (bot_id, chat_id) "
        "ORDER BY time DESC, found.id DESC LIMIT ?",
        *values, limit * 4, limit,
    )


async def get_public_numbers(house: "House") -> dict:
    """
    Get numbers for the site, only sums of everything.

    So nobody can learn about one group or person.
    """
    sums = ", ".join(f'SUM({x}) AS "{name}"' for name, x in SUMS.items())
    groups, days = await house.database.batch(
        (
            ("SELECT COUNT(*) AS total, COALESCE(SUM(EXISTS ("
             "SELECT 1 FROM group_stats AS x WHERE x.bot_id = s.bot_id "
             "AND x.chat_id = s.chat_id AND day = date('now') AND joined > 0"
             ")), 0) AS busy FROM group_state AS s WHERE is_ready = 1"),
        ),
        (
            (f"SELECT day, {sums} FROM stats WHERE day IN ('', date('now')) "
             "GROUP BY day"),
        ),
    )
    if groups[0]["total"] < MIN_PUBLIC_GROUPS:
        return {"groups": None, "today": None, "total": None}
    rows = {bool(x.pop("day")): x for x in days}
    empty = dict.fromkeys(SUMS, 0)
    return {
        "groups": groups[0],
        "today": rows.get(True, empty),
        "total": rows.get(False, empty),
    }
