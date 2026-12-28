__all__ = ("Addition", "GroupEvent")

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal

if TYPE_CHECKING:
    from aiogram.types import InlineKeyboardButton, MenuButtonWebApp
    from pydantic_settings import BaseSettings

    from doorty.door import Door
    from doorty.house import House
    from doorty.web import Request, Response


@dataclass(frozen=True)
class GroupEvent:
    """
    Something that happened in a group.

    Attributes:
        name: What happened. "failed" means that a silent person could not be
            removed, "started" that somebody pressed Start in a private chat.
        chat_id: The ID of the group, or of the private chat for "started".
        user_id: Whose rights changed ("admin"), or who added the bot
            ("group_added").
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
        "started",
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

    # Its own settings, House.read gives them. The deploy checks them too
    settings_type: "ClassVar[type[BaseSettings] | None]" = None
    # Does it have pages or a timer? Your own server does not have them yet
    needs_web: ClassVar[bool] = False
    # Is the profile of the main bot filled with "doorty profile"? Then the bot
    # does not write its descriptions when it connects
    has_profile: ClassVar[bool] = False

    async def on_event(self, door: "Door", event: GroupEvent):
        """
        Called after something has happened in a group.
        """

    async def is_blocked(self, house: "House", chat_id: int) -> bool:
        """
        Does the bot have to leave this group?
        """
        return False

    def get_buttons(
        self, house: "House", language: str
    ) -> "list[list[InlineKeyboardButton]]":
        """
        Get rows of buttons for the answers to /start and /settings.
        """
        return []

    def get_menu_button(self, house: "House") -> "MenuButtonWebApp | None":
        """
        Get the button next to the message field in a chat with the main bot.
        """

    # ---- bots besides the main one

    async def find_door(self, house: "House", bot_id: int) -> "Door | None":
        """
        Find a bot that this addition has brought.
        """

    def get_webhook_secret(self, house: "House", bot_id: int) -> str | None:
        """
        Get the secret that Telegram sends with updates of such bots.

        It is asked for every message, so do not look into the database here.
        """

    # ---- only with "needs_web"

    def get_address(self, house: "House") -> str | None:
        """
        Get the main address, if the addition has to know it.
        """

    async def on_request(
        self, house: "House", request: "Request"
    ) -> "Response | None":
        """
        Answer a request, None if the address is not from this addition.
        """

    async def on_timer(self, house: "House"):
        """
        Called every 10 minutes.
        """

    async def count_request(
        self, house: "House", bot_id: int | None, chat_id: int | None
    ):
        """
        Called for every request, the bot is None if it is not an update.
        """
