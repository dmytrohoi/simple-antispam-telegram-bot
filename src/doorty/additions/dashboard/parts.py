__all__ = ("DashboardPart", "get_parts")

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from doorty.house import House
    from doorty.web import Request, Response

    from .login import Session


class DashboardPart(ABC):
    """What another addition can add to the dashboard."""

    @abstractmethod
    async def get_me(self, house: "House", session: "Session") -> dict:
        """
        Get values for the answer to "GET me".
        """

    @abstractmethod
    async def answer_api(
        self,
        house: "House",
        request: "Request",
        session: "Session",
        route: tuple[str, ...],
    ) -> "Response | None":
        """
        Answer a request like ("DELETE", "bots", "5"), None if it is not ours.
        """

    @abstractmethod
    async def get_bot_ids(self, house: "House", user_id: int) -> list[int]:
        """
        Get bots of a person, they see everything about them.
        """

    @abstractmethod
    async def get_bots(
        self, house: "House", limit: int, offset: int
    ) -> list[dict]:
        """
        Get all bots for the owner of the service: id, username, is_working.
        """

    @abstractmethod
    async def get_connected(
        self, house: "House", bot_ids: list[int]
    ) -> list[int]:
        """
        Get which of these bots are still here.
        """

    @abstractmethod
    async def block(self, house: "House", target: str) -> bool:
        """
        Block what the owner of the service typed, False if it is unknown.
        """


def get_parts(house: "House") -> list[DashboardPart]:
    """
    Get additions that have something on the dashboard.
    """
    return [x for x in house.additions if isinstance(x, DashboardPart)]
