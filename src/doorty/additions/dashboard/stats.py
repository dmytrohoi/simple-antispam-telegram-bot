"""
Numbers of days and the list of last events, without people.

"stats" has numbers of bots for the owner of the service. "group_stats" and
"events" are for people who can see the group, and are deleted with it.
"""

__all__ = (
    "DAYS",
    "add_event",
    "count",
    "count_join",
    "count_request",
    "delete_old",
    "get_days",
    "get_events",
    "get_numbers",
    "get_public_numbers",
    "get_today",
    "save_update_time",
    "to_bool",
)

import json
import random
import time
from typing import TYPE_CHECKING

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


def count_join(bot_id: int, chat_id: int) -> tuple:
    """
    Count how many people have come to a group in the last 5 minutes.
    """
    is_new = f"raid_since <= unixepoch() - {RAID_TIME}"
    return (
        ("INSERT INTO group_state (bot_id, chat_id, raid_since, raid_joins) "
         "SELECT bot_id, chat_id, unixepoch(), 1 FROM groups "
         "WHERE bot_id = ? AND chat_id = ? "
         "ON CONFLICT DO UPDATE SET "
         f"raid_joins = IIF({is_new}, 0, raid_joins) + 1, "
         f"raid_since = IIF({is_new}, excluded.raid_since, raid_since) "
         "RETURNING raid_joins"),
        bot_id, chat_id,
    )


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
    Forget old numbers, events and people who have not signed in for a year.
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
        "SELECT time, events.name, bot_id, chat_id, title "
        "FROM events LEFT JOIN groups USING (bot_id, chat_id) "
        f"WHERE {where} ORDER BY events.id DESC LIMIT ?",
        *values, limit,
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
