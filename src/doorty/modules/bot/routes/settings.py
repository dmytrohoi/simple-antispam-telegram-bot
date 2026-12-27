__all__ = ("router",)

import re
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from loguru import logger
from pydantic import ValidationError

from doorty.config.models.templates_uk import UKRAINIAN_TEMPLATES
from doorty.modules.groups import GroupSettingsUpdate
from doorty.utils.rights import can_change_settings

from ..utils.settings_message import SettingsCallback, get_settings_message

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.filters import CommandObject
    from aiogram.types import CallbackQuery, Message

    from doorty.door import Door


router = Router(
    name="settings",
)
IS_GROUP = F.chat.type.in_({"group", "supergroup"})


async def open_group(event: "Message", door: "Door") -> bool:
    """
    Remember the group if the author of a command can change its settings.

    Returns:
        bool: False if the command has to be ignored.

    """
    chat, user = event.chat, event.from_user
    if event.sender_chat:
        # Anonymous administrators write on behalf of the group itself
        is_allowed = event.sender_chat.id == chat.id
    else:
        is_allowed = user is not None and await can_change_settings(
            door.bot, chat.id, user.id
        )
    if not is_allowed:
        logger.info("Settings are not shown, not an administrator")
        return False

    # The group can be new here: after an update from the first version, or
    # after a move from another platform
    await door.groups.save(chat.id, chat.title)
    if not event.sender_chat and user:
        await door.tell("admin", chat.id, user_id=user.id, is_on=True)
    return True


@router.message(IS_GROUP, F.migrate_to_chat_id)
async def group_migration_handler(event: "Message", door: "Door"):
    """
    Keep settings when a group becomes a supergroup.
    """
    await door.groups.move(event.chat.id, event.migrate_to_chat_id)
    # There is nobody to remove under the old ID
    await door.newcomers.forget_group(event.chat.id)
    await door.tell(
        "group_moved",
        event.chat.id,
        new_chat_id=event.migrate_to_chat_id,
    )
    logger.info(f"Group {event.chat.id} is now {event.migrate_to_chat_id}")


@router.message(IS_GROUP, Command("settings"))
async def settings_command_handler(event: "Message", door: "Door"):
    """
    Show settings of the group to administrators.
    """
    if not await open_group(event, door):
        return
    group = await door.groups.get(event.chat.id)
    await event.answer(**get_settings_message(group))


@router.message(IS_GROUP, CommandStart(deep_link=True))
async def group_start_handler(
    event: "Message",
    door: "Door",
    command: "CommandObject",
):
    """
    Use the time from the link on the site: ?startgroup=m10 is 10 minutes.
    """
    match = re.fullmatch(r"m(\d{1,2})", command.args or "")
    if not match:
        return
    try:
        changes = GroupSettingsUpdate(remove_user_after=int(match[1]))
    except ValidationError:
        return

    if not await open_group(event, door):
        return
    if not event.sender_chat:
        await door.groups.change(event.chat.id, changes)
    # else: Telegram does not say who an anonymous administrator is, so their
    # right to change settings can't be checked. The buttons below do it
    group = await door.groups.get(event.chat.id)
    await event.answer(**get_settings_message(group))


@router.message(F.chat.type == "private", CommandStart())
async def private_start_handler(event: "Message", bot: "Bot", door: "Door"):
    """
    Explain what the bot does and offer to add it to a group.
    """
    settings = door.settings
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
    if door.can_add(user.id if user else None):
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
    door: "Door",
    callback_data: SettingsCallback,
):
    """
    Change one setting and show the result in the same message.
    """
    if not event.message:
        return

    chat = event.message.chat
    group = await door.groups.get(chat.id)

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
        await door.groups.change(chat.id, changes)
        logger.info(f"Settings changed in chat {chat.id}: {callback_data}")

    await event.answer()
    new_group = await door.groups.get(chat.id)
    if callback_data.name != "open" and new_group == group:
        # Telegram refuses to edit a message without changes
        return
    await bot.edit_message_text(
        chat_id=chat.id,
        message_id=event.message.message_id,
        **get_settings_message(new_group),
    )
