__all__ = ("set_up",)

from typing import TYPE_CHECKING

from aiogram.methods import (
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
    from aiogram import Bot

    from doorty.config import Settings


async def set_up(bot: "Bot", settings: "Settings", webhook_url: str):
    """
    Tell Telegram where to send updates and how to show the bot.

    Args:
        bot (Bot): The bot instance.
        settings (Settings): The settings of the bot.
        webhook_url (str): The address for updates.

    """
    if not settings.administrators:
        logger.warning(
            "Nobody can add the bot to groups, doorty_administrators is empty"
        )

    telegram = settings.telegram
    result = await bot.set_webhook(
        url=webhook_url,
        secret_token=telegram.webhook_secret,
        allowed_updates=[
            "chat_member",
            "my_chat_member",
            "callback_query",
            # Only commands are used, see routes/settings.py
            "message",
        ],
    )
    logger.info(f"Webhook set: {result} to {webhook_url}")

    looks = [
        SetMyShortDescription(
            short_description=telegram.info.short_description,
        ),
        SetMyDescription(description=telegram.info.description),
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
