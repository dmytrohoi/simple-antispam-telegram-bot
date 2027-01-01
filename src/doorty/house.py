__all__ = ("House",)

from abc import ABC, abstractmethod
from collections.abc import Sequence
from functools import cached_property
from typing import TYPE_CHECKING

from loguru import logger

from doorty.door import Door

if TYPE_CHECKING:
    from aiogram import Bot
    from pydantic_settings import BaseSettings

    from doorty.additions import Addition
    from doorty.config import Settings
    from doorty.database import Database
    from doorty.web import Response, Web


class House(ABC):
    """
    The place where all bots live, every platform makes its own.

    The main bot is the one from the settings. Additions can bring other ones.
    """

    def __init__(
        self,
        settings: "Settings",
        database: "Database",
        additions: "Sequence[Addition]" = (),
        web: "Web | None" = None,
    ):
        self.settings = settings
        self.database = database
        self.additions = additions
        # None if this platform has no pages
        self.web = web
        # What /connect answers for each address, and until when
        self.connected: dict[str, tuple[float, Response]] = {}
        self._read: dict[type, BaseSettings] = {}

    @abstractmethod
    def make_bot(self, token: str) -> "Bot":
        """
        Make a bot that can talk to Telegram on this platform.
        """

    @cached_property
    def main(self) -> Door:
        """
        Get the main bot, it remembers its name after the first question.
        """
        token = self.settings.telegram.token.get_secret_value()
        return Door(self, self.make_bot(token))

    async def find_door(self, bot_id: int) -> Door | None:
        """
        Find a bot of this house.
        """
        if bot_id == self.main.bot.id:
            return self.main
        for addition in self.additions:
            if door := await addition.find_door(self, bot_id):
                return door
        return None

    def read[T: BaseSettings](self, settings_type: type[T]) -> T:
        """
        Get settings of an addition, they are read only once.
        """
        if settings_type not in self._read:
            self._read[settings_type] = settings_type()
        return self._read[settings_type]  # type: ignore

    # ---- where Telegram sends updates

    def get_webhook_path(self, bot_id: int) -> str:
        """
        Get the path for updates of a bot.
        """
        path = self.settings.telegram.webhook_path
        return path if bot_id == self.main.bot.id else f"{path}/{bot_id}"

    def get_webhook_secret(self, bot_id: int) -> str | None:
        """
        Get the secret for updates of a bot, None if there can't be such one.
        """
        if bot_id == self.main.bot.id:
            return self.settings.telegram.webhook_secret
        for addition in self.additions:
            if secret := addition.get_webhook_secret(self, bot_id):
                return secret
        return None

    def get_address(self) -> str | None:
        """
        Get the main address, None if it is the one that was opened.
        """
        for addition in self.additions:
            if address := addition.get_address(self):
                return address
        return None

    # ---- additions. Their errors never stop the main work

    async def is_blocked(self, chat_id: int) -> bool:
        """
        Do the bots have to leave this group?
        """
        for addition in self.additions:
            try:
                if await addition.is_blocked(self, chat_id):
                    return True
            except Exception as e:
                logger.error(f"{type(addition).__name__} failed: {e}")
        return False
