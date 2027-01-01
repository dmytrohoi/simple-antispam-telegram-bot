__all__ = ("Door",)

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

from loguru import logger

from doorty.additions import NEWCOMER_EVENTS, GroupEvent
from doorty.config import EVERYONE
from doorty.modules.groups import Groups

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.types import InlineKeyboardButton

    from doorty.config import Settings
    from doorty.house import House
    from doorty.modules.newcomers import Newcomers


@dataclass(frozen=True)
class Door:
    """
    One bot with everything it needs.

    Attributes:
        house: The place where the bot lives, with all other bots.
        bot: The bot itself.
        newcomers: People who wait at the door. None outside of a group, for
            example on a page.
        owner_id: Whose bot it is, None for the main one.

    """

    house: "House"
    bot: "Bot"
    newcomers: "Newcomers" = None  # type: ignore
    owner_id: int | None = None

    @property
    def settings(self) -> "Settings":
        """
        Get the settings, they are the same for all bots.
        """
        return self.house.settings

    @cached_property
    def groups(self) -> Groups:
        """
        Get groups of this bot.
        """
        return Groups(self.house.database, self.bot.id, self.settings)

    def can_add(self, user_id: int | None) -> bool:
        """
        Check if a person can add the bot to groups, nobody can by default.
        """
        if self.owner_id is not None:
            return user_id == self.owner_id
        administrators = self.settings.administrators
        return administrators == EVERYONE or user_id in administrators

    def get_buttons(self, language: str) -> "list[list[InlineKeyboardButton]]":
        """
        Get buttons that additions show under /start and /settings.
        """
        return [
            row
            for addition in self.house.additions
            for row in addition.get_buttons(self.house, language)
        ]

    async def tell(self, name: str, chat_id: int, **details):
        """
        Tell additions what happened. Their errors never stop the bot.
        """
        if name in NEWCOMER_EVENTS and self.newcomers.tells:
            return
        event = GroupEvent(name, chat_id, **details)
        for addition in self.house.additions:
            try:
                await addition.on_event(self, event)
            except Exception as e:
                logger.error(f"{type(addition).__name__} failed: {e}")
