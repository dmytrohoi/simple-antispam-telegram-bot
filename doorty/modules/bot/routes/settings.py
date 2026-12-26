__all__ = ("router",)

import re
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from loguru import logger
from pydantic import ValidationError

from doorty.config import ApplicationSettings
from doorty.config.models.templates_uk import UKRAINIAN_TEMPLATES
from doorty.modules.groups import GroupsApp
from doorty.modules.groups.models import GroupSettingsUpdate
from doorty.utils.rights import can_change_settings

from ..utils.settings_message import SettingsCallback, get_settings_message

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.filters import CommandObject
    from aiogram.types import CallbackQuery, Message


router = Router(
    name="settings",
)
IS_GROUP = F.chat.type.in_({"group", "supergroup"})


async def is_allowed(event: "Message", bot: "Bot") -> bool:
    """
    Check if the author of a command can change settings of the group.
    """
    if event.sender_chat:
        # Anonymous administrators write on behalf of the group itself
        return event.sender_chat.id == event.chat.id
    if not event.from_user:
        return False
    return await can_change_settings(bot, event.chat.id, event.from_user.id)


@router.message(IS_GROUP, F.migrate_to_chat_id)
async def group_migration_handler(event: "Message"):
    """
    Keep settings when a group becomes a supergroup.
    """
    GroupsApp().move(event.chat.id, event.migrate_to_chat_id)
    logger.info(f"Group {event.chat.id} is now {event.migrate_to_chat_id}")


@router.message(IS_GROUP, Command("settings"))
async def settings_command_handler(event: "Message", bot: "Bot"):
    """
    Show settings of the group to administrators.
    """
    if not await is_allowed(event, bot):
        logger.info("Settings are not shown, not an administrator")
        return

    groups = GroupsApp()
    groups.save_group(event.chat.id, event.chat.title)
    if not event.sender_chat and event.from_user:
        groups.set_admin(event.chat.id, event.from_user.id, True)
    await event.answer(**get_settings_message(groups.get(event.chat.id)))


@router.message(IS_GROUP, CommandStart(deep_link=True))
async def group_start_handler(
    event: "Message",
    bot: "Bot",
    command: "CommandObject",
):
    """
    Use the time from the link on the site: ?startgroup=m10 is 10 minutes.
    """
    match = re.fullmatch(r"m(\d{1,2})", command.args or "")
    if not match or not await is_allowed(event, bot):
        return

    try:
        changes = GroupSettingsUpdate(remove_user_after=int(match[1]))
    except ValidationError:
        return

    groups = GroupsApp()
    groups.save_group(event.chat.id, event.chat.title)
    if not event.sender_chat:
        groups.change(event.chat.id, changes)
    # else: Telegram does not say who an anonymous administrator is, so their
    # right to change settings can't be checked. The buttons below do it
    await event.answer(**get_settings_message(groups.get(event.chat.id)))


@router.message(F.chat.type == "private", CommandStart())
async def private_start_handler(event: "Message", bot: "Bot"):
    """
    Explain what the bot does and offer to add it to a group.
    """
    settings = ApplicationSettings()  # type: ignore
    user = event.from_user
    is_ukrainian = (
        settings.default_settings.language
        or (
            user.language_code
            if user and not settings.text_templates.model_fields_set
            else None
        )
    ) == "uk"
    texts = UKRAINIAN_TEMPLATES if is_ukrainian else settings.text_templates

    keyboard = None
    if not settings.administrators or (
        user and user.id in settings.administrators
    ):
        username = (await bot.me()).username
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(
                    text=texts.add_to_group_button_text,
                    url=(
                        f"https://t.me/{username}"
                        "?startgroup&admin=restrict_members"
                    ),
                ),
            ]],
        )
    await event.answer(texts.private_start_text, reply_markup=keyboard)


@router.callback_query(SettingsCallback.filter())
async def settings_button_handler(
    event: "CallbackQuery",
    bot: "Bot",
    callback_data: SettingsCallback,
):
    """
    Change one setting and show the result in the same message.
    """
    if not event.message:
        return

    chat = event.message.chat
    groups = GroupsApp()
    group = groups.get(chat.id)

    if not await can_change_settings(bot, chat.id, event.from_user.id):
        await event.answer(
            group.texts.settings_not_allowed_text,
            show_alert=True,
        )
        return

    if callback_data.name == "close":
        await event.answer()
        await bot.delete_message(chat.id, event.message.message_id)
        return

    if callback_data.name != "open":
        try:
            changes = GroupSettingsUpdate.model_validate(
                {callback_data.name: callback_data.value}
            )
        except ValidationError:
            logger.warning("Unknown setting or value")
            await event.answer()
            return
        groups.change(chat.id, changes)
        logger.info(f"Settings changed in chat {chat.id}: {callback_data}")

    await event.answer()
    new_group = groups.get(chat.id)
    if callback_data.name != "open" and new_group == group:
        # Telegram refuses to edit a message without changes
        return
    await bot.edit_message_text(
        chat_id=chat.id,
        message_id=event.message.message_id,
        **get_settings_message(new_group),
    )
