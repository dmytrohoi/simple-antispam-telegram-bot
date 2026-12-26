__all__ = ("get_limit_end", "is_same_limit")

import time
from math import inf

from aiogram.types import ChatMemberRestricted

SAME_LIMIT_MARGIN = 60  # seconds


def get_limit_end(member) -> float | None:
    """
    Get the time when limits of a chat member end.

    Args:
        member (ChatMember): The chat member.

    Returns:
        float | None: Unix time, infinity for limits without an end,
            None if there are no limits.

    """
    if not isinstance(member, ChatMemberRestricted):
        return None
    end = member.until_date.timestamp()
    if end == 0:
        # This is how Telegram says "forever"
        return inf
    return end if end > time.time() else None


def is_same_limit(end: float, mute_end: int | None) -> bool:
    """
    Check if limits that end at this time are the mute set by this bot.
    """
    return mute_end is not None and abs(end - mute_end) <= SAME_LIMIT_MARGIN
