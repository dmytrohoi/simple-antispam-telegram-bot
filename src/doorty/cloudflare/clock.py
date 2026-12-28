__all__ = ("start", "tick")

import time
from collections.abc import Awaitable, Callable

PERIOD = 10 * 60  # seconds


async def start(storage):
    """
    Start now, but only if the clock does not work yet.
    """
    if not await storage.getAlarm():
        await storage.setAlarm(int(time.time() * 1000))


async def tick(storage, work: Callable[[], Awaitable[None]]):
    """
    Do the work, and again at the next full 10 minutes of the hour.
    """
    # Before the work, so that an error in it can't stop the clock
    await storage.setAlarm((int(time.time()) // PERIOD + 1) * PERIOD * 1000)
    await work()
