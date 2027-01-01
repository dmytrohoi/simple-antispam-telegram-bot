__all__ = ("kick_user_job",)

import sys

from doorty.modules.bot.remove_silent import remove_silent
from doorty.modules.newcomers import Newcomer

# Checks saved before the rename to Doorty look for the job under this name
sys.modules.setdefault(
    "sastb.modules.scheduler.routes.kick_user", sys.modules[__name__]
)


async def kick_user_job(**kwargs):
    """
    Remove a user who did not confirm in time from the chat.

    Jobs are saved on the disk with the path to this function, so do not move
    or rename it. The job is repeated by its interval trigger.

    Args:
        kwargs: Fields of the newcomer.

    """
    from doorty.server.app import Server

    if Server.door:
        await remove_silent(Server.door, Newcomer(**kwargs))
