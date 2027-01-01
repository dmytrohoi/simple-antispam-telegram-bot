__all__ = (
    "NEWCOMER_EVENTS",
    "Addition",
    "GroupEvent",
    "Job",
    "NewcomerEvent",
)

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal, NamedTuple

from loguru import logger

if TYPE_CHECKING:
    from aiogram.types import InlineKeyboardButton, MenuButtonWebApp
    from pydantic_settings import BaseSettings

    from doorty.door import Door
    from doorty.house import House
    from doorty.web import Request, Response

# Everybody who joins has one more of them at the end. On Cloudflare additions
# get these events together, see Addition.on_events
NEWCOMER_EVENTS = ("joined", "confirmed", "left", "removed", "banned", "failed")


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


class NewcomerEvent(NamedTuple):
    """
    What happened to a newcomer, without the person.

    Attributes:
        time: When it happened, Unix time.
        bot_id: The bot that guards the group.
        chat_id: The ID of the group.
        name: One of NEWCOMER_EVENTS.

    """

    time: int
    bot_id: int
    chat_id: int
    name: str


@dataclass(frozen=True)
class Job:
    """
    Work that starts again and again.

    Attributes:
        name: The clock remembers the next time by this name, so it is
            different for every job of all additions.
        run: The work. It returns True if something is left to do, then it
            starts again soon, and not after the whole period. It is the same
            after an error, and if it needs more than 30 seconds: so do only
            a part of a long work.
        period: Seconds between two starts.
        offset: Seconds from the beginning of a period to the start. Days
            begin at midnight UTC, weeks on Thursday, like Unix time.

    """

    name: str
    run: "Callable[[House], Awaitable[bool | None]]"
    period: int
    offset: int = 0

    def __post_init__(self):
        if self.period < 1:
            raise ValueError(f"{self.name} needs a period")

    def get_next(self, now: float) -> int:
        """
        Get the next time to start, later than now.
        """
        number = (int(now) - self.offset) // self.period + 1
        return number * self.period + self.offset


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

    async def on_events(
        self, house: "House", events: "Sequence[NewcomerEvent]"
    ):
        """
        Called with everything that has happened to newcomers of all bots since
        the last time, usually once a minute. Only on Cloudflare: your own
        server calls on_event at once.

        Without a change it calls on_event for each of them, and gets only a few
        in a run. The door does not have the list of people there. Replace it if
        events can be saved or sent together: that is faster, and Cloudflare
        limits how much a bot can write. After an error the same events come
        again. After 45 seconds they do not, nobody knows then what is done.
        """
        doors = {}
        for event in events:
            bot_id = event.bot_id
            try:
                if bot_id not in doors:
                    doors[bot_id] = await house.find_door(bot_id)
                if door := doors[bot_id]:
                    await self.on_event(
                        door, GroupEvent(event.name, event.chat_id)
                    )
            except Exception as e:
                # Only this one is lost, the others must not come twice
                logger.error(f"{type(self).__name__} failed: {e}")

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

    def get_jobs(self) -> "Sequence[Job]":
        """
        Get work that starts again and again.
        """
        return ()

    async def count_request(
        self, house: "House", bot_id: int | None, chat_id: int | None
    ):
        """
        Called for every request, the bot is None if it is not an update.
        """
