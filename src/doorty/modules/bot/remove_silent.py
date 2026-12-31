__all__ = ("remove_silent",)

import time
from typing import TYPE_CHECKING

from aiogram.utils.chat_member import ADMINS, is_chat_member
from loguru import logger

from doorty.utils.limits import get_limit_end
from doorty.utils.telegram_errors import TEMPORARY_ERRORS

if TYPE_CHECKING:
    from doorty.door import Door
    from doorty.modules.newcomers import Newcomer, NewcomerList

# Basic groups have IDs above this value
MAX_SUPERGROUP_ID = -1_000_000_000_000


async def remove_silent(door: "Door", newcomer: "Newcomer"):
    """
    Remove a person who did not press the button in time.

    The person is forgotten once there is a final result. After a temporary
    error of Telegram the timer of the platform calls it again.

    Args:
        door (Door): The bot and its storages, with the list itself.
        newcomer (Newcomer): The person.

    """
    bot = door.bot
    newcomers: NewcomerList = door.newcomers  # type: ignore
    chat_id, user_id = newcomer.chat_id, newcomer.user_id
    message_id = newcomer.message_id
    group = await door.groups.get(chat_id)

    logger.info(f"Kicking user {user_id} from chat {chat_id}")
    try:
        chat_member = await bot.get_chat_member(
            chat_id=chat_id,
            user_id=user_id,
        )
    except TEMPORARY_ERRORS as get_chat_member_exc:
        logger.warning(
            f"Error getting chat member {user_id}, will retry: "
            f"{get_chat_member_exc}"
        )
        await newcomers.retry(newcomer)
        return
    except Exception as get_chat_member_exc:
        logger.error(
            f"Failed to get chat member {user_id}: {get_chat_member_exc}"
        )
        await newcomers.finish(newcomer, "failed")
        await door.tell("failed", chat_id)
        return

    if not await newcomers.is_time_over(newcomer):
        logger.info(f"User {user_id} does not wait with this timer now")
        return

    # Removing would also delete a limit that an administrator set meanwhile
    limit_end = get_limit_end(chat_member)
    is_limited_by_admin = limit_end is not None and limit_end > (
        time.time() + group.longest_mute_time * 60
    )
    is_gone = not is_chat_member(chat_member)
    if is_limited_by_admin or is_gone or isinstance(chat_member, ADMINS):
        logger.info(f"User {user_id} left, is limited or is an admin now")
        await newcomers.finish(newcomer, "left" if is_gone else None)
        if is_gone:
            await door.tell("left", chat_id)
        if message_id is None:
            return
        try:
            await bot.delete_message(
                chat_id=chat_id,
                message_id=message_id,
            )
            logger.info(f"Message deleted: {message_id}")
        except Exception as delete_message_exc:
            logger.error(f"Failed to delete message: {delete_message_exc}")
        return

    is_supergroup = chat_id < MAX_SUPERGROUP_ID
    # Remove without a ban, also if the user never got the button or
    # was added by somebody else:
    # unban removes a current member but allows to join again.
    # In basic groups there are no bans, there the ban method only removes
    is_unban = is_supergroup and (
        message_id is None
        or newcomer.is_added
        or group.timeout_action == "remove"
    )
    try:
        if is_unban:
            await bot.unban_chat_member(chat_id=chat_id, user_id=user_id)
        else:
            await bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
        logger.info(f"User {user_id} kicked from chat {chat_id}")
    except TEMPORARY_ERRORS as kick_user_exc:
        logger.warning(
            f"Error kicking user {user_id}, will retry: {kick_user_exc}"
        )
        await newcomers.retry(newcomer)
        return
    except Exception as kick_user_exc:
        logger.error(f"Failed to kick user {user_id}: {kick_user_exc}")
        await newcomers.finish(newcomer, "failed")
        await door.tell("failed", chat_id)
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=group.texts.fill(
                    "kick_user_error_text",
                    user=chat_member.user.mention_html(),
                ),
            )
        except Exception as send_message_exc:
            logger.error(f"Failed to send message: {send_message_exc}")
        return

    is_ban = is_supergroup and not is_unban
    result = "banned" if is_ban else "removed"
    await newcomers.finish(newcomer, result)
    await door.tell(result, chat_id)
    if message_id is None:
        return

    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=group.texts.fill(
                "kicked_user_text",
                user=chat_member.user.mention_html(),
            ),
            reply_markup=None,
        )
        logger.info(f"Message edited: {message_id}")
    except Exception as edit_message_exc:
        logger.error(f"Failed to edit message: {edit_message_exc}")
