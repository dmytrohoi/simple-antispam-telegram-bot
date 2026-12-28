__all__ = ("router",)

import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from loguru import logger

from aiogram import F, Router
from aiogram.types import ChatPermissions, InaccessibleMessage, Message

from doorty.utils.limits import get_limit_end, is_same_limit

from ..utils.verify_user_callback import VerifyUserCallback

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.types import CallbackQuery

    from doorty.door import Door


router = Router(
    name="confirm_btn",
)

SHOWN_LIMIT = 24 * 60 * 60  # seconds, only the time is shown, not the day


def has_button(message: "Message", data: str) -> bool:
    """
    Check if a message has the button with this data.
    """
    keyboard = message.reply_markup
    return keyboard is not None and any(
        button.callback_data == data
        for row in keyboard.inline_keyboard
        for button in row
    )


async def lift_mute(
    bot: "Bot",
    chat_id: int,
    user_id: int,
    mute_end: int | None,
) -> float | None:
    """
    Lift the mute that the bot set, but not a limit of an administrator.

    Args:
        bot (Bot): The bot instance.
        chat_id (int): The ID of the chat.
        user_id (int): The ID of the user.
        mute_end (int | None): When the mute of the bot ends, None if it
            must not be lifted.

    Returns:
        float | None: When the user can write if the mute is still there,
            None if the user can write now or it is not known.

    """
    try:
        limit_end = get_limit_end(await bot.get_chat_member(chat_id, user_id))
        if limit_end is None:
            return None
        if not is_same_limit(limit_end, mute_end):
            logger.info("The limit was not set by this mute, keeping it")
            is_soon = limit_end < time.time() + SHOWN_LIMIT
            return limit_end if is_soon else None

        # Restore only send messages permission
        # and set a timeout for 60 seconds
        # after which the user will be able to use all default permissions
        # NOTE: Telegram makes a restriction permanent if it ends in less than
        #       30 seconds, so keep a safe margin here
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=ChatPermissions(
                can_send_messages=True,
            ),
            until_date=datetime.now(UTC) + timedelta(seconds=60),
        )
        logger.info("User permissions restored successfully")
        return None
    except Exception as e:
        logger.error(f"Failed to restore user permissions: {e}")
        return mute_end


@router.callback_query(VerifyUserCallback.filter(F.action == "confirm"))
async def confirm_btn_click_handler(
    event: "CallbackQuery",
    bot: "Bot",
    door: "Door",
):
    """
    Handle the confirmation button click event.

    Args:
        event (CallbackQuery): The callback query event.
        bot (Bot): The bot instance.
        door (Door): The bot and its storages.

    """
    logger.info(f"Confirm button clicked by: {event.from_user.id}")

    if not event.data:
        logger.warning("No data found in callback query")
        return

    callback_data = VerifyUserCallback.unpack(event.data)

    if not event.message or isinstance(event.message, InaccessibleMessage):
        logger.warning("No message found in callback query")
        return

    chat_id, user_id = event.message.chat.id, event.from_user.id
    group = await door.groups.get(chat_id)

    if callback_data.user_id != event.from_user.id:
        logger.warning(
            f"User ID mismatch: {callback_data.user_id} "
            f"!= {event.from_user.id}",
        )
        await event.answer(
            group.texts.button_click_user_id_mismatch_text,
            show_alert=True,
        )
        return

    if not has_button(event.message, event.data):
        # Modified apps can send any data for any message, so without this
        # check they could take the button away from another person
        logger.warning("The message does not have this button")
        await event.answer()
        return

    # Forgotten before any other request, so the timer can't remove the person
    newcomer = await door.newcomers.get(chat_id, user_id)
    await door.newcomers.forget(chat_id, user_id)
    mute_end = newcomer.mute_end if newcomer else None

    try:
        await event.answer(
            group.texts.button_click_confirmed_member_text,
            show_alert=True,
        )
    except Exception as e:
        # E.g. the click is too old, permissions still have to be restored
        logger.error(f"Failed to answer callback query: {e}")

    access_time = await lift_mute(bot, chat_id, user_id, mute_end)
    additional_text = ""
    if access_time is not None:
        access_dt = datetime.fromtimestamp(access_time, UTC)
        additional_text = (
            group.texts.fill(
                "additional_text_for_permissions",
                access_dt=access_dt.strftime("%H:%M:%S"),
            )
        )

    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=event.message.message_id,
            reply_markup=None,
            text=group.texts.fill(
                "confirmed_member_text",
                user=event.from_user.mention_html(),
            ) + additional_text,
        )
        logger.info("Message edited successfully")
    except Exception as e:
        logger.error(f"Failed to edit message: {e}")

    if newcomer:
        await door.tell("confirmed", chat_id)
