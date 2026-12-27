__all__ = ("Newcomer", "Newcomers")

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class Newcomer:
    """
    A person who has not pressed the button yet.

    Attributes:
        chat_id: The ID of the group.
        user_id: The ID of the person.
        message_id: The message with the button, None if it was not sent.
        mute_end: The end of the mute that the button may lift.
        is_added: Somebody else added the person, so there is never a ban.
        joined_at: When the person joined, None if it is not known.

    """

    chat_id: int
    user_id: int
    message_id: int | None = None
    mute_end: int | None = None
    is_added: bool = False
    joined_at: int | None = None


class Newcomers(ABC):
    """People who wait at the door, and their timers."""

    @abstractmethod
    async def get(self, chat_id: int, user_id: int) -> Newcomer | None:
        """
        Find a person who waits.
        """

    @abstractmethod
    async def save(self, newcomer: Newcomer, minutes: int):
        """
        Remember a person and start their time from the beginning.
        """

    @abstractmethod
    async def retry(self, newcomer: Newcomer):
        """
        Try to remove the person again later.
        """

    @abstractmethod
    async def forget(self, chat_id: int, user_id: int):
        """
        Stop the timer of a person.
        """

    @abstractmethod
    async def forget_group(self, chat_id: int):
        """
        Stop all timers of a group.
        """

    async def is_waiting(self, newcomer: Newcomer) -> bool:
        """
        Check that nothing has changed meanwhile: the person has not left or
        pressed the button, and the time has not started again.
        """
        return await self.get(newcomer.chat_id, newcomer.user_id) == newcomer
