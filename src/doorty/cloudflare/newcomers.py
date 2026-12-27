__all__ = ("DurableNewcomers",)

import time
from dataclasses import astuple, fields

from doorty.modules.newcomers import Newcomer, Newcomers

FIELDS = tuple(x.name for x in fields(Newcomer))
RETRY_AFTER = 60  # seconds
# Every removal makes several requests, and an alarm can make only 50 of them
# on the free plan
ROWS_PER_ALARM = 10


class DurableNewcomers(Newcomers):
    """People of one group in its own Durable Object, with one alarm."""

    def __init__(self, storage):
        self.storage = storage
        self.sql = storage.sql
        self.sql.exec(
            "CREATE TABLE IF NOT EXISTS newcomers ("
            "chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
            "message_id INTEGER, mute_end INTEGER, is_added INTEGER NOT NULL, "
            "joined_at INTEGER, due_at INTEGER NOT NULL, "
            "PRIMARY KEY (chat_id, user_id))"
        )

    def _select(self, where: str, *values) -> list[Newcomer]:
        rows = self.sql.exec(
            f"SELECT {', '.join(FIELDS)} FROM newcomers WHERE {where}", *values
        ).toArray()
        return [
            Newcomer(**{**row, "is_added": bool(row["is_added"])})
            for row in rows
        ]

    async def get(self, chat_id: int, user_id: int) -> Newcomer | None:
        rows = self._select("chat_id = ? AND user_id = ?", chat_id, user_id)
        return rows[0] if rows else None

    async def get_due(self) -> list[Newcomer]:
        """
        Get people whose time is over, not all of them if there are many.
        """
        return self._select(
            "due_at <= ? ORDER BY due_at LIMIT ?", time.time(), ROWS_PER_ALARM
        )

    async def save(self, newcomer: Newcomer, minutes: int):
        self.sql.exec(
            "INSERT OR REPLACE INTO newcomers "
            f"({', '.join(FIELDS)}, due_at) "
            f"VALUES ({'?, ' * len(FIELDS)}?)",
            # A Durable Object saves False as the text "false"
            *(int(x) if isinstance(x, bool) else x for x in astuple(newcomer)),
            int(time.time()) + minutes * 60,
        )
        await self.set_alarm()

    async def retry(self, newcomer: Newcomer):
        now = int(time.time())
        self.sql.exec(
            "UPDATE newcomers SET due_at = ? "
            # Not if the time has started again meanwhile
            "WHERE chat_id = ? AND user_id = ? AND due_at <= ?",
            now + RETRY_AFTER,
            newcomer.chat_id,
            newcomer.user_id,
            now,
        )
        await self.set_alarm()

    async def forget(self, chat_id: int, user_id: int):
        self.sql.exec(
            "DELETE FROM newcomers WHERE chat_id = ? AND user_id = ?",
            chat_id,
            user_id,
        )
        await self.set_alarm()

    async def forget_group(self, chat_id: int):
        self.sql.exec("DELETE FROM newcomers WHERE chat_id = ?", chat_id)
        await self.set_alarm()

    async def set_alarm(self, at: int | None = None):
        """
        Wake up for the next person, or at the given time.
        """
        if at is None:
            [row] = self.sql.exec(
                "SELECT MIN(due_at) AS at FROM newcomers"
            ).toArray()
            at = row["at"]
        if at is None:
            await self.storage.deleteAlarm()
        else:
            await self.storage.setAlarm(at * 1000)
