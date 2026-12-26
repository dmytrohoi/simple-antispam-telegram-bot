__all__ = ("router",)

from aiogram import Bot, F, Router
from aiogram.types import ChatMemberUpdated
from aiogram.utils.chat_member import ADMINS, is_chat_member
from loguru import logger

from doorty.config.config import ApplicationSettings
from doorty.modules.groups import GroupsApp
from doorty.modules.scheduler import SchedulerApp

from doorty.utils.rights import can_ban
from ..utils.settings_message import get_settings_button

router = Router(
    name="bot_member",
)


@router.my_chat_member(F.chat.type.in_({"group", "supergroup"}))
async def bot_member_handler(
    event: "ChatMemberUpdated",
    bot: "Bot",
):
    """
    Handle changes of the bot itself in a group: added, promoted, removed.

    Args:
        event (ChatMemberUpdated): The event object containing information
            about the bot before and after the change.
        bot (Bot): The bot instance.

    """
    settings = ApplicationSettings()  # type: ignore
    groups = GroupsApp()
    chat_id = event.chat.id

    if not is_chat_member(event.new_chat_member):
        SchedulerApp().cancel_group_jobs(chat_id)
        groups.delete(chat_id)
        logger.info(f"Bot was removed from the chat with id: {chat_id}")
        return

    is_new = not is_chat_member(event.old_chat_member)

    if (
        is_new
        and settings.administrators
        and event.from_user.id not in settings.administrators
    ):
        logger.warning(
            f"User {event.from_user.id} is not an administrator, skipping..."
        )
        try:
            await event.answer(
                text=settings.text_templates.invited_not_by_admin_text.format(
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

    groups.save_group(chat_id, event.chat.title)
    if is_new:
        groups.choose_language(chat_id, event.from_user.language_code)
        logger.info(f"Bot joined the chat with id: {chat_id}")

    is_ready = can_ban(event.new_chat_member)
    if is_ready:
        try:
            admins = await bot.get_chat_administrators(chat_id)
            groups.set_admins(
                chat_id,
                (x.user.id for x in admins if not x.user.is_bot),
            )
        except Exception as e:
            logger.error(f"Failed to get administrators: {e}")

    if not is_new and is_ready == can_ban(event.old_chat_member):
        return

    group = groups.get(chat_id)
    if is_ready:
        await event.answer(
            text=group.texts.invited_by_admin_text.format(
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
async def administrators_handler(event: "ChatMemberUpdated"):
    """
    Remember who may change settings, the rights are checked later.
    """
    if event.new_chat_member.user.is_bot:
        return
    GroupsApp().set_admin(
        event.chat.id,
        event.new_chat_member.user.id,
        isinstance(event.new_chat_member, ADMINS),
    )
