__all__ = ("TEMPORARY_ERRORS",)

from aiogram.exceptions import (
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
