__all__ = ("Doorty",)

from typing import TYPE_CHECKING

from aiogram import Dispatcher

from doorty.modules.bot import routes

if TYPE_CHECKING:
    from aiogram.types import Update

    from doorty.additions import Addition
    from doorty.door import Door


class Doorty:
    """The base bot. It is the same on every platform."""

    def __init__(self):
        self.additions: list[Addition] = []
        self.dispatcher = Dispatcher(disable_fsm=True)
        self.dispatcher.include_routers(
            routes.bot_member_handler,
            routes.confirm_btn_handler,
            routes.member_join_handler,
            routes.member_left_handler,
            routes.settings_handler,
        )

    def use(self, *additions: "Addition"):
        """
        Apply additions.
        """
        self.additions.extend(additions)

    async def feed(self, door: "Door", update: "Update"):
        """
        Handle an update from Telegram.
        """
        await self.dispatcher.feed_update(door.bot, update, door=door)
