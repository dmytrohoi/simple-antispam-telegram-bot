__all__ = ("SettingsCallback", "get_settings_button", "get_settings_message")

from typing import TYPE_CHECKING

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

if TYPE_CHECKING:
    from doorty.modules.groups import GroupSettings

MINUTES = (1, 2, 5, 10, 30)
LANGUAGE_NAMES = {"en": "English", "uk": "Українська"}


class SettingsCallback(CallbackData, prefix="settings"):
    """Button of the settings message: a setting and its new value."""

    name: str
    value: str = ""


def get_settings_button(group: "GroupSettings") -> InlineKeyboardMarkup:
    """
    Create a keyboard with one button that opens settings.
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(
                text=group.texts.settings_button_text,
                callback_data=SettingsCallback(name="open").pack(),
            ),
        ]],
    )


def get_settings_message(
    group: "GroupSettings",
    more_buttons: "list[list[InlineKeyboardButton]]",
) -> dict:
    """
    Create the text and the keyboard of the settings message.
    """
    texts = group.texts
    actions = {
        "remove": texts.settings_remove_text,
        "ban": texts.settings_ban_text,
    }

    def button(name: str, value: str | int, text: str):
        is_current = str(getattr(group, name)) == str(value)
        return InlineKeyboardButton(
            text=f"✅ {text}" if is_current else text,
            callback_data=SettingsCallback(name=name, value=str(value)).pack(),
        )

    return {
        "text": texts.fill(
            "settings_text",
            minutes=group.remove_user_after,
            action=actions[group.timeout_action],
        ),
        "reply_markup": InlineKeyboardMarkup(
            inline_keyboard=[
                [button("remove_user_after", x, str(x)) for x in MINUTES],
                *([button("timeout_action", *x)] for x in actions.items()),
                [button("language", *x) for x in LANGUAGE_NAMES.items()],
                *more_buttons,
                [
                    InlineKeyboardButton(
                        text=texts.settings_close_text,
                        callback_data=SettingsCallback(name="close").pack(),
                    ),
                ],
            ],
        ),
    }
