__all__ = ("SqliteDatabase",)

from pathlib import Path

import aiosqlite

from doorty.database import Database

MIGRATIONS = Path(__file__).parent.parent / "migrations"


class SqliteDatabase(Database):
    """A file on the disk."""

    def __init__(self, connection: aiosqlite.Connection):
        self.connection = connection

    @classmethod
    async def open(cls, file_name: str, bot_id: int) -> "SqliteDatabase":
        """
        Open the file and create or update its tables.

        Args:
            file_name (str): The path of the file.
            bot_id (int): The bot that settings without a bot belong to.

        """
        Path(file_name).parent.mkdir(exist_ok=True, parents=True)
        connection = await aiosqlite.connect(file_name, isolation_level=None)
        connection.row_factory = aiosqlite.Row
        database = cls(connection)
        try:
            await database.migrate(bot_id)
        except BaseException:
            await database.close()
            raise
        return database

    async def run(self, sql: str, *values) -> list[dict]:
        async with self.connection.execute(sql, values) as cursor:
            return [dict(row) for row in await cursor.fetchall()]

    async def migrate(self, bot_id: int):
        """
        Run new files from doorty/migrations, each of them only once.
        """
        await self.run(
            "CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY)"
        )
        done = {x["name"] for x in await self.run("SELECT * FROM migrations")}
        before = after = ""
        if not done and await self.run("PRAGMA table_info(groups)"):
            # The first version had one bot and no migrations
            before = "ALTER TABLE groups RENAME TO groups_of_one_bot;"
            after = (
                "INSERT INTO groups SELECT "
                f"{int(bot_id)}, chat_id, title, remove_user_after, "
                "timeout_action, language FROM groups_of_one_bot;"
            )
        for file in sorted(MIGRATIONS.glob("*.sql")):
            if file.name in done:
                continue
            await self.connection.executescript(
                f"BEGIN; {before} {file.read_text()} {after} "
                f"INSERT INTO migrations VALUES ('{file.name}'); COMMIT;"
            )
            before = after = ""

    async def close(self):
        """
        Close the file.
        """
        await self.connection.close()
