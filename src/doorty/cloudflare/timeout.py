__all__ = ("timeout",)

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from js import clearTimeout, setTimeout
from pyodide.ffi import create_proxy


@asynccontextmanager
async def timeout(seconds: float) -> AsyncIterator[asyncio.Timeout]:
    """
    Do the same as asyncio.timeout, but leave no timer behind.

    In a Worker Python only ignores its timers that are not needed any more,
    it can't stop them. Until their end they keep the Durable Object awake, and
    Cloudflare counts this time.
    """
    async with asyncio.timeout(None) as limit:
        stop = create_proxy(lambda: limit.reschedule(0))
        timer = setTimeout(stop, int(seconds * 1000))
        try:
            yield limit
        finally:
            clearTimeout(timer)
            stop.destroy()
