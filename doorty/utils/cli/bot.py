__all__ = ("start_bot",)

from loguru import logger

from doorty.config.config import ApplicationSettings
from doorty.modules.bot import BotApp
from doorty.modules.groups import GroupsApp


async def start_bot():
    """
    Start the bot.
    """
    settings = ApplicationSettings()  # type: ignore

    with logger.contextualize(
        module="bot",
    ):
        logger.info("Starting bot...")

        GroupsApp(config=settings.groups)
        bot = BotApp(
            config=settings.telegram,
        )
        logger.info("Bot initialized successfully.")

        await bot.start()
