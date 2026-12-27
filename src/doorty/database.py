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
