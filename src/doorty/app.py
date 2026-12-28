__all__ = ("Doorty",)

from typing import TYPE_CHECKING

from aiogram import Dispatcher
from aiogram.utils.chat_member import is_chat_member
from loguru import logger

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
        if self.additions and await self.leave_if_blocked(door, update):
            return
        await self.dispatcher.feed_update(door.bot, update, door=door)

    @staticmethod
    async def leave_if_blocked(door: "Door", update: "Update") -> bool:
        """
        Leave a group that an addition does not want to guard.
        """
        event = update.event
        chat = getattr(getattr(event, "message", None) or event, "chat", None)
        if chat is None or not await door.house.is_blocked(chat.id):
            return False
        message = update.message
        if message and message.migrate_to_chat_id:
            # The block has to move with the group
            await door.tell(
                "group_moved",
                chat.id,
                new_chat_id=message.migrate_to_chat_id,
            )
        change = update.my_chat_member
        if change and not is_chat_member(change.new_chat_member):
            # The bot is not there any more
            return False
        try:
            await door.bot.leave_chat(chat.id)
        except Exception as e:
            logger.warning(f"The blocked group is not left: {e}")
        return True
