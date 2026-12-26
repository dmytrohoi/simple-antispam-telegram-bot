__all__ = ("can_ban", "can_change_settings")

from typing import TYPE_CHECKING

from aiogram.types import ChatMemberAdministrator, ChatMemberOwner
from loguru import logger

if TYPE_CHECKING:
    from aiogram import Bot


def can_ban(member) -> bool:
    """
    Check if a chat member can remove other members.
    """
    return isinstance(member, ChatMemberOwner) or (
        isinstance(member, ChatMemberAdministrator)
        and member.can_restrict_members
    )


async def can_change_settings(bot: "Bot", chat_id: int, user_id: int) -> bool:
    """
    Ask Telegram if a user can change settings of a group right now.

    Args:
        bot (Bot): The bot instance.
        chat_id (int): The ID of the group.
        user_id (int): The ID of the user.

    Returns:
        bool: True if the user can, False otherwise or if it is not known.

    """
    try:
        return can_ban(await bot.get_chat_member(chat_id, user_id))
    except Exception as e:
        logger.warning(f"Failed to check rights in chat {chat_id}: {e}")
        return False
