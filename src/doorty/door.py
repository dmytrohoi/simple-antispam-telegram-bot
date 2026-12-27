__all__ = ("Door",)

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from loguru import logger

from doorty.additions import Addition, GroupEvent
from doorty.config import EVERYONE

if TYPE_CHECKING:
    from aiogram import Bot

    from doorty.config import Settings
    from doorty.modules.groups import Groups
    from doorty.modules.newcomers import Newcomers


@dataclass(frozen=True)
class Door:
    """One bot with everything it needs, every platform makes its own."""

    bot: "Bot"
    settings: "Settings"
    groups: "Groups"
    newcomers: "Newcomers"
    additions: Sequence[Addition] = ()

    def can_add(self, user_id: int | None) -> bool:
        """
        Check if a person can add the bot to groups, nobody can by default.
        """
        administrators = self.settings.administrators
        return administrators == EVERYONE or user_id in administrators

    async def tell(self, name: str, chat_id: int, **details):
        """
        Tell additions what happened. Their errors never stop the bot.
        """
        event = GroupEvent(name, chat_id, **details)
        for addition in self.additions:
            try:
                await addition.on_event(self, event)
            except Exception as e:
                logger.error(f"{type(addition).__name__} failed: {e}")
