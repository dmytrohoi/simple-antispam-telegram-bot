__all__ = ("ClockNewcomers", "DurableNewcomers", "give_to_clock")

import math
import time
from collections.abc import Callable
from dataclasses import asdict, astuple, fields

from doorty.modules.newcomers import Newcomer, NewcomerList, Newcomers

FIELDS = tuple(x.name for x in fields(Newcomer))
COLUMNS = ", ".join(FIELDS)
RETRY_AFTER = 60  # seconds
# Every pause is twice as long as the last one, up to 16 minutes. Telegram can
# refuse for hours, and Cloudflare counts what each try writes
LONGER_PAUSES = 4


def to_newcomer(row: dict) -> Newcomer:
    """
    Make a person from a row of the table.
    """
    values = {x: row[x] for x in FIELDS}
    return Newcomer(**{**values, "is_added": bool(row["is_added"])})


class DurableNewcomers(NewcomerList):
    """People who wait for one bot, a part of the list in clock.py."""

    tells = True

    def __init__(self, sql, bot_id: int, note: Callable[[int, int, str], None]):
        self.sql = sql
        self.bot_id = bot_id
        # Writes down what has happened to somebody
        self.note = note

    @staticmethod
    def create_table(sql):
        """
        Make the table for people of all bots.

        Cloudflare counts rows that are written. The primary key would be one
        more row for each person, but not without the ID of the row.
        """
        sql.exec(
            "CREATE TABLE IF NOT EXISTS newcomers ("
            "bot_id INTEGER NOT NULL, chat_id INTEGER NOT NULL, "
            "user_id INTEGER NOT NULL, message_id INTEGER, mute_end INTEGER, "
            "is_added INTEGER NOT NULL, joined_at INTEGER, "
            "due_at INTEGER NOT NULL, tries INTEGER NOT NULL DEFAULT 0, "
            "PRIMARY KEY (bot_id, chat_id, user_id)) WITHOUT ROWID"
        )

    async def get(self, chat_id: int, user_id: int) -> Newcomer | None:
        rows = self.sql.exec(
            f"SELECT {COLUMNS} FROM newcomers "
            "WHERE bot_id = ? AND chat_id = ? AND user_id = ?",
            self.bot_id, chat_id, user_id,
        ).toArray()
        return to_newcomer(rows[0]) if rows else None

    async def save(self, newcomer: Newcomer, minutes: int):
        self.sql.exec(
            f"INSERT OR REPLACE INTO newcomers (bot_id, {COLUMNS}, due_at) "
            f"VALUES (?, {'?, ' * len(FIELDS)}?)",
            self.bot_id,
            # A Durable Object saves False as the text "false"
            *(int(x) if isinstance(x, bool) else x for x in astuple(newcomer)),
            # Nobody loses a part of a second
            math.ceil(time.time()) + minutes * 60,
        )

    async def retry(self, newcomer: Newcomer):
        now = int(time.time())
        self.sql.exec(
            "UPDATE newcomers SET tries = tries + 1, "
            f"due_at = ? + ({RETRY_AFTER} << MIN(tries, {LONGER_PAUSES})) "
            "WHERE bot_id = ? AND chat_id = ? AND user_id = ? "
            # Not if the time has started again meanwhile
            "AND due_at <= ?",
            now, self.bot_id, newcomer.chat_id, newcomer.user_id, now,
        )

    async def forget(self, chat_id: int, user_id: int):
        self.sql.exec(
            "DELETE FROM newcomers "
            "WHERE bot_id = ? AND chat_id = ? AND user_id = ?",
            self.bot_id, chat_id, user_id,
        )

    async def forget_group(self, chat_id: int):
        self.sql.exec(
            "DELETE FROM newcomers WHERE bot_id = ? AND chat_id = ?",
            self.bot_id, chat_id,
        )

    async def start(
        self, newcomer: Newcomer, minutes: int
    ) -> Newcomer | None:
        known = await super().start(newcomer, minutes)
        if known is None:
            self.note(self.bot_id, newcomer.chat_id, "joined")
        return known

    async def take(
        self, chat_id: int, user_id: int, reason: str | None = None
    ) -> Newcomer | None:
        newcomer = await super().take(chat_id, user_id)
        if newcomer and reason:
            self.note(self.bot_id, chat_id, reason)
        return newcomer

    async def finish(self, newcomer: Newcomer, reason: str | None = None):
        chat_id = newcomer.chat_id
        # If it is not there, something else has been noted already
        is_known = await self.get(chat_id, newcomer.user_id) is not None
        await super().finish(newcomer)
        if is_known and reason:
            self.note(self.bot_id, chat_id, reason)

    async def is_time_over(self, newcomer: Newcomer) -> bool:
        # The time starts again with every change: after the button, a new join
        # or the same join if Telegram repeats it
        return bool(
            self.sql.exec(
                "SELECT 1 FROM newcomers WHERE bot_id = ? AND chat_id = ? "
                "AND user_id = ? AND due_at <= ?",
                self.bot_id, newcomer.chat_id, newcomer.user_id, time.time(),
            ).toArray()
        )


class ClockNewcomers(Newcomers):
    """
    The same people for the object of a group, each change is one call to the
    clock. Only simple values can go from one object to another.
    """

    tells = True

    def __init__(self, clock, bot_id: int):
        self.clock = clock
        self.bot_id = bot_id

    async def start(
        self, newcomer: Newcomer, minutes: int
    ) -> Newcomer | None:
        known = await self.clock.start(self.bot_id, asdict(newcomer), minutes)
        return known and Newcomer(**known)

    async def add_button(
        self, newcomer: Newcomer, message_id: int, minutes: int
    ) -> bool:
        return await self.clock.add_button(
            self.bot_id, asdict(newcomer), message_id, minutes
        )

    async def take(
        self, chat_id: int, user_id: int, reason: str | None = None
    ) -> Newcomer | None:
        newcomer = await self.clock.take(self.bot_id, chat_id, user_id, reason)
        return newcomer and Newcomer(**newcomer)

    async def forget_group(self, chat_id: int):
        await self.clock.forget_group(self.bot_id, chat_id)


async def give_to_clock(storage, clock, main_bot_id: int):
    """
    Move the list that every group had for itself, so nobody is lost.

    It is needed only once, after the update from a version of 2026.
    """
    if not storage.sql.exec(
        "SELECT 1 FROM sqlite_master WHERE name = 'newcomers'"
    ).toArray():
        return
    # The first versions had only one bot and did not save which one
    bot_id = await storage.get("bot_id") or main_bot_id
    rows = storage.sql.exec("SELECT * FROM newcomers").toArray()
    # If the clock does not answer, Cloudflare repeats the old alarm only 6
    # times, and then nobody would remove these people
    await storage.setAlarm(int((time.time() + RETRY_AFTER) * 1000))
    await clock.adopt(bot_id, [dict(row) for row in rows])
    # The alarm too
    await storage.deleteAll()
