__all__ = ("router",)

import re
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from loguru import logger
from pydantic import ValidationError

from doorty.config.models.templates_uk import UKRAINIAN_TEMPLATES
from doorty.modules.groups import GroupSettingsUpdate
from doorty.utils.rights import can_change_settings

from ..utils.settings_message import SettingsCallback, get_settings_message
from .confirm_btn import has_button

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.filters import CommandObject
    from aiogram.types import CallbackQuery, User

    from doorty.door import Door
    from doorty.modules.groups import GroupSettings


router = Router(
    name="settings",
)
IS_GROUP = F.chat.type.in_({"group", "supergroup"})


def get_message(door: "Door", group: "GroupSettings") -> dict:
    """
    Create the settings message with buttons of additions.
    """
    return get_settings_message(group, door.get_buttons(group.language))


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

    if (
        door.owner_id is not None
        and not door.can_add(user.id if user else None)
        and not await door.groups.is_known(chat.id)
    ):
        # It could be there before its owner connected it
        logger.info("Settings are not shown, only the owner can start here")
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
    await event.answer(**get_message(door, group))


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
    await event.answer(**get_message(door, group))


class TrialCallback(CallbackData, prefix="trial"):
    """Button of the door that everybody can try in a private chat."""


async def get_start(
    bot: "Bot", door: "Door", user: "User | None", is_open: bool = False
) -> dict:
    """
    Create the answer to /start: the door to try, or what to do next.

    Args:
        bot (Bot): The bot instance.
        door (Door): The bot and its storages.
        user (User | None): Who tries the door.
        is_open (bool): Is the button of the door already pressed?

    """
    settings, own = door.settings, door.settings.text_templates
    language = settings.default_settings.language
    is_ukrainian = (language or (user and user.language_code)) == "uk"
    # What a group shows, and the words around it in the person's language
    welcome = around = UKRAINIAN_TEMPLATES if is_ukrainian else own
    if is_ukrainian and not language and own.model_fields_set:
        welcome = own
        around = UKRAINIAN_TEMPLATES.model_copy(
            update={x: getattr(own, x) for x in own.model_fields_set}
        )

    buttons = []
    can_add = door.can_add(user.id if user else None)
    if can_add:
        username = (await bot.me()).username
        buttons.append([
            InlineKeyboardButton(
                text=around.add_to_group_button_text,
                url=(
                    f"https://t.me/{username}"
                    "?startgroup&admin=restrict_members"
                ),
            ),
        ])
    if is_open:
        minutes = settings.default_settings.remove_user_after
        parts = [
            around.fill(
                "trial_done_text",
                UKRAINIAN_TEMPLATES if is_ukrainian else None,
                minutes=minutes,
            )
        ]
        if can_add:
            parts.append(around.private_start_text)
        buttons += door.get_buttons("uk" if is_ukrainian else "en")
    else:
        parts = [
            around.trial_text,
            welcome.fill(
                "welcome_message_text",
                user=user.mention_html() if user else "",
            ),
        ]
        buttons.insert(0, [
            InlineKeyboardButton(
                text=welcome.confirm_button_text,
                callback_data=TrialCallback().pack(),
            ),
        ])
    return {
        "text": "\n\n".join(parts),
        "reply_markup": (
            InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
        ),
    }


@router.message(F.chat.type == "private", CommandStart())
async def private_start_handler(event: "Message", bot: "Bot", door: "Door"):
    """
    Let the person try the door like a new member of a group.
    """
    await event.answer(**await get_start(bot, door, event.from_user))
    await door.tell("started", event.chat.id)


@router.callback_query(TrialCallback.filter())
async def trial_button_handler(
    event: "CallbackQuery", bot: "Bot", door: "Door"
):
    """
    Open the door that is tried and tell what to do next.
    """
    try:
        await event.answer()
    except Exception as e:
        # E.g. the click is too old, the door still has to open
        logger.error(f"Failed to answer callback query: {e}")
    message = event.message
    # Modified apps can send any data for any message, also in a group
    if (
        not isinstance(message, Message)
        or message.chat.type != "private"
        or not has_button(message, event.data)
    ):
        return
    try:
        await message.edit_text(
            **await get_start(bot, door, event.from_user, is_open=True)
        )
    except Exception as e:
        logger.error(f"The door that is tried does not open: {e}")


async def stop_waiting(event: "CallbackQuery"):
    """
    Answer a press. It can be too late for that, but the message still changes.
    """
    try:
        await event.answer()
    except Exception as e:
        logger.warning(f"The press is not answered: {e}")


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
        await stop_waiting(event)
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

    await stop_waiting(event)
    new_group = await door.groups.get(chat.id)
    if callback_data.name != "open" and new_group == group:
        # Telegram refuses to edit a message without changes
        return
    await bot.edit_message_text(
        chat_id=chat.id,
        message_id=event.message.message_id,
        **get_message(door, new_group),
    )
