__all__ = ("router",)

from typing import TYPE_CHECKING

from aiogram import Bot, F, Router
from aiogram.types import ChatMemberUpdated
from aiogram.utils.chat_member import ADMINS, is_chat_member
from loguru import logger

from doorty.utils.rights import can_ban

from ..utils.settings_message import get_settings_button

if TYPE_CHECKING:
    from doorty.door import Door

router = Router(
    name="bot_member",
)


@router.my_chat_member(F.chat.type.in_({"group", "supergroup"}))
async def bot_member_handler(
    event: "ChatMemberUpdated",
    bot: "Bot",
    door: "Door",
):
    """
    Handle changes of the bot itself in a group: added, promoted, removed.

    Args:
        event (ChatMemberUpdated): The event object containing information
            about the bot before and after the change.
        bot (Bot): The bot instance.
        door (Door): The bot and its storages.

    """
    settings, groups = door.settings, door.groups
    chat_id = event.chat.id

    if not is_chat_member(event.new_chat_member):
        await door.newcomers.forget_group(chat_id)
        # Groups that the bot refused are not saved
        if await groups.is_known(chat_id):
            await groups.delete(chat_id)
            await door.tell("group_removed", chat_id)
        logger.info(f"Bot was removed from the chat with id: {chat_id}")
        return

    is_new = not is_chat_member(event.old_chat_member)

    if is_new and not door.can_add(event.from_user.id):
        logger.warning(
            f"User {event.from_user.id} is not an administrator, skipping..."
        )
        try:
            await event.answer(
                text=settings.text_templates.fill(
                    "invited_not_by_admin_text",
                    user=event.from_user.mention_html(),
                ),
            )
        except Exception as e:
            # The bot has to leave even if it is not allowed to write
            logger.error(f"Failed to send message: {e}")

        await bot.leave_chat(
            chat_id=chat_id,
        )
        logger.info("Bot left the chat")
        return

    # Telegram can repeat the update, additions have to know only once
    is_known = await groups.is_known(chat_id)
    await groups.save(chat_id, event.chat.title)
    if is_new:
        await groups.choose_language(chat_id, event.from_user.language_code)
        if not is_known:
            await door.tell(
                "group_added", chat_id, user_id=event.from_user.id
            )
        logger.info(f"Bot joined the chat with id: {chat_id}")

    is_ready = can_ban(event.new_chat_member)
    await door.tell("rights", chat_id, is_on=is_ready)
    if not is_new and is_ready == can_ban(event.old_chat_member):
        return

    group = await groups.get(chat_id)
    if is_ready:
        await event.answer(
            text=group.texts.fill(
                "invited_by_admin_text",
                user=event.from_user.mention_html(),
            ),
            reply_markup=get_settings_button(group),
        )
    else:
        await event.answer(text=group.texts.missing_rights_text)


@router.my_chat_member(F.chat.type == "channel")
async def bot_channel_handler(event: "ChatMemberUpdated", bot: "Bot"):
    """
    Leave channels, there is nobody to check.
    """
    if is_chat_member(event.new_chat_member):
        await bot.leave_chat(chat_id=event.chat.id)
        logger.info("Bot left the channel")


@router.chat_member(
    F.func(
        lambda event: isinstance(event.old_chat_member, ADMINS)
        != isinstance(event.new_chat_member, ADMINS)
    )
)
async def administrators_handler(event: "ChatMemberUpdated", door: "Door"):
    """
    Tell additions who can change settings, the base bot always asks Telegram.
    """
    if event.new_chat_member.user.is_bot:
        return
    await door.tell(
        "admin",
        event.chat.id,
        user_id=event.new_chat_member.user.id,
        is_on=isinstance(event.new_chat_member, ADMINS),
    )
