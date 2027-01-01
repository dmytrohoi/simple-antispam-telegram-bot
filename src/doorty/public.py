"""
The public bot: the same base bot with both additions.

It is deployed separately, see public.jsonc. The base bot does not import this
file, so it does not change.
"""

__all__ = ("doorty",)

from doorty.additions import Addition
from doorty.additions.dashboard import Dashboard
from doorty.additions.multi_bots import MultiBots
from doorty.bot import doorty


class PublicProfile(Addition):
    """Its texts are in profile.py, "doorty profile" sends them."""

    has_profile = True


doorty.use(Dashboard(), MultiBots(), PublicProfile())
