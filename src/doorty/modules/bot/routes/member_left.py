__all__ = ("router",)

from typing import TYPE_CHECKING

from loguru import logger

from aiogram import Bot, Router
from aiogram.types import (
    ChatMemberUpdated,
)
from aiogram.filters.chat_member_updated import ChatMemberUpdatedFilter
from aiogram.filters import IS_MEMBER, IS_NOT_MEMBER

if TYPE_CHECKING:
    from doorty.door import Door


router = Router(
    name="member_left",
)


@router.chat_member(ChatMemberUpdatedFilter(IS_MEMBER >> IS_NOT_MEMBER))
async def member_left_handler(
    event: "ChatMemberUpdated",
    bot: "Bot",
    door: "Door",
):
    """
    Handle member left event.

    Args:
        event (ChatMemberUpdated): The event object containing information
            about the member who left.
        bot (Bot): The bot instance.
        door (Door): The bot and its storages.

    """
    chat_id, user_id = event.chat.id, event.new_chat_member.user.id
    logger.info(f"Member left: {user_id}")

    if event.from_user.id == bot.id:
        logger.info("Removed by this bot, kick job does the cleanup")
        return

    newcomer = await door.newcomers.get(chat_id, user_id)
    if not newcomer:
        logger.info("The person did not wait, skipping...")
        return

    await door.newcomers.forget(chat_id, user_id)
    await door.tell("left", chat_id)

    message_id = newcomer.message_id
    if message_id is None:
        logger.info("No welcome message to remove")
        return

    is_message_deleted = False
    try:
        is_message_deleted = await bot.delete_message(
            chat_id=chat_id,
            message_id=message_id,
        )
        logger.info(f"Message deleted: {message_id}")
    except Exception as e:
        logger.error(f"Failed to delete message: {e}")

    if not is_message_deleted:
        group = await door.groups.get(chat_id)
        try:
            await bot.edit_message_text(
                text=group.texts.fill(
                    "user_left_text",
                    user=event.old_chat_member.user.mention_html(),
                ),
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=None,
            )
            logger.info(f"Message edited: {message_id}")
        except Exception as e:
            logger.error(f"Failed to edit message: {e}")
