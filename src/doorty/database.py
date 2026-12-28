__all__ = ("Database",)

from abc import ABC, abstractmethod


class Database(ABC):
    """The database of a platform. All of them understand SQL of SQLite."""

    @abstractmethod
    async def run(self, sql: str, *values) -> list[dict]:
        """
        Run one statement and return its rows.

        Args:
            sql (str): The statement with "?" in place of values.
            values: The values.

        """

    async def batch(self, *statements: tuple) -> list[list[dict]]:
        """
        Run several statements: ("SELECT ?", 1), ("DELETE FROM x",).

        A platform can do it faster and in one transaction.
        """
        return [await self.run(*x) for x in statements]
