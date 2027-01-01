"""
The only clock on Cloudflare, for all bots and groups together.

It has the list of people who wait at all doors, and one alarm. Groups tell it
who has come and who does not wait any more. The alarm rings at most once a
minute, and then one run does everything whose time has come: it removes silent
people, lets additions save what has happened, and starts their jobs. Only if
that is too much for one run, the next one follows at once. If there is nothing
to do, the clock sleeps until the next known time.

Cloudflare counts calls, runs and rows. That is why things wait for each other
up to a minute, and why everything is in one place.
"""

__all__ = ("Schedule", "do_jobs", "get_clock")

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict, replace
from typing import TYPE_CHECKING

from loguru import logger

from doorty.additions import Addition, Job, NewcomerEvent
from doorty.modules.bot.remove_silent import remove_silent
from doorty.modules.newcomers import Newcomer

from .newcomers import COLUMNS, FIELDS, DurableNewcomers, to_newcomer

if TYPE_CHECKING:
    from doorty.door import Door
    from doorty.house import House

PERIOD = 60  # seconds
# People who came one after another are removed together
SLACK = 2  # seconds
# A removal makes at most 5 requests, and a run can make only 50 of them on the
# free plan. The last ones are for messages of additions
PEOPLE_PER_RUN = 9
# Looking for them reads the whole list, so it is done for several runs
PEOPLE_IN_QUEUE = 90
# A run can have only 6 open connections
PEOPLE_AT_ONCE = 5
# If an addition hears events one by one, each of them can be a message
EVENTS_AT_ONCE = 5
# An addition that hangs must not stop the clock. D1 itself gives up earlier
ADDITION_LIMIT = 45  # seconds
# The same for jobs. A slow one is not stopped, only nobody waits for it
JOBS_LIMIT = 30  # seconds
JOB_RETRY = 10 * 60  # seconds
# If an addition can't save them, the oldest ones above this number are lost
MAX_EVENTS = 5000
# What can go wrong in an addition. A task that it has cancelled is no Exception
ERRORS = (Exception, asyncio.CancelledError)


def get_clock(env, name: str = "clock"):
    """
    Get the clock, or its "hand" that does jobs of additions.
    """
    # Telegram is in the Netherlands. It matters only when the object is new
    return env.CLOCK.getByName(name, locationHint="weur")


def get_listeners(house: "House") -> dict[str, Addition]:
    """
    Get additions that want to know what happens to newcomers, by names.
    """
    listeners = {}
    for addition in house.additions:
        kind = type(addition)
        if (
            kind.on_event is not Addition.on_event
            or kind.on_events is not Addition.on_events
        ):
            name = kind.__name__
            while name in listeners:
                # It is there twice, with different settings
                name += "+"
            listeners[name] = addition
    return listeners


def get_jobs(house: "House") -> dict[str, Job]:
    """
    Get jobs of all additions, an error in one of them does not stop the clock.
    """
    jobs = {}
    for addition in house.additions:
        try:
            for job in addition.get_jobs():
                if job.name in jobs:
                    logger.error(f"Only one job can have the name {job.name}")
                jobs[job.name] = job
        except Exception as e:
            name = type(addition).__name__
            logger.error(f"{name} failed: {e}")
            # Without any job the clock could sleep until somebody comes
            jobs[name] = Job(name, _ask_again, JOB_RETRY)
    return jobs


async def _ask_again(house: "House"):
    """
    The job of an addition that could not say which ones it has.
    """


async def do_jobs(house: "House", names: list[str] | None = None) -> list[str]:
    """
    Do jobs of additions, all of them if there are no names.

    Returns:
        list[str]: Jobs that have to start again soon: they have failed, or
            something is left to do.

    """
    jobs = get_jobs(house)
    # If its addition has just failed, a job is not known here and not done
    unfinished = [name for name in names or () if name not in jobs]
    for name, job in jobs.items():
        if names is not None and name not in names:
            continue
        try:
            is_unfinished = await job.run(house)
        except ERRORS as e:
            logger.error(f"The job {name} failed: {e}")
            is_unfinished = True
        if is_unfinished:
            unfinished.append(name)
    return unfinished


class Schedule:
    """
    What the clock does, without Cloudflare around it.

    Methods without "_" are called by other objects, so they get and return
    only simple values.
    """

    def __init__(
        self,
        storage,
        house: "House",
        ask_hand: Callable[[list[str]], Awaitable[list[str]]],
        # The one of Python leaves timers behind in a Worker, see timeout.py
        timeout: Callable[
            [float], AbstractAsyncContextManager[asyncio.Timeout]
        ] = asyncio.timeout,
    ):
        self.storage = storage
        self.sql = storage.sql
        self.house = house
        # Does jobs in another place, see do_jobs
        self.ask_hand = ask_hand
        self.timeout = timeout
        # Who is removed next: keys of the table
        self.queue: list[tuple] = []
        # When the last run has begun
        self.last_run = 0.0
        # When each addition can get events again
        self.turns: dict[str, float] = {}
        DurableNewcomers.create_table(self.sql)
        self.sql.exec(
            "CREATE TABLE IF NOT EXISTS jobs "
            "(name TEXT PRIMARY KEY, next_at INTEGER NOT NULL) WITHOUT ROWID"
        )
        # Events of an addition are in one row: Cloudflare counts rows and not
        # their size. Each has its own, so an error in one of them does not
        # give the same events to the others again
        self.sql.exec(
            "CREATE TABLE IF NOT EXISTS events "
            "(addition TEXT PRIMARY KEY, list TEXT NOT NULL) WITHOUT ROWID"
        )

    # ---- people, called by groups

    async def start(
        self, bot_id: int, newcomer: dict, minutes: int
    ) -> dict | None:
        """
        A person has come, see Newcomers.start.
        """
        known = await self._get_people(bot_id).start(
            Newcomer(**newcomer), minutes
        )
        await self._wake(time.time() + minutes * 60 + SLACK)
        return known and asdict(known)

    async def add_button(
        self, bot_id: int, newcomer: dict, message_id: int, minutes: int
    ) -> bool:
        """
        The person has got the button, see Newcomers.add_button.
        """
        is_waiting = await self._get_people(bot_id).add_button(
            Newcomer(**newcomer), message_id, minutes
        )
        if is_waiting:
            await self._wake(time.time() + minutes * 60 + SLACK)
        return is_waiting

    async def take(
        self, bot_id: int, chat_id: int, user_id: int, reason: str | None
    ) -> dict | None:
        """
        A person does not wait any more, see Newcomers.take.
        """
        newcomer = await self._get_people(bot_id).take(chat_id, user_id, reason)
        try:
            await self._wake()
        except Exception as e:
            # Not raised: the person is forgotten already, so after a repeated
            # update nobody would know which mute to lift
            logger.error(f"The alarm is not set: {type(e).__name__}")
        return newcomer and asdict(newcomer)

    async def forget_group(self, bot_id: int, chat_id: int):
        """
        The bot does not guard the group any more.
        """
        await self._get_people(bot_id).forget_group(chat_id)

    async def adopt(self, bot_id: int, people: list[dict]):
        """
        Take people from a group that still had its own list.
        """
        for person in people:
            self.sql.exec(
                f"INSERT OR IGNORE INTO newcomers (bot_id, {COLUMNS}, due_at) "
                f"VALUES (?, {'?, ' * len(FIELDS)}?)",
                bot_id, *(person[x] for x in FIELDS), person["due_at"],
            )
        await self._wake(self._get_next_time())

    async def wake(self):
        """
        Look if there are new jobs, or if the alarm was lost.
        """
        # Not at people: this list can be long, and everybody can open the
        # address that calls it
        times = self._get_job_times(get_jobs(self.house)).values()
        await self._wake(min(times, default=None))

    # ---- the alarm

    async def run(self):
        """
        Do everything whose time has come, the alarm calls it.
        """
        self.last_run = now = time.time()
        # Set before the work, so that an error in it can't stop the clock
        await self._set_alarm(now + PERIOD)
        await self._remove(self._get_due(now))
        if self._has_due(now):
            # There are more people than for one run. Jobs can be slow, and
            # additions save everything together, so they wait for the last one
            await self._set_alarm(now)
            return
        # Who is still in it has pressed the button or left
        self.queue = []
        is_more = await self._tell_additions(now)
        await self._start_jobs(now)
        if is_more:
            await self._set_alarm(now)
        else:
            await self._sleep()

    async def _wake(self, at: float | None = None):
        """
        Let the alarm ring at this time, or in a minute if additions have to
        know something. It is not changed if it rings within a minute.
        """
        # The time of a new person is one minute or more, so the same run can
        # already remove them
        soon = time.time() + PERIOD + SLACK
        if self._has_events():
            at = min(at or soon, soon)
        alarm = await self.storage.getAlarm()
        if alarm and (at is None or alarm / 1000 <= max(at, soon)):
            return
        # Not only for this call. Another one can be here at the same time, and
        # Cloudflare gives up an alarm after some errors
        at = self._get_next_time()
        if at is not None:
            await self._set_alarm(at)

    async def _sleep(self):
        """
        Let the alarm ring when there is something to do.
        """
        # Between this question and the new alarm there is no "await", so
        # nobody can come in between
        at = self._get_next_time()
        if at is None:
            await self.storage.deleteAlarm()
        else:
            await self._set_alarm(at)

    def _get_next_time(self) -> float | None:
        """
        Get when the next person, event or job has its time, None if there is
        nothing. It is never in the same minute as the last run.
        """
        [people] = self.sql.exec(
            "SELECT MIN(due_at) AS at FROM newcomers"
        ).toArray()
        [events] = self.sql.exec(
            "SELECT MIN(list ->> '$[0][0]') AS at FROM events"
        ).toArray()
        times = [*self._get_job_times(get_jobs(self.house)).values()]
        if people["at"] is not None:
            times.append(people["at"] + SLACK)
        if events["at"] is not None:
            times.append(events["at"] + PERIOD + SLACK)
        if not times:
            return None
        return max(min(times), self.last_run + PERIOD, time.time() + SLACK)

    async def _set_alarm(self, at: float):
        await self.storage.setAlarm(int(at * 1000))

    # ---- people whose time is over

    def _get_people(self, bot_id: int) -> DurableNewcomers:
        return DurableNewcomers(self.sql, bot_id, self._note)

    def _get_due(self, now: float) -> list[tuple[int, Newcomer]]:
        """
        Get people to remove, with their bots.

        It is one from each group, then the second one from each, and so on: a
        raid in one group must not delay the others.
        """
        if not self.queue:
            rows = self.sql.exec(
                "SELECT bot_id, chat_id, user_id FROM newcomers "
                "WHERE due_at <= ? ORDER BY ROW_NUMBER() OVER "
                "(PARTITION BY chat_id ORDER BY due_at), due_at "
                "LIMIT ?",
                now, PEOPLE_IN_QUEUE,
            ).toArray()
            self.queue = [
                (row["bot_id"], row["chat_id"], row["user_id"]) for row in rows
            ]
        keys = self.queue[:PEOPLE_PER_RUN]
        self.queue = self.queue[PEOPLE_PER_RUN:]
        people = []
        for key in keys:
            # They could press the button or come again since then
            rows = self.sql.exec(
                "SELECT * FROM newcomers WHERE bot_id = ? AND chat_id = ? "
                "AND user_id = ? AND due_at <= ?",
                *key, now,
            ).toArray()
            people += [(row["bot_id"], to_newcomer(row)) for row in rows]
        return people

    def _has_due(self, now: float) -> bool:
        return bool(
            self.sql.exec(
                "SELECT 1 FROM newcomers WHERE due_at <= ? LIMIT 1", now
            ).toArray()
        )

    async def _remove(self, people: list[tuple[int, Newcomer]]):
        """
        Remove people, several at once.
        """
        doors = {
            group: asyncio.ensure_future(self._find_door(*group))
            for group in {(bot_id, x.chat_id) for bot_id, x in people}
        }
        limit = asyncio.Semaphore(PEOPLE_AT_ONCE)

        async def remove(bot_id: int, newcomer: Newcomer):
            chat_id = newcomer.chat_id
            async with limit:
                try:
                    if door := await doors[bot_id, chat_id]:
                        await remove_silent(door, newcomer)
                    else:
                        await self.forget_group(bot_id, chat_id)
                except ERRORS as e:
                    logger.error(
                        f"Failed to remove, will retry: {type(e).__name__}: {e}"
                    )
                    await self._get_people(bot_id).retry(newcomer)

        await asyncio.gather(*(remove(*x) for x in people))

    async def _find_door(self, bot_id: int, chat_id: int) -> "Door | None":
        """
        Find the bot, None if it does not guard this group any more.
        """
        # Both ask additions
        async with self.timeout(ADDITION_LIMIT):
            door = await self.house.find_door(bot_id)
            if door is None or await self.house.is_blocked(chat_id):
                return None
        return replace(door, newcomers=self._get_people(bot_id))

    # ---- what additions have to know

    def _note(self, bot_id: int, chat_id: int, name: str):
        """
        Write down what has happened to a newcomer.
        """
        event = json.dumps(
            NewcomerEvent(int(time.time()), bot_id, chat_id, name)
        )
        for addition in get_listeners(self.house):
            try:
                self.sql.exec(
                    "INSERT INTO events VALUES (?, json_array(json(?))) "
                    "ON CONFLICT DO UPDATE "
                    "SET list = json_insert(list, '$[#]', json(?))",
                    addition, event, event,
                )
            except Exception as e:
                # Not raised: the person is saved or forgotten already, and
                # that is more important than a number
                logger.error(f"{addition} has lost 1 event: {type(e).__name__}")

    def _has_events(self) -> bool:
        return bool(self.sql.exec("SELECT 1 FROM events LIMIT 1").toArray())

    def _get_events(self, addition: str) -> list[NewcomerEvent]:
        rows = self.sql.exec(
            "SELECT list FROM events WHERE addition = ?", addition
        ).toArray()
        events = json.loads(rows[0]["list"]) if rows else []
        return [NewcomerEvent(*x) for x in events]

    def _forget_events(self, addition: str, count: int):
        """
        Forget the first events of an addition. New ones could come meanwhile.
        """
        if rest := self._get_events(addition)[count:]:
            self.sql.exec(
                "UPDATE events SET list = ? WHERE addition = ?",
                json.dumps(rest), addition,
            )
        else:
            self.sql.exec("DELETE FROM events WHERE addition = ?", addition)

    async def _tell_additions(self, now: float) -> bool:
        """
        Give each addition its events.

        Returns:
            bool: True if one of them had more events than for one run.

        """
        listeners = get_listeners(self.house)
        # An addition can be gone after a deploy
        self.sql.exec(
            "DELETE FROM events "
            "WHERE addition NOT IN (SELECT value FROM json_each(?))",
            json.dumps([*listeners]),
        )
        is_more = False
        for name, addition in listeners.items():
            waiting = self._get_events(name)
            # The rest for one of them comes in runs that follow at once. The
            # others still save, and try again after an error, once a minute
            if not waiting or now < self.turns.get(name, 0):
                continue
            self.turns[name] = now + PERIOD - SLACK
            events = waiting
            if type(addition).on_events is Addition.on_events:
                events = waiting[:EVENTS_AT_ONCE]
            try:
                async with self.timeout(ADDITION_LIMIT) as limit:
                    # A copy, because they are counted afterwards
                    await addition.on_events(self.house, [*events])
            except ERRORS as e:
                logger.error(f"{name} failed: {type(e).__name__}: {e}")
                # They come again in a minute. Not if it was stopped in the
                # middle: some of them can be saved or sent already
                lost = max(0, len(waiting) - MAX_EVENTS)
                if limit.expired() or isinstance(e, asyncio.CancelledError):
                    lost = max(lost, len(events))
                if lost:
                    logger.error(f"{name} has lost {lost} events")
                    self._forget_events(name, lost)
            else:
                self._forget_events(name, len(events))
                if len(events) < len(waiting):
                    self.turns[name] = now
                    is_more = True
        return is_more

    # ---- jobs of additions

    def _get_job_times(self, names: Iterable[str]) -> dict[str, int]:
        """
        Get when each of these jobs has to start, 0 for new ones.
        """
        rows = self.sql.exec("SELECT * FROM jobs").toArray()
        saved = {row["name"]: row["next_at"] for row in rows}
        return {name: saved.get(name, 0) for name in names}

    def _save_job_time(self, name: str, at: int):
        self.sql.exec("INSERT OR REPLACE INTO jobs VALUES (?, ?)", name, at)

    async def _start_jobs(self, now: float):
        """
        Let the hand do jobs whose time has come.
        """
        jobs = get_jobs(self.house)
        names = [x for x, at in self._get_job_times(jobs).items() if at <= now]
        if not names:
            return
        times = {name: jobs[name].get_next(now) for name in names}
        for name, at in times.items():
            # If it fails or the clock stops, a job of a week can't wait for
            # the next week
            self._save_job_time(name, min(at, int(now) + JOB_RETRY))
        try:
            async with self.timeout(JOBS_LIMIT):
                unfinished = await self.ask_hand(names)
        except ERRORS as e:
            logger.error(f"No answer about {names}: {type(e).__name__}")
            return
        for name, at in times.items():
            if name not in unfinished and at > now + JOB_RETRY:
                self._save_job_time(name, at)
