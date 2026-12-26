__all__ = ("router",)

import asyncio
import time
from datetime import UTC, datetime, timedelta
from loguru import logger

from aiogram import Bot, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import (
    ChatMemberUpdated,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.utils.chat_member import ADMINS
from aiogram.filters.chat_member_updated import ChatMemberUpdatedFilter
from aiogram.filters import IS_MEMBER, IS_NOT_MEMBER

from apscheduler.triggers.interval import IntervalTrigger

from doorty.config.config import ApplicationSettings
from doorty.modules.groups import GroupSettings, GroupsApp
from doorty.modules.scheduler import SchedulerApp
from doorty.modules.scheduler.routes import kick_user_job
from doorty.utils.limits import get_limit_end
from doorty.utils.telegram_errors import TEMPORARY_ERRORS

from ..utils.verify_user_callback import VerifyUserCallback
from ..utils.kick_user_job_id_generator import get_kick_user_job_id


router = Router(
    name="member_join",
)

SEND_ATTEMPTS = 3
SEND_RETRY_DELAY = 2  # seconds
SEND_RETRY_MAX_DELAY = 30  # seconds


async def send_welcome_message(
    event: "ChatMemberUpdated",
    group: "GroupSettings",
) -> "Message | None":
    """
    Send the message with the confirm button, retry on temporary errors.

    Args:
        event (ChatMemberUpdated): The join event.
        group (GroupSettings): The settings of the group.

    Returns:
        Message | None: The sent message, None if it could not be sent.

    """
    user = event.new_chat_member.user
    for attempt in range(1, SEND_ATTEMPTS + 1):
        try:
            return await event.answer(
                text=group.texts.welcome_message_text.format(
                    user=user.mention_html(),
                ),
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[
                        InlineKeyboardButton(
                            text=group.texts.confirm_button_text,
                            callback_data=VerifyUserCallback(
                                user_id=user.id
                            ).pack()
                        ),
                    ]],
                ),
            )
        except TEMPORARY_ERRORS as e:
            logger.warning(f"Welcome message attempt {attempt} failed: {e}")
            if attempt == SEND_ATTEMPTS:
                break
            delay = SEND_RETRY_DELAY
            if isinstance(e, TelegramRetryAfter):
                delay = min(e.retry_after, SEND_RETRY_MAX_DELAY)
            await asyncio.sleep(delay)
        except Exception as e:
            logger.error(f"Welcome message rejected: {e}")
            break

    return None


@router.chat_member(ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
async def member_join_handler(
    event: "ChatMemberUpdated",
    bot: "Bot",
):
    """
    Handle member join event.

    Args:
        event (ChatMemberUpdated): The event object containing information
            about the member who joined.
        bot (Bot): The bot instance.

    """
    settings = ApplicationSettings()  # type: ignore
    group = GroupsApp().get(event.chat.id)
    scheduler = SchedulerApp()

    logger.info(f"New member: {event.new_chat_member.user.id}")

    if event.new_chat_member.user.is_bot:
        logger.info("Member is a bot, skipping...")
        return

    if isinstance(event.new_chat_member, ADMINS):
        # Handle new member
        logger.info("Member is admin, skipping...")
        return

    limit_end = get_limit_end(event.old_chat_member)
    if limit_end and limit_end > time.time() + group.longest_mute_time * 60:
        # Leaving and joining again must not replace this limit
        logger.info("Member is limited by an administrator, skipping...")
        return

    # The end of the mute that the button may lift. An earlier limit could be
    # set by an administrator, then the mute has to end by itself
    mute_end: int | None = None
    if settings.default_settings.additional_delay_for_permissions:
        until_date = event.date + timedelta(
            minutes=group.restore_permissions_time,
        )
        if limit_end is None:
            mute_end = int(until_date.timestamp())
        else:
            until_date = max(until_date, datetime.fromtimestamp(limit_end, UTC))
        try:
            result = await bot.restrict_chat_member(
                chat_id=event.chat.id,
                user_id=event.new_chat_member.user.id,
                permissions=ChatPermissions(
                    can_send_messages=False,
                    can_send_media_messages=False,
                    can_send_polls=False,
                    can_send_other_messages=False,
                    can_add_web_page_previews=False,
                    can_change_info=False,
                    can_invite_users=False,
                    can_pin_messages=False,
                    can_manage_chat=False,
                ),
                until_date=until_date,
            )
            logger.info(f"User access has been restricted: {result}")
        except Exception as e:
            logger.error(f"Failed to restrict user: {e}")

    job_id = get_kick_user_job_id(
        chat_id=event.chat.id,
        user_id=event.new_chat_member.user.id,
    )

    def schedule_kick(message_id: int | None):
        scheduler.schedule_job(
            job_id=job_id,
            func=kick_user_job,
            kwargs={
                "chat_id": event.chat.id,
                "user_id": event.new_chat_member.user.id,
                "message_id": message_id,
                "mute_end": mute_end,
                # They did not ask to join, so do not ban them for silence
                "is_added": event.from_user.id != event.new_chat_member.user.id,
            },
            trigger=IntervalTrigger(
                minutes=group.remove_user_after,
            ),
        )

    # Schedule the kick first, so the user is checked even if the welcome
    # message cannot be sent or the bot stops in between
    schedule_kick(message_id=None)

    new_message = await send_welcome_message(event, group)
    if not new_message:
        logger.error(
            f"No welcome message for user {event.new_chat_member.user.id}, "
            "the user will be removed without a ban"
        )
        return
    logger.info(f"Welcome message sent: {new_message.message_id}")

    if not scheduler.get_job(job_id):
        # The user left while the message was being sent
        logger.info("Job is already cancelled, removing welcome message")
        try:
            await new_message.delete()
        except Exception as e:
            logger.error(f"Failed to delete message: {e}")
        return

    schedule_kick(message_id=new_message.message_id)
