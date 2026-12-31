__all__ = ("TEMPORARY_ERRORS", "SafeSession")

from aiogram.client.session.base import BaseSession
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)

# Errors after which the same request may succeed later
TEMPORARY_ERRORS = (
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)


class SafeSession(BaseSession):
    """Understands pages with errors that Telegram sends if it is down."""

    def check_response(self, bot, method, status_code, content):
        try:
            return super().check_response(bot, method, status_code, content)
        except ClientDecodeError as e:
            if status_code < 500:
                # Errors go to the log, and the text of this one would have
                # the whole answer, with names of people
                raise ClientDecodeError(
                    e.message, ValueError(type(e.original).__name__), "hidden"
                ) from None
            raise TelegramServerError(
                method=method, message=f"HTTP {status_code}"
            ) from None
