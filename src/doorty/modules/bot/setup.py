__all__ = ("UPDATES", "set_up")

from typing import TYPE_CHECKING

from aiogram.methods import (
    SetChatMenuButton,
    SetMyCommands,
    SetMyDefaultAdministratorRights,
    SetMyDescription,
    SetMyShortDescription,
)
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    ChatAdministratorRights,
)
from loguru import logger

if TYPE_CHECKING:
    from doorty.door import Door

UPDATES = [
    "chat_member",
    "my_chat_member",
    "callback_query",
    # Only commands are used, see routes/settings.py
    "message",
]


async def set_up(door: "Door", address: str):
    """
    Tell Telegram where to send updates and how to show the bot.

    Args:
        door (Door): The bot.
        address (str): The address of the platform, without a path.

    """
    bot, house = door.bot, door.house
    is_main = door.owner_id is None
    if is_main and not door.settings.administrators:
        logger.warning(
            "Nobody can add the bot to groups, doorty_administrators is empty"
        )

    webhook_url = f"{address.rstrip('/')}{house.get_webhook_path(bot.id)}"
    result = await bot.set_webhook(
        url=webhook_url,
        secret_token=house.get_webhook_secret(bot.id),
        allowed_updates=UPDATES,
    )
    logger.info(f"Webhook set: {result} to {webhook_url}")

    looks = []
    if is_main and not any(x.has_profile for x in house.additions):
        # Other people write about their bots themselves
        info = door.settings.telegram.info
        looks += [
            SetMyShortDescription(short_description=info.short_description),
            SetMyDescription(description=info.description),
        ]
    if is_main:
        looks += [
            SetChatMenuButton(menu_button=button)
            for x in house.additions
            if (button := x.get_menu_button(house))
        ]
    looks += [
        SetMyDefaultAdministratorRights(
            rights=ChatAdministratorRights(
                # Required permissions
                can_restrict_members=True,
                # Other to False
                is_anonymous=False,
                can_manage_chat=False,
                can_delete_messages=False,
                can_manage_video_chats=False,
                can_promote_members=False,
                can_change_info=False,
                can_invite_users=False,
                can_post_stories=False,
                can_edit_stories=False,
                can_delete_stories=False,
                can_send_welcome_messages=False,
            ),
        ),
    ]
    for language_code, text in (
        (None, "Settings of this group"),
        ("uk", "Налаштування цієї групи"),
    ):
        looks.append(
            SetMyCommands(
                commands=[BotCommand(command="settings", description=text)],
                scope=BotCommandScopeAllChatAdministrators(),
                language_code=language_code,
            )
        )
    for method in looks:
        name = type(method).__name__
        try:
            logger.info(f"{name}: {await bot(method)}")
        except Exception as e:
            # The bot works without it. Telegram limits these requests if the
            # bot is started often
            logger.warning(f"{name} failed: {e}")
