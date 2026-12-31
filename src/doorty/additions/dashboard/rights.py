"""
Who can ban users in a group, for the two lists of the page.

One list needs up to 40 questions to Telegram, and a person can ask for it 120
times a minute. Then Telegram would soon refuse everything that the bot does,
also in groups of others. So the lists use an answer again for a minute.

Only the lists do it. Before a group is opened or changed, Telegram is asked
every time.
"""

__all__ = ("Rights", "can_ban_now")

import asyncio
import time
from typing import TYPE_CHECKING

from loguru import logger

from doorty.utils.rights import can_ban

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from doorty.door import Door
    from doorty.house import House

USE_TIME = 60  # seconds
# Telegram has not answered, so it is asked again soon
RETRY_TIME = 15
# Telegram has two attempts to answer, each one has 8 seconds
ASK_TIME = 20

# The bot, the group, who needs the rights, and what the bot has heard about
# its own. So it is a new question as soon as it hears about a change: without
# rights Telegram can refuse to say something about people too
type Question = tuple[int, int, int, tuple]


async def can_ban_now(
    door: "Door", chat_id: int, user_id: int
) -> tuple[bool | None, float]:
    """
    Ask Telegram if somebody can ban users now.

    Returns:
        The answer, None if it is not known, and for how many seconds a list
        can use it.

    """
    try:
        member = await door.bot.get_chat_member(chat_id, user_id)
        return can_ban(member), USE_TIME
    except Exception as e:
        logger.warning(f"Rights are not checked: {e}")
        # Telegram can say how long it does not want to be asked
        pause = max(getattr(e, "retry_after", 0), RETRY_TIME)
        return None, min(pause, USE_TIME)


class Rights:
    """What Telegram has said not long ago."""

    def __init__(self):
        # Until when an answer is used
        self.answers: dict[Question, tuple[float, bool]] = {}
        # Until when Telegram is not asked again after an error. It has its
        # own place, so it never hides an answer
        self.errors: dict[Question, float] = {}
        # Who asks what now, and since when
        self.asked: dict[tuple[int, Question], float] = {}
        # When the old ones were thrown away
        self.cleaned = 0.0

    async def get(
        self,
        house: "House",
        person: int,
        doors: "Mapping[int, Door]",
        questions: "Sequence[Question]",
    ) -> dict[Question, bool | None]:
        """
        Get answers, Telegram is asked only for the ones that are not known.

        Many requests of one person can come at the same time. Only one of them
        asks the same question, the others wait and take its answer.
        """
        began, pause = time.time(), 0.05
        # An answer has to be good only at the beginning. Else it can be too
        # old before a slow one comes, and everything is asked again
        while new := [
            x
            for x in questions
            if self.answers.get(x, (0, None))[0] <= began
            and self.errors.get(x, 0) <= began
        ]:
            now = time.time()
            if free := [
                x
                for x in new
                if self.asked.get((person, x), 0) <= now - ASK_TIME
            ]:
                self.asked |= {(person, x): now for x in free}
                # To its end, else a visitor who leaves lets the others wait
                await house.web.finish(self.ask(person, now, doors, free))
            else:
                # Not a lock of asyncio: in a Worker one request can't wake
                # another one
                await asyncio.sleep(pause)
                pause = min(2 * pause, 1)
        known = {x: self.answers.get(x, (0, None)) for x in questions}
        return {
            x: answer if until > began else None
            for x, (until, answer) in known.items()
        }

    async def ask(
        self,
        person: int,
        start: float,
        doors: "Mapping[int, Door]",
        questions: "Sequence[Question]",
    ):
        """
        Ask Telegram and remember what it says.
        """
        try:
            answers = await asyncio.gather(*(
                can_ban_now(doors[bot_id], chat_id, user_id)
                for bot_id, chat_id, user_id, _ in questions
            ))
        finally:
            for x in questions:
                # If it took too long, another request asks already
                if self.asked.get((person, x)) == start:
                    del self.asked[person, x]
        now = time.time()
        if now > self.cleaned + USE_TIME:
            self.cleaned = now
            # Who has begun before can still use the newer ones. A mark stays
            # if Cloudflare stops the request that asks
            old = now - USE_TIME
            self.answers = {k: v for k, v in self.answers.items() if v[0] > old}
            self.errors = {k: v for k, v in self.errors.items() if v > old}
            self.asked = {k: v for k, v in self.asked.items() if v > old}
        for x, (answer, seconds) in zip(questions, answers, strict=True):
            # Another person can have asked about the bot too, so the longer
            # error and the newer answer stay. A slow answer is not newer
            if answer is None:
                self.errors[x] = max(now + seconds, self.errors.get(x, 0))
            elif start + seconds > self.answers.get(x, (0, None))[0]:
                self.answers[x] = start + seconds, answer
