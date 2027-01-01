__all__ = ("Newcomer", "NewcomerList", "Newcomers")

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from typing import ClassVar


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
    """People who wait at the door, for updates from Telegram."""

    # Does the list itself tell additions what has happened to newcomers? Then
    # Door.tell does not do it
    tells: ClassVar[bool] = False

    @abstractmethod
    async def start(
        self, newcomer: Newcomer, minutes: int
    ) -> Newcomer | None:
        """
        Remember a person who has just come, and start their time.

        Returns:
            Newcomer | None: What is known already if Telegram has repeated the
                update. Nothing is changed if this person has the button.

        """

    @abstractmethod
    async def add_button(
        self, newcomer: Newcomer, message_id: int, minutes: int
    ) -> bool:
        """
        Remember the message with the button, and start the time once more.

        Returns:
            bool: False if the person does not wait any more.

        """

    @abstractmethod
    async def take(
        self, chat_id: int, user_id: int, reason: str | None = None
    ) -> Newcomer | None:
        """
        Stop the time of a person and forget them.

        Args:
            chat_id (int): The ID of the group.
            user_id (int): The ID of the person.
            reason (str | None): What has happened to them, if additions have
                to know it: the same name as for Door.tell.

        Returns:
            Newcomer | None: What was known, None if they did not wait.

        """

    @abstractmethod
    async def forget_group(self, chat_id: int):
        """
        Stop the time of everybody in a group.
        """


class NewcomerList(Newcomers):
    """The list itself, people are removed from the group with it."""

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
        Forget a person.
        """

    async def start(
        self, newcomer: Newcomer, minutes: int
    ) -> Newcomer | None:
        known = await self.get(newcomer.chat_id, newcomer.user_id)
        if known and known.joined_at != newcomer.joined_at:
            # The person left and came again
            known = None
        if known is None or known.message_id is None:
            await self.save(newcomer, minutes)
        return known

    async def add_button(
        self, newcomer: Newcomer, message_id: int, minutes: int
    ) -> bool:
        if not await self.is_waiting(newcomer):
            return False
        await self.save(replace(newcomer, message_id=message_id), minutes)
        return True

    async def take(
        self, chat_id: int, user_id: int, reason: str | None = None
    ) -> Newcomer | None:
        newcomer = await self.get(chat_id, user_id)
        if newcomer:
            await self.forget(chat_id, user_id)
        return newcomer

    async def finish(self, newcomer: Newcomer, reason: str | None = None):
        """
        Forget a person after the removal, the reason is like in "take".

        They can come again before Telegram has answered. Then they wait once
        more, and that stays.
        """
        known = await self.get(newcomer.chat_id, newcomer.user_id)
        if known and known.joined_at == newcomer.joined_at:
            await self.forget(newcomer.chat_id, newcomer.user_id)

    async def is_waiting(self, newcomer: Newcomer) -> bool:
        """
        Check that nothing has changed meanwhile: the person has not left,
        pressed the button or come again.
        """
        return await self.get(newcomer.chat_id, newcomer.user_id) == newcomer

    async def is_time_over(self, newcomer: Newcomer) -> bool:
        """
        Check right before the removal that the person still has to go.
        """
        return await self.is_waiting(newcomer)
