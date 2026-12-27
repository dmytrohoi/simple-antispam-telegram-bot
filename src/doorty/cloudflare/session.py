__all__ = ("FetchSession",)

from urllib.parse import urlencode

from aiogram.exceptions import TelegramNetworkError
from js import AbortController, clearTimeout, setTimeout
from workers import fetch

from doorty.utils.telegram_errors import SafeSession


class FetchSession(SafeSession):
    """Calls Telegram with fetch, a Worker has no sockets for aiohttp."""

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise NotImplementedError("The bot does not download files")
        yield b""

    async def make_request(self, bot, method, timeout=None):
        files = {}
        values = {
            name: self.prepare_value(value, bot=bot, files=files)
            for name, value in method.model_dump(warnings=False).items()
        }
        controller = AbortController.new()
        timer = setTimeout(
            controller.abort.bind(controller),
            int(timeout or self.timeout) * 1000,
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
