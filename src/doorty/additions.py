__all__ = ("Addition", "GroupEvent")

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from doorty.door import Door


@dataclass(frozen=True)
class GroupEvent:
    """
    Something that happened in a group.

    Attributes:
        name: What happened. "failed" means that a silent person could not be
            removed.
        chat_id: The ID of the group.
        user_id: Whose rights changed, only for "admin".
        is_on: Is the person an administrator now ("admin"), can the bot
            remove people now ("rights").
        new_chat_id: The new ID, only for "group_moved".

    """

    name: Literal[
        "joined",
        "confirmed",
        "left",
        "removed",
        "banned",
        "failed",
        "group_added",
        "group_removed",
        "group_moved",
        "rights",
        "admin",
    ]
    chat_id: int
    user_id: int | None = None
    is_on: bool | None = None
    new_chat_id: int | None = None


class Addition:
    """
    Something that can be applied to the base bot, see doorty/bot.py.

    The base bot works without additions and does not know their names. It
    only calls these methods, so an addition replaces the ones it needs.
    """

    async def on_event(self, door: "Door", event: GroupEvent):
        """
        Called after something has happened in a group.
        """
