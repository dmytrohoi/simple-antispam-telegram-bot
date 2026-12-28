__all__ = ("router",)

import asyncio
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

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

from doorty.modules.newcomers import Newcomer
from doorty.utils.limits import get_limit_end
from doorty.utils.telegram_errors import TEMPORARY_ERRORS

from ..utils.verify_user_callback import VerifyUserCallback

if TYPE_CHECKING:
    from doorty.door import Door
    from doorty.modules.groups import GroupSettings


router = Router(
    name="member_join",
)

# Joins that are being handled right now
in_progress: set[tuple] = set()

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
                text=group.texts.fill(
                    "welcome_message_text",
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
    door: "Door",
):
    """
    Handle member join event.

    Args:
        event (ChatMemberUpdated): The event object containing information
            about the member who joined.
        bot (Bot): The bot instance.
        door (Door): The bot and its storages.

    """
    chat_id, user_id = event.chat.id, event.new_chat_member.user.id
    joined_at = int(event.date.timestamp())

    logger.info(f"New member: {user_id}")

    if event.new_chat_member.user.is_bot:
        logger.info("Member is a bot, skipping...")
        return

    if isinstance(event.new_chat_member, ADMINS):
        # Handle new member
        logger.info("Member is admin, skipping...")
        return

    # Telegram repeats an update if it did not get an answer
    key = (bot.id, chat_id, user_id, joined_at)
    waiting = await door.newcomers.get(chat_id, user_id)
    is_repeated = waiting is not None and waiting.joined_at == joined_at
    if key in in_progress or (is_repeated and waiting.message_id is not None):
        logger.info("Member already gets the button, skipping...")
        return

    in_progress.add(key)
    try:
        await stop_at_the_door(event, bot, door, is_repeated)
    finally:
        in_progress.discard(key)


async def stop_at_the_door(
    event: "ChatMemberUpdated",
    bot: "Bot",
    door: "Door",
    is_repeated: bool,
):
    """
    Mute a new member, send the button and start the time.

    Args:
        event (ChatMemberUpdated): The join event.
        bot (Bot): The bot instance.
        door (Door): The bot and its storages.
        is_repeated (bool): The bot stopped during this join, finish it.

    """
    chat_id, user_id = event.chat.id, event.new_chat_member.user.id
    group = await door.groups.get(chat_id)
    limit_end = get_limit_end(event.old_chat_member)
    if limit_end and limit_end > time.time() + group.longest_mute_time * 60:
        # Leaving and joining again must not replace this limit
        logger.info("Member is limited by an administrator, skipping...")
        await door.newcomers.forget(chat_id, user_id)
        return

    # The end of the mute that the button may lift. An earlier limit could be
    # set by an administrator, then the mute has to end by itself
    mute_end: int | None = None
    # Not from the time of the event: it can be old, and Telegram makes a mute
    # that ends in the past permanent
    until_date = datetime.now(UTC) + timedelta(
        minutes=group.restore_permissions_time,
    )
    if limit_end is not None:
        until_date = max(until_date, datetime.fromtimestamp(limit_end, UTC))
    elif group.additional_delay:
        mute_end = int(until_date.timestamp())

    newcomer = Newcomer(
        chat_id=chat_id,
        user_id=user_id,
        mute_end=mute_end,
        # They did not ask to join, so do not ban them for silence
        is_added=event.from_user.id != user_id,
        joined_at=int(event.date.timestamp()),
    )
    # Saved first, so the user is checked even if a request below fails or the
    # bot stops in between
    await door.newcomers.save(newcomer, group.remove_user_after)

    if group.additional_delay:
        try:
            result = await bot.restrict_chat_member(
                chat_id=chat_id,
                user_id=user_id,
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

    if not is_repeated:
        # After the mute, because additions can be slow
        await door.tell("joined", chat_id)

    new_message = await send_welcome_message(event, group)
    if not new_message:
        logger.error(
            f"No welcome message for user {user_id}, "
            "the user will be removed without a ban"
        )
    else:
        logger.info(f"Welcome message sent: {new_message.message_id}")
        if not await door.newcomers.is_waiting(newcomer):
            # The user left while the message was being sent
            logger.info("Member already left, removing welcome message")
            try:
                await new_message.delete()
            except Exception as e:
                logger.error(f"Failed to delete message: {e}")
            return

        # The time to answer starts when the button is there
        await door.newcomers.save(
            replace(newcomer, message_id=new_message.message_id),
            group.remove_user_after,
        )
