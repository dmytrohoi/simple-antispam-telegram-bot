__all__ = ("kick_user_job",)

import sys
import time

from loguru import logger

from aiogram.utils.chat_member import is_chat_member

from doorty.modules.groups import GroupsApp
from doorty.modules.scheduler.app import SchedulerApp
from doorty.utils.limits import get_limit_end
from doorty.utils.telegram_errors import TEMPORARY_ERRORS

# Basic groups have IDs above this value
MAX_SUPERGROUP_ID = -1_000_000_000_000

# Checks saved before the rename to Doorty look for the job under this name
sys.modules.setdefault(
    "sastb.modules.scheduler.routes.kick_user", sys.modules[__name__]
)


async def kick_user_job(
    chat_id: int,
    user_id: int,
    message_id: int | None,
    mute_end: int | None = None,
    is_added: bool = False,
):
    """
    Remove a user who did not confirm in time from the chat.

    The job is repeated by its interval trigger, so it cancels itself once
    there is a final result. Only temporary Telegram errors leave it active.

    Args:
        chat_id (int): The ID of the chat.
        user_id (int): The ID of the user to be kicked.
        message_id (int | None): The ID of the welcome message to be edited,
            None if the message could not be sent.
        mute_end (int | None): The end of the mute that the button may lift,
            it is used only by the button.
        is_added (bool): Somebody else added the user to the chat.

    """
    from doorty.modules.bot import BotApp
    from doorty.modules.bot.utils.kick_user_job_id_generator import (
        get_kick_user_job_id,
    )

    bot = BotApp().bot
    scheduler = SchedulerApp()
    group = GroupsApp().get(chat_id)
    job_id = get_kick_user_job_id(chat_id=chat_id, user_id=user_id)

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
        return
    except Exception as get_chat_member_exc:
        logger.error(
            f"Failed to get chat member {user_id}: {get_chat_member_exc}"
        )
        scheduler.cancel_job(job_id)
        return

    # Removing would also delete a limit that an administrator set meanwhile
    limit_end = get_limit_end(chat_member)
    is_limited_by_admin = limit_end is not None and limit_end > (
        time.time() + group.longest_mute_time * 60
    )
    if is_limited_by_admin or not is_chat_member(chat_member):
        logger.info(f"User {user_id} already left or is limited by an admin")
        scheduler.cancel_job(job_id)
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

    try:
        is_supergroup = chat_id < MAX_SUPERGROUP_ID
        if is_supergroup and (
            message_id is None or is_added or group.timeout_action == "remove"
        ):
            # Remove without a ban, also if the user never got the button or
            # was added by somebody else:
            # unban removes a current member but allows to join again
            await bot.unban_chat_member(chat_id=chat_id, user_id=user_id)
        else:
            # In basic groups it only removes, there are no bans in them
            await bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
        logger.info(f"User {user_id} kicked from chat {chat_id}")
    except TEMPORARY_ERRORS as kick_user_exc:
        logger.warning(
            f"Error kicking user {user_id}, will retry: {kick_user_exc}"
        )
        return
    except Exception as kick_user_exc:
        logger.error(f"Failed to kick user {user_id}: {kick_user_exc}")
        scheduler.cancel_job(job_id)
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=group.texts.kick_user_error_text.format(
                    user=chat_member.user.mention_html(),
                ),
            )
        except Exception as send_message_exc:
            logger.error(f"Failed to send message: {send_message_exc}")
        return

    scheduler.cancel_job(job_id)
    if message_id is None:
        return

    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=group.texts.kicked_user_text.format(
                user=chat_member.user.mention_html(),
            ),
            reply_markup=None,
        )
        logger.info(f"Message edited: {message_id}")
    except Exception as edit_message_exc:
        logger.error(f"Failed to edit message: {edit_message_exc}")
