"""
Things that can be applied to the base bot.

Only the common part is imported here, so the base bot never loads additions
that it does not use.
"""

__all__ = (
    "NEWCOMER_EVENTS",
    "Addition",
    "GroupEvent",
    "Job",
    "NewcomerEvent",
)

from .base import (
    NEWCOMER_EVENTS,
    Addition,
    GroupEvent,
    Job,
    NewcomerEvent,
)
