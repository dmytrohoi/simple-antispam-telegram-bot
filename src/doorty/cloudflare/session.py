__all__ = ("FetchSession",)

from urllib.parse import urlencode

from aiogram.exceptions import TelegramNetworkError
from js import AbortController, clearTimeout, setTimeout
from loguru import logger
from workers import fetch

from doorty.utils.telegram_errors import SafeSession

# Telegram usually answers in less than a second. Sometimes a call gets stuck
# for a minute, and Telegram does not accept answers to buttons so late
TIME_LIMIT = 8  # seconds
# A message that has come although its answer is lost would be sent once more by
# others, so there is more time for the answer
MESSAGE_TIME_LIMIT = 25
# A second removal can fail or remove a person who has just come back.
# remove_silent.py looks at the person before it tries again
ONLY_ONCE = ("sendMessage", "banChatMember", "unbanChatMember")


class FetchSession(SafeSession):
    """Calls Telegram with fetch, a Worker has no sockets for aiohttp."""

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise NotImplementedError("The bot does not download files")
        yield b""

    async def make_request(self, bot, method, timeout=None):
        name = method.__api_method__
        try:
            return await self._ask(bot, method, timeout)
        except TelegramNetworkError as e:
            if name in ONLY_ONCE:
                raise
            logger.warning(f"{name} is sent again: {e.message}")
        return await self._ask(bot, method, timeout)

    async def _ask(self, bot, method, timeout):
        limit = TIME_LIMIT
        if method.__api_method__ == "sendMessage":
            limit = MESSAGE_TIME_LIMIT
        files = {}
        values = {
            name: self.prepare_value(value, bot=bot, files=files)
            for name, value in method.model_dump(warnings=False).items()
        }
        controller = AbortController.new()
        timer = setTimeout(
            controller.abort.bind(controller),
            int(timeout or limit) * 1000,
        )
        try:
            response = await fetch(
                self.api.api_url(token=bot.token, method=method.__api_method__),
                method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                body=urlencode(
                    {k: v for k, v in values.items() if v is not None}
                ),
                signal=controller.signal,
            )
            content = await response.text()
        except Exception as e:
            # Without the original error, its text can have the bot token
            raise TelegramNetworkError(
                method=method, message=f"No answer: {type(e).__name__}"
            ) from None
        finally:
            # A timer that still waits keeps the Durable Object awake, and
            # Cloudflare counts this time. AbortSignal.timeout can't be stopped
            clearTimeout(timer)
        return self.check_response(
            bot=bot,
            method=method,
            status_code=response.status,
            content=content,
        ).result
