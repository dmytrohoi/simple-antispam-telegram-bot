import asyncio
import json
import random
import time
from contextlib import suppress
from dataclasses import asdict, replace
from itertools import count, pairwise

import pytest
from aiogram import types as t
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramServerError,
)
from aiogram.methods import GetChatMember
from loguru import logger

from doorty.additions import Addition, GroupEvent, Job, NewcomerEvent
from doorty.bot import doorty
from doorty.cloudflare import clock as clock_module
from doorty.cloudflare.clock import Schedule, do_jobs
from doorty.modules.groups import Groups, GroupSettingsUpdate
from doorty.modules.newcomers import Newcomer
from doorty.server.app import ServerSession

from .conftest import (
    CHAT,
    FakeClock,
    FakeHouse,
    FakeStorage,
    FakeTelegram,
    left,
    member,
)

# Friday, 15 January 2027, 08:00 UTC
START = 1_800_000_000
MAIN, SECOND = 123456789, 987654321
GROUP, GROUP_2, GROUP_3 = CHAT.id, CHAT.id - 1, CHAT.id - 2
OTHER_PLACE = {"bot_id": SECOND, "chat_id": GROUP_2}


class Telegram(FakeTelegram):
    """It knows who is in a group, and each bot has groups of its own."""

    def __init__(self, stage):
        super().__init__()
        self.stage = stage
        self.inside = set()
        self.removed = []

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        key = bot.id, method.chat_id, getattr(method, "user_id", None)
        await self.stage.visit(name, key)
        answer = await super().make_request(bot, method, timeout)
        if name == "GetChatMember":
            user = t.User(id=method.user_id, is_bot=False, first_name="?")
            answer = member(user) if key in self.inside else left(user)
        elif name in ("BanChatMember", "UnbanChatMember"):
            self.inside.discard(key)
            self.removed.append((self.stage.time, *key))
        await self.stage.visit(f"after {name}", key)
        return answer


class Diary(Addition):
    """An addition that writes down what it hears."""

    needs_web = True

    def __init__(self):
        self.stage = None
        self.batches = []
        self.events = []
        self.alone = []
        self.blocked = set()
        self.jobs = []

    async def on_events(self, house, events):
        self.batches.append(list(events))
        await self.stage.visit("on_events")
        self.events += events

    async def on_event(self, door, event):
        self.alone.append(event)

    async def is_blocked(self, house, chat_id):
        await self.stage.visit("is_blocked", (None, chat_id, None))
        return chat_id in self.blocked

    def get_jobs(self):
        return self.jobs

    @property
    def names(self):
        return [x.name for x in self.events]


class SlowStorage(FakeStorage):
    """Other things can happen until Cloudflare answers about the alarm."""

    async def getAlarm(self):
        alarm = await super().getAlarm()
        await asyncio.sleep(0)
        return alarm


class Clock(FakeClock):
    """The clock with a hand that only remembers what it was asked."""

    def __init__(self, stage):
        self.stage = stage
        self.asked = []
        self.unfinished = []
        super().__init__(stage.house)
        self.restart(SlowStorage())

    async def ask_hand(self, names):
        self.asked.append((self.stage.time, sorted(names)))
        await self.stage.visit("ask_hand")
        return self.unfinished

    def restart(self, storage=None):
        """Cloudflare keeps only the storage of an object that sleeps."""
        self.schedule = Schedule(
            storage or self.schedule.storage, self.stage.house, self.ask_hand
        )


class Stage:
    """
    The clock with two bots. Its time begins at 0, and only tests move it.

    Everything that the clock asks outside of it comes to "visit" first, so a
    test can do something in the middle of a run.
    """

    def __init__(self, monkeypatch, *additions):
        self.time = 0
        self.runs = []
        self.visits = []
        self.hook = None
        self.problem = None
        # Does the clock lose its memory before every run?
        self.forgets = True
        monkeypatch.setattr(time, "time", lambda: round(START + self.time, 3))
        for addition in additions:
            addition.stage = self
        self.diary = additions[0] if additions else None
        self.telegram = Telegram(self)
        self.house = FakeHouse(self.telegram)
        main = self.house.main
        second = self.house.make_bot(f"{SECOND}:" + "B" * 35)
        self.doors = {MAIN: main, SECOND: replace(main, bot=second)}
        monkeypatch.setattr(self.house, "find_door", self.find_door)
        self.clock = Clock(self)

    async def find_door(self, bot_id):
        await self.visit("find_door", (bot_id, None, None))
        return self.doors.get(bot_id)

    async def visit(self, part, key=None):
        self.visits.append((part, key))
        try:
            if self.hook:
                await self.hook(part, key)
        except AssertionError as e:
            # The bot catches everything, so tell pytest later
            self.problem = self.problem or e
            raise

    def once(self, part, action):
        """Do something in the middle of the next visit like this."""

        async def hook(asked, key):
            if asked == part:
                self.hook = None
                await action()

        self.hook = hook

    def break_part(self, part, *places):
        """Let every visit like this fail, or only the ones of these places."""

        async def hook(asked, key):
            if asked == part and (not places or set(places) & set(key)):
                raise TelegramServerError(method=None, message="simulated")

        self.hook = hook

    # ---- the time

    @property
    def storage(self):
        return self.clock.schedule.storage

    @property
    def alarm(self):
        alarm = self.storage.alarm
        return None if alarm is None else round(alarm - START, 3)

    async def ring(self):
        """Do what Cloudflare does when it is time for the alarm."""
        assert self.alarm is not None, "The clock has no alarm"
        assert len(self.runs) < 1000, "The clock never sleeps"
        self.time = max(self.time, self.alarm)
        if self.forgets:
            self.clock.restart()
        # Until a new one is set, there is no alarm
        self.storage.alarm = None
        self.runs.append(self.time)
        await self.clock.schedule.run()
        if self.problem:
            raise self.problem

    async def wait(self, seconds):
        end = self.time + seconds
        while self.alarm is not None and self.alarm <= end:
            await self.ring()
        self.time = max(self.time, end)

    async def finish(self):
        """Wait until the clock sleeps and has nothing to wake up for."""
        while self.alarm is not None:
            await self.ring()

    @property
    def shortest_pause(self):
        pauses = (b - a for a, b in pairwise(self.runs))
        return round(min(pauses, default=60), 3)

    # ---- people

    async def start(self, newcomer, minutes=5, bot_id=MAIN):
        self.telegram.inside.add((bot_id, newcomer.chat_id, newcomer.user_id))
        answer = await self.clock.start(bot_id, asdict(newcomer), minutes)
        return answer and Newcomer(**answer)

    async def join(
        self, user_id=1, minutes=5, bot_id=MAIN, chat_id=GROUP, **known
    ):
        newcomer = Newcomer(
            chat_id, user_id, joined_at=int(time.time()), **known
        )
        assert await self.start(newcomer, minutes, bot_id) is None
        return newcomer

    async def join_together(self, number, **place):
        for user_id in range(1, number + 1):
            await self.join(user_id, **place)

    async def send_button(self, newcomer, minutes=5, bot_id=MAIN):
        return await self.clock.add_button(
            bot_id, asdict(newcomer), 77, minutes
        )

    async def take(
        self, user_id=1, reason="confirmed", bot_id=MAIN, chat_id=GROUP
    ):
        answer = await self.clock.take(bot_id, chat_id, user_id, reason)
        return answer and Newcomer(**answer)

    async def adopt(self, *rows, bot_id=MAIN):
        """An object of a group gives its old list away: people and ends."""
        for newcomer, _ in rows:
            key = bot_id, newcomer.chat_id, newcomer.user_id
            self.telegram.inside.add(key)
        await self.clock.adopt(
            bot_id,
            [
                {
                    **asdict(newcomer),
                    "is_added": int(newcomer.is_added),
                    "due_at": START + end,
                }
                for newcomer, end in rows
            ],
        )

    @property
    def removed(self):
        return [(at, user_id) for at, *_, user_id in self.telegram.removed]

    @property
    def removed_people(self):
        return sorted(user_id for _, user_id in self.removed)


@pytest.fixture
def new_stage(monkeypatch):
    get_group = Groups.get

    def create(*additions):
        doorty.additions.clear()
        doorty.use(*additions)
        stage = Stage(monkeypatch, *additions)

        async def get(groups, chat_id):
            await stage.visit("groups", (None, chat_id, None))
            return await get_group(groups, chat_id)

        monkeypatch.setattr(Groups, "get", get)
        return stage

    yield create
    doorty.additions.clear()


@pytest.fixture
def stage(new_stage):
    """With an addition that wants to know everything."""
    return new_stage(Diary())


@pytest.fixture
def bare(new_stage):
    """Without additions, so nobody wants to know what happens."""
    return new_stage()


@pytest.fixture
def logs():
    """What the clock itself writes, without the rules of the removal."""
    lines = []
    number = logger.add(
        lambda line: lines.append(str(line)),
        level=0,
        # Without the time, so that equal lines are equal
        format="{message}",
        filter="doorty.cloudflare",
        diagnose=False,
    )
    yield lines
    logger.remove(number)


async def nothing(house):
    pass


def test_numbers():
    numbers = {
        "PERIOD": 60,
        "SLACK": 2,
        "PEOPLE_PER_RUN": 9,
        "PEOPLE_IN_QUEUE": 90,
        "PEOPLE_AT_ONCE": 5,
        "EVENTS_AT_ONCE": 5,
        "ADDITION_LIMIT": 45,
        "JOBS_LIMIT": 30,
        "JOB_RETRY": 600,
        "MAX_EVENTS": 5000,
    }
    assert {x: getattr(clock_module, x) for x in numbers} == numbers


# ---- the alarm


async def test_events_wait_for_a_minute(stage):
    await stage.join()
    assert stage.alarm == 62
    await stage.ring()
    assert stage.diary.names == ["joined"]
    assert stage.removed == []


@pytest.mark.parametrize("minutes", [1, 5, 24 * 60])
async def test_without_additions_only_the_end_matters(bare, minutes):
    await bare.join(minutes=minutes)
    assert bare.alarm == minutes * 60 + 2
    await bare.finish()
    assert bare.removed == [(minutes * 60 + 2, 1)]
    assert len(bare.runs) == 1


async def test_shorter_time_brings_the_alarm_closer(bare):
    await bare.join(1, minutes=60)
    await bare.join(2, minutes=5)
    assert bare.alarm == 302
    await bare.join(3, minutes=10)
    assert bare.alarm == 302


@pytest.mark.parametrize("minutes", [(1, 60), (60, 1)])
@pytest.mark.parametrize("is_somebody_there", [False, True])
async def test_two_calls_at_once_keep_the_shorter_time(
    bare, minutes, is_somebody_there
):
    if is_somebody_there:
        await bare.join(9, minutes=24 * 60)
    await asyncio.gather(
        *(bare.join(i, minutes=x) for i, x in enumerate(minutes, 1))
    )
    assert bare.alarm == 62


@pytest.mark.parametrize(("at", "alarm"), [(100, 162), (239, 301), (240, 302)])
async def test_event_wakes_a_clock_that_sleeps_longer(stage, at, alarm):
    await stage.join()
    await stage.wait(at)
    assert await stage.take()
    assert stage.alarm == alarm


async def test_clock_sleeps_until_the_next_end(stage):
    await stage.join(1, minutes=60)
    await stage.join(2, minutes=5)
    await stage.ring()
    assert stage.alarm == 302
    await stage.finish()
    assert stage.runs == [62, 302, 3602]


@pytest.mark.parametrize(("minutes", "alarm"), [(5, 302), (15, 600)])
async def test_clock_wakes_up_for_the_first_of_people_and_jobs(
    stage, minutes, alarm
):
    stage.diary.jobs = [Job("count", nothing, 600)]
    await stage.join(minutes=minutes)
    await stage.ring()
    assert stage.alarm == alarm


KNOWN = Newcomer(GROUP, 1, joined_at=START)
CALLS = {
    "join": lambda stage: stage.join(2),
    "again": lambda stage: stage.start(KNOWN),
    "button": lambda stage: stage.send_button(KNOWN),
    "take": lambda stage: stage.take(),
    "forget_group": lambda stage: stage.clock.forget_group(MAIN, GROUP),
    "adopt": lambda stage: stage.adopt((Newcomer(GROUP, 3), 0)),
    "wake": lambda stage: stage.clock.wake(),
    "run": lambda stage: stage.clock.schedule.run(),
}


@pytest.mark.parametrize("name", ["button", "take", "forget_group", "run"])
async def test_nothing_to_do_is_no_alarm(stage, name):
    await CALLS[name](stage)
    assert stage.alarm is None


@pytest.mark.parametrize("name", [x for x in CALLS if x != "run"])
async def test_calls_do_not_change_an_alarm_that_is_near(stage, name):
    await stage.start(KNOWN)
    for _ in range(3):
        await stage.wait(20)
        await CALLS[name](stage)
        assert stage.alarm == 62


@pytest.mark.parametrize("name", [x for x in CALLS if x != "run"])
async def test_one_run_a_minute_however_many_calls(stage, name):
    await stage.start(KNOWN)
    for _ in range(15):
        await stage.wait(20)
        await CALLS[name](stage)
    await stage.finish()
    assert stage.shortest_pause >= 60


async def test_calls_do_not_delay_the_next_run(stage):
    for user_id in range(1, 101):
        await stage.join(user_id)
        await stage.wait(1)
    await stage.wait(100)
    assert stage.runs == [62, 124]
    assert [len(x) for x in stage.diary.batches] == [62, 38]


@pytest.mark.parametrize("duration", [0, 30])
async def test_pause_begins_with_the_start_of_a_run(bare, duration):
    await bare.join(1, minutes=1)
    await bare.wait(10)
    await bare.join(2, minutes=1)

    async def slow():
        bare.time += duration

    bare.once("GetChatMember", slow)
    await bare.finish()
    assert bare.removed == [(62 + duration, 1), (122, 2)]
    assert bare.runs == [62, 122]


async def test_wake_changes_nothing_if_the_alarm_is_right(stage):
    """Everybody can open the page that calls it."""
    await stage.clock.wake()
    assert stage.alarm is None
    stage.diary.jobs = [Job("count", nothing, 600)]
    await stage.clock.wake()
    await stage.wait(10)
    await stage.join()
    for _ in range(100):
        await stage.wait(3)
        await stage.clock.wake()
    assert stage.runs == [2, 72]
    assert stage.alarm == 312


async def test_wake_does_not_read_the_list_if_there_is_an_alarm(
    stage, monkeypatch
):
    """Cloudflare counts every row, and this list can be long."""
    asked = []
    get_next_time = Schedule._get_next_time

    def look(schedule):
        asked.append(stage.time)
        return get_next_time(schedule)

    monkeypatch.setattr(Schedule, "_get_next_time", look)
    await stage.join()
    asked.clear()
    for _ in range(20):
        await stage.wait(3)
        await stage.clock.wake()
    assert asked == []
    await stage.ring()
    assert stage.alarm == 302
    asked.clear()
    for _ in range(20):
        await stage.wait(3)
        await stage.clock.wake()
    assert asked == []


@pytest.mark.parametrize(("at", "alarm"), [(63, 122), (110, 122), (200, 202)])
async def test_wake_is_for_new_jobs(stage, at, alarm):
    await stage.join()
    await stage.wait(at)
    # They have come with a deploy
    stage.diary.jobs = [Job("count", nothing, 600)]
    await stage.clock.wake()
    # Not in the same minute as the last run
    assert stage.alarm == alarm


@pytest.mark.parametrize("way", ["wake", "join", "button", "take"])
@pytest.mark.parametrize(("at", "end"), [(100, 302), (1000, 1002)])
async def test_lost_alarm_comes_back(bare, way, at, end):
    # Cloudflare gives up after several errors
    await bare.join(1)
    await bare.join(2, chat_id=GROUP_2)
    newcomer = await bare.join(3, chat_id=GROUP_3, minutes=60)
    await bare.wait(1)
    bare.storage.alarm = None
    await bare.wait(at - 1)
    match way:
        case "wake":
            await bare.clock.wake()
        case "join":
            await bare.join(4, minutes=60)
        case "button":
            assert await bare.send_button(newcomer, minutes=60)
        case "take":
            assert await bare.take(2, chat_id=GROUP_2)
    await bare.ring()
    silent = [1] if way == "take" else [1, 2]
    assert sorted(bare.removed) == [(end, x) for x in silent]


async def test_alarm_that_is_hours_late(stage):
    stage.diary.jobs = [Job("count", nothing, 600)]
    await stage.join()
    await stage.wait(100)
    stage.time = 3 * 3600 + 100
    await stage.ring()
    assert stage.removed == [(stage.time, 1)]
    # Once, and not for every time that it has missed
    assert [names for _, names in stage.clock.asked] == [["count"]] * 2
    assert stage.alarm == 3 * 3600 + 600


# ---- people


async def test_nobody_is_removed_a_moment_too_early(stage):
    await stage.join(1)
    for user_id, at in ((2, 2.01), (3, 2.5), (4, 2.99)):
        await stage.wait(at - stage.time)
        await stage.join(user_id, minutes=1)
    # The clock has other work at 62, and they still have a part of a second
    await stage.ring()
    assert stage.runs == [62]
    assert stage.removed == []
    await stage.ring()
    assert stage.removed_people == [2, 3, 4]


async def test_time_is_over_at_its_very_end(stage):
    await stage.join_together(10)
    await stage.wait(238)
    # This event lets the clock ring at 300, and not at 302
    await stage.join(11)
    await stage.wait(62)
    assert stage.time == 300
    assert stage.removed_people == list(range(1, 11))


@pytest.mark.parametrize(("has_button", "end"), [(True, 302), (False, 362)])
async def test_repeated_join_is_counted_once(stage, has_button, end):
    newcomer = known = await stage.join()
    if has_button:
        assert await stage.send_button(newcomer) is True
        known = replace(newcomer, message_id=77)
    await stage.wait(60)
    assert await stage.start(newcomer) == known
    await stage.finish()
    assert stage.removed == [(end, 1)]
    assert stage.diary.names == ["joined", "removed"]


async def test_button_starts_the_time_again(stage):
    newcomer = await stage.join()
    await stage.wait(60)
    assert await stage.send_button(newcomer) is True
    await stage.finish()
    assert stage.removed == [(362, 1)]


@pytest.mark.parametrize("events", [["left"], []], ids=["told", "not told"])
async def test_who_comes_again_has_a_new_time(stage, events):
    first = await stage.join()
    assert await stage.send_button(first)
    await stage.wait(100)
    for name in events:
        assert await stage.take(1, name)
    second = await stage.join()
    # The old button is forgotten
    assert await stage.start(second) == second
    await stage.finish()
    assert stage.removed == [(402, 1)]
    assert stage.diary.names == ["joined", *events, "joined", "removed"]


@pytest.mark.parametrize("name", ["confirmed", "left", "removed"])
async def test_late_button_brings_nobody_back(stage, name):
    newcomer = await stage.join(minutes=1)
    if name == "removed":
        await stage.wait(70)
    else:
        assert await stage.take(1, name)
    assert await stage.send_button(newcomer) is False
    assert await stage.take() is None
    await stage.finish()
    assert stage.diary.names == ["joined", name]


async def test_button_of_an_earlier_join_is_not_for_the_new_one(stage):
    first = await stage.join()
    await stage.wait(10)
    second = await stage.join(minutes=2)
    assert await stage.send_button(first, minutes=60) is False
    assert await stage.start(second, minutes=2) == second
    await stage.finish()
    assert stage.removed == [(132, 1)]


async def test_person_is_taken_once(stage):
    newcomer = await stage.join()
    assert await stage.send_button(newcomer)
    assert await stage.take() == replace(newcomer, message_id=77)
    assert await stage.take() is None
    await stage.finish()
    assert stage.removed == []
    assert stage.diary.names == ["joined", "confirmed"]


async def test_person_is_taken_even_if_the_alarm_fails(stage):
    """After an error Telegram repeats the press, and then nobody is there."""
    newcomer = await stage.join()
    stage.storage.alarm = None

    async def fail(at):
        raise RuntimeError("simulated")

    set_alarm, stage.storage.setAlarm = stage.storage.setAlarm, fail
    assert await stage.take() == newcomer
    stage.storage.setAlarm = set_alarm
    await stage.clock.wake()
    await stage.finish()
    assert stage.diary.names == ["joined", "confirmed"]


async def test_nothing_is_counted_without_a_reason(stage):
    await stage.join()
    assert await stage.take(1, None)
    await stage.finish()
    assert stage.removed == []
    assert stage.diary.names == ["joined"]


@pytest.mark.parametrize(
    "newcomer",
    [
        Newcomer(GROUP, 1),
        Newcomer(GROUP, 2**52, 2**31, START + 420, True, START),
    ],
)
async def test_person_is_remembered_exactly(stage, newcomer):
    assert await stage.start(newcomer) is None
    assert await stage.take(newcomer.user_id, None) == newcomer


@pytest.mark.parametrize("way", ["start", "adopt"])
@pytest.mark.parametrize(
    ("is_added", "method"),
    [(False, "BanChatMember"), (True, "UnbanChatMember")],
)
async def test_only_who_came_alone_is_banned(bare, way, is_added, method):
    await bare.house.main.groups.change(
        GROUP, GroupSettingsUpdate(timeout_action="ban")
    )
    newcomer = Newcomer(GROUP, 1, 77, is_added=is_added)
    if way == "start":
        await bare.start(newcomer, minutes=1)
    else:
        await bare.adopt((newcomer, 60))
    await bare.finish()
    assert method in bare.telegram.names
    assert bare.removed == [(62, 1)]


@pytest.mark.parametrize(
    "call",
    [
        lambda stage, twin: stage.start(twin, 1, SECOND),
        lambda stage, twin: stage.send_button(twin, 1, SECOND),
        lambda stage, twin: stage.take(bot_id=SECOND),
        lambda stage, twin: stage.clock.forget_group(SECOND, GROUP),
        lambda stage, twin: stage.adopt((twin, 0), bot_id=SECOND),
    ],
    ids=["again", "button", "take", "forget_group", "adopt"],
)
async def test_bot_does_not_touch_people_of_another_bot(stage, call):
    await stage.join()
    twin = await stage.join(bot_id=SECOND)
    await stage.wait(10)
    await call(stage, twin)
    await stage.finish()
    mine = [x for x in stage.telegram.removed if x[1] == MAIN]
    assert mine == [(302, MAIN, GROUP, 1)]


async def test_removal_by_one_bot_is_nothing_for_another(bare):
    await bare.join(minutes=5)
    await bare.join(minutes=1, bot_id=SECOND)
    await bare.finish()
    assert bare.telegram.removed == [
        (62, SECOND, GROUP, 1),
        (302, MAIN, GROUP, 1),
    ]


@pytest.mark.parametrize("is_blocked", [False, True])
async def test_group_that_is_not_guarded_any_more_is_forgotten(
    stage, is_blocked
):
    await stage.join(1, minutes=1)
    await stage.join(2, minutes=1, **OTHER_PLACE)
    await stage.join(3, minutes=60, **OTHER_PLACE)
    if is_blocked:
        stage.diary.blocked.add(GROUP_2)
    else:
        del stage.doors[SECOND]
    await stage.finish()
    assert stage.runs == [62]
    assert stage.telegram.removed == [(62, MAIN, GROUP, 1)]
    assert await stage.take(3, **OTHER_PLACE) is None
    assert stage.diary.names == ["joined"] * 3 + ["removed"]


async def test_group_that_removes_the_bot_is_forgotten(stage):
    await stage.join(1)
    await stage.join(2, chat_id=GROUP_2)
    await stage.clock.forget_group(MAIN, GROUP)
    assert await stage.take(1) is None
    await stage.finish()
    assert stage.removed == [(302, 2)]


# ---- many people


@pytest.fixture(params=[True, False], ids=["memory lost", "memory kept"])
def forgets(request):
    """The list of who is next can be lost between two runs, or be old."""
    return request.param


async def test_raid_is_over_without_a_break(stage, forgets):
    stage.forgets = forgets
    await stage.join_together(25)
    await stage.wait(301)
    assert stage.removed == []
    numbers = []
    while stage.alarm is not None:
        await stage.ring()
        numbers.append((len(stage.removed), len(stage.diary.batches)))
    # Only the last run tells additions what has happened
    assert numbers == [(9, 1), (18, 1), (25, 2)]
    assert stage.removed_people == list(range(1, 26))
    assert stage.diary.names == ["joined"] * 25 + ["removed"] * 25
    assert stage.time < 303


async def test_second_raid_is_like_the_first(bare, forgets):
    bare.forgets = forgets
    await bare.join_together(20)
    await bare.wait(200)
    await bare.join_together(20, chat_id=GROUP_2)
    await bare.finish()
    assert len(bare.removed) == 40
    assert len(bare.runs) == 6
    assert {at for at, _ in bare.removed} == {302, 502}


async def test_raid_does_not_delay_another_group(bare):
    await bare.join_together(30)
    await bare.wait(1)
    await bare.join(100, chat_id=GROUP_2)
    await bare.join(101, chat_id=GROUP_3, bot_id=SECOND)
    await bare.ring()
    assert len(bare.removed) == 9
    assert {(302, 100), (302, 101)} < set(bare.removed)


async def test_every_group_has_its_turn(bare):
    bare.forgets = False
    for number in range(12):
        await bare.join_together(2, chat_id=GROUP - number)
    groups = []
    for _ in range(3):
        await bare.ring()
        groups.append(len({x[2] for x in bare.telegram.removed}))
    assert groups == [9, 12, 12]
    assert len(bare.removed) == 24


async def test_somebody_new_waits_for_at_most_ten_runs(bare, forgets):
    bare.forgets = forgets
    await bare.join_together(250)
    await bare.wait(4)
    # Their time ends when the clock is busy with the raid
    await bare.join(1000, chat_id=GROUP_2)
    runs = 0
    while 1000 not in bare.removed_people:
        await bare.ring()
        bare.time += 1
        runs += bare.time > 304
    assert runs <= 10
    await bare.finish()
    assert len(bare.removed) == 251


@pytest.mark.parametrize("what", ["press", "button", "again", "new join"])
async def test_who_is_next_can_still_change_it(stage, forgets, what):
    stage.forgets = forgets
    people = [await stage.join(x) for x in range(1, 26)]
    await stage.wait(301)
    await stage.ring()
    now = set(stage.removed_people)
    rest = [x for x in people if x.user_id not in now]
    assert len(rest) == 16
    for newcomer in rest:
        if what == "press":
            assert await stage.take(newcomer.user_id)
        elif what == "button":
            assert await stage.send_button(newcomer)
        elif what == "again":
            assert await stage.start(newcomer) == newcomer
        else:
            await stage.join(newcomer.user_id)
    await stage.wait(299)
    assert set(stage.removed_people) == now
    await stage.finish()
    assert len(stage.removed) == (9 if what == "press" else 25)


async def test_end_of_a_raid_is_not_more_work_for_the_next_run(bare, forgets):
    bare.forgets = forgets
    await bare.join_together(40)
    await bare.ring()
    for user_id in set(range(1, 41)) - set(bare.removed_people):
        assert await bare.take(user_id)
    await bare.finish()
    # Only one person is due then, and that is one run
    await bare.join(100)
    await bare.finish()
    assert bare.removed[-1] == (604, 100)
    assert bare.runs.count(604) == 1


async def test_group_is_forgotten_during_a_raid(stage, forgets):
    stage.forgets = forgets
    await stage.join_together(25)
    await stage.wait(301)
    await stage.ring()
    await stage.clock.forget_group(MAIN, GROUP)
    await stage.finish()
    assert len(stage.removed) == 9
    assert stage.diary.names == ["joined"] * 25 + ["removed"] * 9


async def test_five_people_at_the_same_time(bare):
    # Cloudflare allows six connections
    await bare.join_together(9)
    now, most = set(), 0

    async def slow(part, key):
        nonlocal most
        now.add(key)
        most = max(most, len(now))
        await asyncio.sleep(0.001)
        now.discard(key)

    bare.hook = slow
    await bare.ring()
    assert len(bare.removed) == 9
    assert most == 5


@pytest.mark.parametrize("part", ["GetChatMember", "find_door"])
async def test_trouble_during_a_raid_is_no_endless_loop(bare, forgets, part):
    bare.forgets = forgets
    await bare.join_together(25)
    bare.break_part(part)
    await bare.wait(302 + 59)
    assert len(bare.runs) == 3
    assert bare.removed == []
    bare.hook = None
    await bare.finish()
    assert bare.removed_people == list(range(1, 26))
    assert {at for at, _ in bare.removed} <= {362, 364}


async def test_pauses_get_longer_while_telegram_refuses(bare):
    """Every try costs rows, and nobody knows for how long it goes on."""
    newcomer = await bare.join(minutes=1)
    bare.break_part("GetChatMember")
    await bare.wait(3 * 3600)
    # The minutes and the two seconds in which others can come
    pauses = [round((b - a - 2) / 60) for a, b in pairwise(bare.runs)]
    assert pauses[:5] == [1, 2, 4, 8, 16]
    assert set(pauses[5:]) == {16}
    # A new time begins with short pauses again
    number = len(bare.runs)
    assert await bare.send_button(newcomer, minutes=1)
    await bare.wait(320)
    pauses = [b - a for a, b in pairwise(bare.runs[number:])]
    assert pauses == [62, 122]
    bare.hook = None
    await bare.finish()
    assert bare.removed_people == [1]


async def test_additions_hear_something_while_telegram_is_slow(stage):
    """People who can't be removed must not take all the time of the clock."""
    await stage.join_together(40)

    async def slow(part, key):
        if part == "GetChatMember":
            # Five at once, 16 seconds for each question
            stage.time += 16 / 5
            raise TelegramServerError(method=None, message="simulated")

    stage.hook = slow
    await stage.wait(290)
    await stage.join(100, chat_id=GROUP_2, minutes=60)
    await stage.wait(1200)
    assert stage.diary.names == ["joined"] * 41


# ---- in the middle of a removal


@pytest.mark.parametrize(
    "part",
    [
        "find_door",
        "is_blocked",
        "groups",
        "GetChatMember",
        "after GetChatMember",
    ],
)
async def test_press_before_the_removal_is_in_time(stage, part):
    newcomer = await stage.join(minutes=1)
    assert await stage.send_button(newcomer, minutes=1)
    stage.once(part, stage.take)
    await stage.finish()
    assert part in [x for x, _ in stage.visits]
    assert stage.removed == []
    assert stage.diary.names == ["joined", "confirmed"]


async def test_press_while_others_are_removed_is_in_time(bare):
    await bare.join_together(9)
    bare.once("GetChatMember", lambda: bare.take(9))
    await bare.finish()
    assert bare.removed_people == list(range(1, 9))


@pytest.mark.parametrize("part", ["UnbanChatMember", "after UnbanChatMember"])
async def test_press_after_the_removal_is_one_result(stage, part):
    await stage.join(minutes=1)
    stage.once(part, stage.take)
    await stage.finish()
    assert stage.removed == [(62, 1)]
    assert stage.diary.names in (
        ["joined", "confirmed"],
        ["joined", "removed"],
    )


@pytest.mark.parametrize("is_trouble", [False, True])
@pytest.mark.parametrize("what", ["press", "button", "again", "new join"])
async def test_everything_can_change_during_the_removal(
    stage, what, is_trouble
):
    newcomer = await stage.join(minutes=1)

    async def change():
        if what == "press":
            assert await stage.take()
        elif what == "button":
            assert await stage.send_button(newcomer) is True
        elif what == "again":
            assert await stage.start(newcomer) == newcomer
        else:
            await stage.join()
        if is_trouble:
            raise TelegramServerError(method=None, message="simulated")

    stage.once("GetChatMember", change)
    await stage.finish()
    # The new five minutes begin at 62
    assert stage.removed == ([] if what == "press" else [(364, 1)])


async def test_who_comes_again_right_after_the_removal_is_checked(stage):
    await stage.join(minutes=1)

    async def come_again():
        # Telegram has removed them, but its answer is still on the way
        stage.time += 1
        await stage.join()

    stage.once("after UnbanChatMember", come_again)
    await stage.finish()
    assert stage.removed == [(62, 1), (365, 1)]
    assert stage.diary.names == ["joined", "joined", "removed", "removed"]


async def test_group_is_forgotten_during_the_removal(stage):
    await stage.join_together(9, minutes=1)
    stage.once("GetChatMember", lambda: CALLS["forget_group"](stage))
    await stage.finish()
    assert stage.removed == []
    assert stage.diary.names == ["joined"] * 9


@pytest.mark.parametrize("what", ["join", "press"])
async def test_somebody_can_come_or_press_at_any_moment_of_a_run(
    new_stage, what
):
    async def pause(part, key):
        await asyncio.sleep(0)

    async def play(number):
        stage = new_stage(Diary())
        await stage.join(1, minutes=1)
        stage.diary.jobs = [Job("count", nothing, 86400)]
        if what == "press":
            await stage.join(2, minutes=60)
        stage.hook = pause
        run = asyncio.create_task(stage.ring())
        for _ in range(number):
            await asyncio.sleep(0)
        is_over = run.done()
        if what == "press":
            assert await stage.take(2)
        else:
            await stage.join(2, minutes=1)
        await run
        await stage.wait(200)
        # Their time ends at 122
        ends = [at for at, user_id in stage.removed if user_id == 2]
        assert ends in ([[]] if what == "press" else [[122], [124]]), number
        last = "confirmed" if what == "press" else "removed"
        names = ["joined", "joined", "removed", last]
        assert sorted(stage.diary.names) == sorted(names), number
        return not is_over

    number = 1
    while await play(number):
        number += 1
    assert number > 10


# ---- events for additions


async def test_events_are_in_order_with_their_own_time(stage):
    await stage.join(1)
    await stage.wait(1)
    await stage.join(2, minutes=1, **OTHER_PLACE)
    await stage.wait(10.5)
    assert await stage.take(1)
    await stage.wait(88.5)
    await stage.join(3)
    await stage.wait(100)
    assert stage.diary.batches == [
        [
            NewcomerEvent(START, MAIN, GROUP, "joined"),
            NewcomerEvent(START + 1, SECOND, GROUP_2, "joined"),
            NewcomerEvent(START + 11, MAIN, GROUP, "confirmed"),
            # The removal is told in the same run
            NewcomerEvent(START + 62, SECOND, GROUP_2, "removed"),
        ],
        [NewcomerEvent(START + 100, MAIN, GROUP, "joined")],
    ]
    assert all(type(x.time) is int for x in stage.diary.events)
    assert stage.diary.alone == []


async def test_events_wait_for_an_addition_that_fails(stage, forgets):
    stage.forgets = forgets
    stage.break_part("on_events")
    for user_id in (1, 2, 3):
        await stage.join(user_id)
        if user_id == 3:
            stage.hook = None
        await stage.ring()
    assert stage.runs[0] == 62
    assert all(60 <= b - a <= 62 for a, b in pairwise(stage.runs))
    batches = stage.diary.batches
    assert [len(x) for x in batches] == [1, 2, 3]
    assert batches[1][:1] == batches[0]
    assert batches[2][:2] == batches[1]
    await stage.wait(50)
    assert stage.diary.events == batches[2]
    assert len(batches) == 3


@pytest.mark.parametrize("is_saved", [True, False])
async def test_events_that_come_during_the_save_are_not_lost(stage, is_saved):
    await stage.join(1)

    async def come():
        await stage.join(2, chat_id=GROUP_2)
        if not is_saved:
            raise RuntimeError("simulated")

    stage.once("on_events", come)
    await stage.wait(130)
    assert [x.chat_id for x in stage.diary.events] == [GROUP, GROUP_2]
    assert [len(x) for x in stage.diary.batches] == [1, 1 if is_saved else 2]


async def test_oldest_events_that_nobody_can_save_are_dropped(
    stage, monkeypatch, logs
):
    monkeypatch.setattr(clock_module, "MAX_EVENTS", 5)
    stage.break_part("on_events")
    groups = [GROUP - x for x in range(9)]
    for chat_id in groups[:5]:
        await stage.join(chat_id=chat_id)
    await stage.ring()
    assert "simulated" in logs[-1]
    for chat_id in groups[5:8]:
        await stage.join(chat_id=chat_id)
    await stage.ring()
    assert "lost 3 events" in logs[-1]
    assert [len(x) for x in stage.diary.batches] == [5, 8]
    stage.hook = None
    await stage.join(chat_id=groups[8])
    await stage.ring()
    assert [x.chat_id for x in stage.diary.events] == groups[3:]


@pytest.mark.parametrize("broken", [0, 1])
async def test_error_of_an_addition_is_nothing_for_the_others(
    new_stage, broken
):
    diaries = [Diary(), Diary()]
    stage = new_stage(*diaries)
    save = diaries[broken].on_events

    async def fail(house, events):
        raise RuntimeError("simulated")

    diaries[broken].on_events = fail
    await stage.join(1, minutes=60)
    await stage.wait(200)
    await stage.join(2, chat_id=GROUP_2)
    await stage.wait(65)
    healthy = diaries[1 - broken]
    assert [x.chat_id for x in healthy.events] == [GROUP, GROUP_2]
    assert [len(x) for x in healthy.batches] == [1, 1]
    diaries[broken].on_events = save
    await stage.wait(65)
    assert [len(x) for x in diaries[broken].batches] == [2]
    assert diaries[broken].events == healthy.events


async def test_events_of_an_addition_that_is_gone_are_dropped(new_stage):
    broken, diary = Simple(), Diary()

    async def fail(house, events):
        raise RuntimeError("simulated")

    broken.on_events = fail
    stage = new_stage(broken, diary)
    stage.diary = diary
    await stage.join(minutes=60)
    await stage.wait(300)
    # Somebody takes it away and deploys
    stage.house.additions = [diary]
    await stage.ring()
    assert stage.alarm == 3602
    assert diary.names == ["joined"]


async def test_addition_that_hangs_does_not_stop_the_clock(
    stage, monkeypatch, logs
):
    monkeypatch.setattr(clock_module, "ADDITION_LIMIT", 0.01)
    await stage.join(1)
    stage.once("on_events", lambda: asyncio.sleep(1))
    await stage.ring()
    assert "TimeoutError" in logs[-2]
    assert "lost 1 events" in logs[-1]
    await stage.join(2, chat_id=GROUP_2)
    await stage.wait(65)
    # The first one could be saved already, nobody knows it
    assert [x.chat_id for x in stage.diary.events] == [GROUP_2]
    await stage.finish()
    assert stage.removed_people == [1, 2]


async def test_addition_with_an_error_of_its_own_limit_gets_them_again(stage):
    async def fail():
        raise TimeoutError

    stage.once("on_events", fail)
    await stage.join()
    await stage.wait(130)
    assert stage.diary.names == ["joined"]


class Simple(Addition):
    """It hears events one by one, and one of them is too much for it."""

    def __init__(self, bad=None):
        self.heard = []
        self.bad = bad

    async def on_event(self, door, event):
        self.heard.append((door.bot.id, event.name, event.chat_id))
        assert isinstance(event, GroupEvent)
        if len(self.heard) == self.bad:
            raise RuntimeError("simulated")


@pytest.mark.parametrize("bad", [None, 1, 2, 4])
async def test_addition_can_hear_events_one_by_one(new_stage, bad):
    simple = Simple(bad)
    stage = new_stage(simple)
    await stage.join(1)
    await stage.join(2, **OTHER_PLACE)
    await stage.take(1)
    await stage.take(2, "left", **OTHER_PLACE)
    await stage.wait(200)
    assert simple.heard == [
        (MAIN, "joined", GROUP),
        (SECOND, "joined", GROUP_2),
        (MAIN, "confirmed", GROUP),
        (SECOND, "left", GROUP_2),
    ]
    # Every bot is looked up only once
    assert [x for x, _ in stage.visits] == ["find_door"] * 2


async def test_slow_addition_loses_only_events_that_it_got(
    new_stage, monkeypatch, logs
):
    monkeypatch.setattr(clock_module, "ADDITION_LIMIT", 0.01)
    simple = Simple()
    stage = new_stage(simple)
    hear = simple.on_event

    async def hang(door, event):
        await hear(door, event)
        if len(simple.heard) == 2:
            await asyncio.sleep(1)

    simple.on_event = hang
    groups = [GROUP - x for x in range(12)]
    for chat_id in groups:
        await stage.join(chat_id=chat_id, minutes=60)
    await stage.wait(200)
    # Nobody knows if the second one was sent, so the first five do not come
    # again. The others were not even tried
    assert [x for *_, x in simple.heard] == groups[:2] + groups[5:]
    assert "Simple has lost 5 events\n" in logs
    assert stage.runs == [62, 122, 122]


async def test_events_one_by_one_are_only_a_few_in_a_run(new_stage):
    """Each of them can be a message, and a run can send only 50."""
    simple = Simple()
    stage = new_stage(simple)
    numbers = []
    for user_id in range(1, 13):
        await stage.join(user_id, chat_id=GROUP - user_id, minutes=60)
    await stage.wait(1)
    for _ in range(3):
        await stage.ring()
        numbers.append(len(simple.heard))
    assert numbers == [5, 10, 12]
    assert stage.runs == [62] * 3
    assert stage.alarm == 3602
    assert [x for *_, x in simple.heard] == [GROUP - x for x in range(1, 13)]


@pytest.mark.parametrize("is_gone", [True, False])
async def test_bot_that_is_not_found_loses_only_its_events(new_stage, is_gone):
    simple = Simple()
    stage = new_stage(simple)
    await stage.join(1)
    await stage.join(2, **OTHER_PLACE)
    await stage.take(1)
    if is_gone:
        del stage.doors[SECOND]
    else:
        stage.break_part("find_door", SECOND)
    await stage.wait(200)
    assert [name for _, name, _ in simple.heard] == ["joined", "confirmed"]


async def test_addition_can_hear_only_events_together(new_stage):
    heard = []

    class Together(Addition):
        async def on_events(self, house, events):
            heard.append([x.name for x in events])

    stage = new_stage(Together())
    await stage.join()
    await stage.take()
    await stage.wait(200)
    assert heard == [["joined", "confirmed"]]


async def test_addition_can_take_events_out_of_its_list(new_stage):
    heard = []

    class Taker(Addition):
        async def on_events(self, house, events):
            while events:
                heard.append(events.pop().name)

    stage = new_stage(Taker())
    await stage.join()
    await stage.take()
    await stage.wait(200)
    assert heard == ["confirmed", "joined"]


@pytest.mark.parametrize("is_first", [True, False])
async def test_rest_of_one_addition_does_not_wait_for_another(
    new_stage, is_first
):
    simple, diary = Simple(), Diary()
    stage = new_stage(*(
        (simple, diary) if is_first else (diary, simple)
    ))
    diary.stage = stage
    await stage.join_together(7)
    await stage.wait(63)
    assert len(simple.heard) == 7
    # And the other one does not get them again
    assert [len(x) for x in diary.batches] == [7]


@pytest.mark.parametrize("is_first", [True, False])
@pytest.mark.parametrize("is_broken", [True, False])
async def test_addition_has_its_turn_once_a_minute(
    new_stage, is_first, is_broken
):
    """Also while a slow one gets its many events in parts."""
    simple, diary = Simple(), Diary()
    stage = new_stage(*(
        (simple, diary) if is_first else (diary, simple)
    ))
    diary.stage = stage
    stage.forgets = False
    turns = []
    hear = simple.on_event

    async def be_slow(door, event):
        await hear(door, event)
        stage.time += 4

    async def hook(part, key):
        if part == "on_events":
            turns.append(stage.time)
            # Something happens all the time
            await stage.join(100 + len(turns), chat_id=GROUP_2, minutes=600)
            if is_broken:
                raise RuntimeError("simulated")

    simple.on_event = be_slow
    stage.hook = hook
    for user_id in range(1, 61):
        await stage.join(user_id, chat_id=GROUP - 10 - user_id, minutes=600)
    await stage.wait(250)
    # The slow one has five events in every run, and each run is 20 seconds
    assert stage.runs == [62 + 20 * x for x in range(11)]
    assert len(simple.heard) == 55
    assert [x - turns[0] for x in turns] == [0, 60, 120, 180]


async def test_addition_that_does_not_listen_costs_nothing(new_stage):
    stage = new_stage(Addition())
    await stage.join()
    await stage.wait(200)
    assert stage.visits == []


# ---- jobs


@pytest.mark.parametrize(
    ("job", "now", "expected"),
    [
        (Job("x", nothing, 600), 0, 600),
        (Job("x", nothing, 600), 599.9, 600),
        # Every day at 03:00
        (Job("x", nothing, 86400, 10800), 0, 19 * 3600),
        (Job("x", nothing, 86400, 10800), 19 * 3600, 43 * 3600),
        # On Monday at 07:00
        (Job("x", nothing, 604800, 370800), 0, 71 * 3600),
    ],
)
def test_next_time_of_a_job(job, now, expected):
    assert job.get_next(START + now) == START + expected


@pytest.mark.parametrize("period", [0, -60])
def test_job_needs_a_period(period):
    with pytest.raises(ValueError, match="count"):
        Job("count", nothing, period)


async def test_jobs_start_at_their_times(stage):
    stage.diary.jobs = [
        Job("often", nothing, 600),
        # At 08:30, and now it is 08:00
        Job("daily", nothing, 86400, 8 * 3600 + 1800),
    ]
    await stage.clock.wake()
    await stage.wait(2500)
    assert stage.clock.asked == [
        # A new one starts in the next run
        (2, ["daily", "often"]),
        (600, ["often"]),
        (1200, ["often"]),
        (1800, ["daily", "often"]),
        (2400, ["often"]),
    ]
    assert stage.runs == [2, 600, 1200, 1800, 2400]


async def test_wake_does_not_start_a_job_again(stage):
    stage.diary.jobs = [Job("count", nothing, 600)]
    for _ in range(100):
        await stage.clock.wake()
        await stage.wait(5)
    assert [names for _, names in stage.clock.asked] == [["count"]]
    assert stage.runs == [2]


async def test_job_of_a_week_does_not_wait_for_a_week_after_a_stop(stage):
    week = 7 * 86400
    stage.diary.jobs = [Job("week", nothing, week)]
    during = []

    async def look():
        times = stage.clock.schedule._get_job_times(["week"])
        during.append(times["week"] - START)

    stage.once("ask_hand", look)
    await stage.clock.wake()
    await stage.ring()
    # If the clock stops at this moment, the job starts again in 10 minutes
    assert during == [602]
    assert stage.alarm == Job("week", nothing, week).get_next(START) - START


@pytest.mark.parametrize("period", [300, 86400])
@pytest.mark.parametrize("trouble", ["unfinished", "error", "silence"])
async def test_unfinished_job_starts_again_soon(
    stage, monkeypatch, trouble, period
):
    monkeypatch.setattr(clock_module, "JOBS_LIMIT", 0.01)
    stage.diary.jobs = [
        Job("count", nothing, period),
        Job("other", nothing, 86400),
    ]
    if trouble == "unfinished":
        stage.clock.unfinished = ["count"]
    elif trouble == "error":
        stage.break_part("ask_hand")
    else:
        stage.once("ask_hand", lambda: asyncio.sleep(1))
    await stage.clock.wake()
    await stage.ring()
    again = min(period, 602)
    assert stage.alarm == again
    stage.hook = None
    stage.clock.unfinished = []
    await stage.ring()
    # Nobody knows which one was the problem if there was no answer
    is_both = trouble != "unfinished" and period > 600
    names = ["count", "other"] if is_both else ["count"]
    assert stage.clock.asked[1:] == [(again, names)]


async def test_slow_job_does_not_delay_people(stage):
    await stage.join_together(25, minutes=1)
    stage.diary.jobs = [Job("count", nothing, 86400)]
    removed = []

    async def look():
        removed.append(len(stage.removed))

    # The next run waits until the hand has answered, so it is asked after
    # everybody is removed
    stage.once("ask_hand", look)
    await stage.wait(70)
    assert removed == [25]
    assert len(stage.runs) == 3
    assert stage.alarm == 16 * 3600


async def test_old_job_is_ignored(stage):
    stage.diary.jobs = [Job("old", nothing, 600)]
    stage.clock.unfinished = ["older"]
    await stage.clock.wake()
    await stage.ring()
    stage.diary.jobs = []
    await stage.finish()
    assert stage.clock.asked == [(2, ["old"])]


async def test_hand_does_the_jobs_it_is_asked_for(stage):
    done = []

    async def good(house):
        assert house is stage.house
        done.append("good")

    async def more(house):
        done.append("more")
        return True

    async def bad(house):
        done.append("bad")
        raise RuntimeError("simulated")

    stage.diary.jobs = [
        Job("bad", bad, 600),
        Job("good", good, 600),
        Job("more", more, 600),
    ]
    assert sorted(await do_jobs(stage.house)) == ["bad", "more"]
    assert sorted(done) == ["bad", "good", "more"]
    done.clear()
    # Nobody has done the other one, so it can't wait for its next time
    assert await do_jobs(stage.house, ["good", "unknown"]) == ["unknown"]
    assert done == ["good"]


# ---- trouble


async def test_next_alarm_is_set_before_the_work(stage):
    alarms = {}

    async def hook(part, key):
        alarms[part] = stage.alarm

    stage.hook = hook
    await stage.join(minutes=1)
    stage.diary.jobs = [Job("count", nothing, 600)]
    await stage.ring()
    assert alarms.keys() >= {
        "find_door",
        "GetChatMember",
        "UnbanChatMember",
        "on_events",
        "ask_hand",
    }
    assert all(122 <= x <= 124 for x in alarms.values())


@pytest.mark.parametrize(
    "part", ["find_door", "groups", "GetChatMember", "UnbanChatMember"]
)
async def test_trouble_with_one_group_is_only_a_delay_for_it(stage, part):
    await stage.join(1, minutes=1)
    await stage.join(2, minutes=1, **OTHER_PLACE)
    # The other bot has the same person in the same group
    await stage.join(2, minutes=5, chat_id=GROUP_2)
    stage.break_part(part, GROUP_2 if part == "groups" else SECOND)
    await stage.ring()
    assert stage.removed == [(62, 1)]
    stage.hook = None
    await stage.finish()
    _, (retried_at, *retried), last = stage.telegram.removed
    assert 122 <= retried_at <= 124
    assert retried == [SECOND, GROUP_2, 2]
    assert last == (302, MAIN, GROUP_2, 2)
    assert stage.diary.names == ["joined"] * 3 + ["removed"] * 3


@pytest.mark.parametrize("place", [MAIN, SECOND, GROUP, GROUP_2])
async def test_trouble_is_no_delay_for_the_same_people_in_another_place(
    bare, place
):
    is_bot = place in (MAIN, SECOND)
    other = {"bot_id": SECOND} if is_bot else {"chat_id": GROUP_2}
    # They are too many for one run
    await bare.join_together(9)
    await bare.join_together(9, **other)
    bare.break_part("GetChatMember", place)
    await bare.wait(310)
    assert sorted(bare.removed) == [(302, x) for x in range(1, 10)]
    bare.hook = None
    await bare.finish()
    assert len(bare.removed) == 18


async def test_refused_removal_is_told_and_not_tried_again(stage):
    await stage.join(minutes=1)
    stage.telegram.errors["UnbanChatMember"] = TelegramBadRequest
    await stage.finish()
    assert stage.runs == [62]
    assert stage.removed == []
    assert stage.diary.names == ["joined", "failed"]


@pytest.mark.parametrize(
    "broken", ["find_door", "on_events", "ask_hand", "slow hand"]
)
async def test_broken_part_does_not_stop_the_others(
    stage, monkeypatch, logs, broken
):
    monkeypatch.setattr(clock_module, "JOBS_LIMIT", 0.01)
    await stage.join(1, minutes=1)
    await stage.join(2)
    stage.diary.jobs = [Job("count", nothing, 60)]
    if broken == "slow hand":
        stage.once("ask_hand", lambda: asyncio.sleep(1))
    else:
        stage.break_part(broken)
    await stage.ring()
    assert {"find_door", "on_events", "ask_hand"} <= {
        part for part, _ in stage.visits
    }
    assert logs
    stage.hook = None
    await stage.wait(65)
    [(at, user_id)] = stage.removed
    assert user_id == 1
    assert 122 <= at <= 124 if broken == "find_door" else at == 62
    assert stage.diary.names == ["joined", "joined", "removed"]
    assert [names for _, names in stage.clock.asked] == [["count"]] * 2


@pytest.mark.parametrize("part", ["find_door", "is_blocked"])
async def test_lookup_that_hangs_is_only_a_delay_for_its_group(
    stage, monkeypatch, logs, part
):
    monkeypatch.setattr(clock_module, "ADDITION_LIMIT", 0.01)
    await stage.join(1, minutes=1)
    await stage.join(2, minutes=1, **OTHER_PLACE)

    async def hang(asked, key):
        if asked == part and {SECOND, GROUP_2} & set(key):
            await asyncio.sleep(1)

    stage.hook = hang
    await stage.ring()
    assert stage.removed == [(62, 1)]
    # This error has no text of its own
    assert "will retry: TimeoutError" in logs[-1]
    assert stage.diary.names == ["joined", "joined", "removed"]
    stage.hook = None
    await stage.finish()
    assert [x for _, x in stage.removed] == [1, 2]
    assert 122 <= stage.removed[1][0] <= 124


async def give_up(*args):
    """What a task does that somebody has cancelled, no Exception for Python."""
    raise asyncio.CancelledError


@pytest.mark.parametrize("name", ["on_event", "on_events"])
async def test_cancelled_task_of_an_addition_stops_nothing(new_stage, name):
    broken, diary = Simple(), Diary()
    tries = []

    async def fail(*args):
        tries.append(args)
        await give_up()

    setattr(broken, name, fail)
    stage = new_stage(broken, diary)
    diary.stage = stage
    await stage.join(minutes=60)
    await stage.wait(200)
    assert diary.names == ["joined"]
    # A message could be sent already, so it must not come every minute
    assert len(tries) == 1


async def test_cancelled_task_in_a_job_stops_nothing(new_stage):
    broken, diary = Simple(), Diary()
    broken.get_jobs = lambda: [Job("first", give_up, 60)]
    diary.jobs = [Job("second", nothing, 60)]
    stage = new_stage(broken, diary)
    assert await do_jobs(stage.house) == ["first"]


async def test_cancelled_call_of_the_hand_stops_nothing(stage):
    stage.diary.jobs = [Job("count", nothing, 86400)]
    await stage.clock.wake()
    stage.once("ask_hand", give_up)
    await stage.ring()
    # The hand could have done nothing, so it is asked again soon
    assert stage.alarm == 602
    await stage.ring()
    assert [names for _, names in stage.clock.asked] == [["count"]] * 2
    assert stage.alarm == 16 * 3600


async def test_cancelled_lookup_is_only_a_delay_for_its_group(stage):
    await stage.join(1, minutes=1)
    await stage.join(2, minutes=1, **OTHER_PLACE)

    async def hook(part, key):
        if part == "find_door" and SECOND in key:
            await give_up()

    stage.hook = hook
    await stage.ring()
    assert stage.removed == [(62, 1)]
    assert stage.diary.names == ["joined", "joined", "removed"]
    stage.hook = None
    await stage.finish()
    assert [x for _, x in stage.removed] == [1, 2]


async def test_two_jobs_with_the_same_name_are_told(new_stage, logs):
    """Only one of them would work, and nobody would know why."""
    diaries = [Diary(), Diary()]
    for diary in diaries:
        diary.jobs = [Job("count", nothing, 600)]
    stage = new_stage(*diaries)
    await stage.clock.wake()
    assert {*logs} == {"Only one job can have the name count\n"}


async def test_addition_without_its_list_of_jobs_stops_nothing(stage):
    def fail():
        raise RuntimeError("simulated")

    stage.diary.get_jobs = fail
    await stage.clock.wake()
    await stage.wait(10)
    await stage.join(1, minutes=1)
    await stage.join(2)
    await stage.wait(320)
    assert stage.removed == [(72, 1), (312, 2)]
    assert stage.diary.names == ["joined"] * 2 + ["removed"] * 2
    # Nobody comes any more, but the clock asks again
    del stage.diary.get_jobs
    stage.diary.jobs = [Job("count", nothing, 86400)]
    await stage.wait(600)
    assert stage.clock.asked == [(2, ["Diary"]), (600, ["count"])]
    assert stage.alarm > 3600


@pytest.mark.parametrize("first", [0, 1])
async def test_addition_that_knows_its_jobs_every_other_time(stage, first):
    answers = count(first)

    def get_jobs():
        if next(answers) % 2:
            raise RuntimeError("simulated")
        return [Job("count", nothing, 600)]

    stage.diary.get_jobs = get_jobs
    await stage.clock.wake()
    await stage.join(minutes=1)
    await stage.wait(1900)
    assert stage.removed == [(62, 1)]
    asked = [names for _, names in stage.clock.asked]
    # The job that it has told, or the question which ones it has
    assert all(x in (["count"], ["Diary"]) for x in asked)
    assert len(asked) >= 3


async def test_hand_can_do_the_job_of_an_addition_that_fails(stage):
    def fail():
        raise RuntimeError("simulated")

    stage.diary.get_jobs = fail
    assert await do_jobs(stage.house, ["Diary"]) == []


async def begin(stage):
    """Two people are silent, one presses the button, and there is a job."""
    await stage.join(1, minutes=1)
    await stage.join(2, minutes=3, **OTHER_PLACE)
    await stage.join(3, minutes=3)
    assert await stage.take(3)
    stage.diary.jobs = [Job("count", nothing, 600)]


def check_the_end(stage, number, lost_events=0):
    """Whatever went wrong at step "number", the clock has done its work."""
    assert stage.telegram.inside == {(MAIN, GROUP, 3)}, number
    assert stage.removed_people == [1, 2], number
    # Telegram can say that they have left already if it is asked again
    events = {*stage.diary.events}
    names = [x.name.replace("left", "removed") for x in events]
    expected = ["confirmed", "joined", "joined", "removed", "removed"]
    assert len(expected) - len(names) <= lost_events, number
    assert set(names) == set(expected), number
    # A job that stops the clock must not do it again and again
    times = [at for at, _ in stage.clock.asked]
    assert all(b - a > 60 for a, b in pairwise(times)), number
    assert times[-1] >= 1200, number


async def test_storage_that_fails_once(new_stage):
    class StorageError(Exception):
        pass

    async def play(number):
        stage = new_stage(Diary())
        await begin(stage)
        steps = count(1)

        def fail_once(work):
            def call(*args):
                if next(steps) == number:
                    raise StorageError
                return work(*args)

            return call

        for name in ("exec", "getAlarm", "setAlarm", "deleteAlarm"):
            work = getattr(stage.storage, name)
            setattr(stage.storage, name, fail_once(work))
        while stage.time < 1300:
            try:
                await stage.ring()
            except StorageError:
                if stage.alarm is None:
                    # Cloudflare itself starts a failed run again
                    stage.storage.alarm = time.time() + 2
        # The storage could fail just when an event had to be saved
        check_the_end(stage, number, lost_events=1)
        return next(steps) > number

    number = 1
    while await play(number):
        number += 1
    assert number > 10


async def test_full_list_of_events_costs_only_numbers(stage, logs):
    """Cloudflare limits the size of a row."""
    work = stage.storage.exec

    def fail(sql, *values):
        if "INTO events" in sql:
            raise RuntimeError("too big")
        return work(sql, *values)

    stage.storage.exec = fail
    await stage.join(1)
    await stage.join(2)
    # The button has to know whom to let in
    assert (await stage.take(1)).user_id == 1
    await stage.finish()
    assert stage.removed_people == [2]
    assert stage.diary.events == []
    assert logs.count("Diary has lost 1 event: RuntimeError\n") == 4


async def test_clock_that_is_stopped_in_the_middle(new_stage):
    class Stopped(BaseException):
        pass

    async def play(number):
        stage = new_stage(Diary())
        await begin(stage)
        saved = None

        async def stop(part, key):
            nonlocal saved
            if len(stage.visits) == number:
                saved = SlowStorage()
                stage.storage.d1.connection.backup(saved.d1.connection)
                saved.alarm = stage.storage.alarm
            if len(stage.visits) >= number:
                raise Stopped

        stage.hook = stop
        while stage.time < 1300:
            with suppress(Stopped):
                await stage.ring()
            if saved:
                # Everything after that moment has never happened
                rest = asyncio.all_tasks() - {asyncio.current_task()}
                for task in rest:
                    task.cancel()
                await asyncio.gather(*rest, return_exceptions=True)
                stage.clock.restart(saved)
                assert stage.alarm is not None, number
                stage.hook = saved = None
        check_the_end(stage, number)
        return len(stage.visits) > number

    number = 1
    while await play(number):
        number += 1
    assert number > 10


@pytest.mark.parametrize("part", ["on_events", "job"])
async def test_log_of_the_clock_has_no_people(stage, logs, part):
    # aiogram can't read a new kind of answer, and its error had all of it
    person = {"id": 555000111, "first_name": "Olena"}
    answer = json.dumps({"ok": True, "result": {"status": "?", "user": person}})
    question = GetChatMember(chat_id=GROUP, user_id=person["id"])

    async def fail(*args):
        ServerSession().check_response(
            stage.doors[MAIN].bot, question, 200, answer
        )

    if part == "job":
        stage.diary.jobs = [Job("count", fail, 600)]
        assert await do_jobs(stage.house) == ["count"]
    else:
        stage.hook = fail
        await stage.join(person["id"])
        await stage.ring()
    assert "ValidationError" in "".join(logs)
    assert not [x for x in logs if "555000111" in x or "Olena" in x]


@pytest.mark.parametrize("part", ["find_door", "UnbanChatMember"])
async def test_log_of_the_clock_has_no_people_after_trouble(stage, logs, part):
    await stage.join(555000111, minutes=1)
    stage.break_part(part)
    await stage.wait(200)
    assert "555000111" not in "".join(logs)


async def test_additions_do_not_see_people(stage):
    await stage.join(555000111, minutes=1)
    await stage.finish()
    assert NewcomerEvent._fields == ("time", "bot_id", "chat_id", "name")
    assert "555000111" not in repr(stage.diary.batches)


# ---- the lists of the old version


async def test_old_lists_keep_their_times(stage):
    ends = {1: -500, 2: 30, 3: 400, 4: 3600}
    await stage.adopt(*((Newcomer(GROUP, x), y) for x, y in ends.items()))
    await stage.finish()
    assert stage.removed_people == [1, 2, 3, 4]
    for at, user_id in stage.removed:
        assert 0 <= at - max(ends[user_id], 0) <= 62
    # The old version has already told that they joined
    assert stage.diary.names == ["removed"] * 4


async def test_old_list_brings_the_alarm_closer(bare):
    await bare.join(1, minutes=60)
    await bare.adopt((Newcomer(GROUP, 2), 300))
    assert bare.alarm == 302
    await bare.finish()
    assert bare.removed == [(302, 2), (3602, 1)]


async def test_old_list_does_not_change_who_is_known(stage):
    newcomer = await stage.join()
    assert await stage.send_button(newcomer)
    old = replace(newcomer, message_id=5, mute_end=5, is_added=True)
    await stage.adopt((old, 30))
    known = replace(newcomer, message_id=77)
    assert await stage.start(newcomer) == known
    await stage.finish()
    assert stage.removed == [(302, 1)]
    assert stage.diary.names == ["joined", "removed"]


async def test_old_list_that_comes_twice_is_the_same(stage):
    rows = [(Newcomer(GROUP, x, 77), 100) for x in range(1, 4)]
    await stage.adopt(*rows)
    await stage.wait(50)
    await stage.adopt(*rows)
    await stage.finish()
    assert stage.removed == [(102, 1), (102, 2), (102, 3)]
    assert stage.diary.names == ["removed"] * 3


# ---- stories


@pytest.mark.parametrize("people", [12, 60, 240])
async def test_hour_with_people_who_come_at_odd_times(stage, people):
    plan, ends = [], {}
    for number in range(1, people + 1):
        at = number * 1097 % 3600
        minutes = number % 7 + 1
        plan.append((at, stage.join, (number, minutes)))
        if number % 3:
            ends[number] = at + minutes * 60
        else:
            plan.append((at + number % 50 + 3, stage.take, (number,)))
    for at, action, args in sorted(plan, key=lambda x: x[0]):
        await stage.wait(at - stage.time)
        await action(*args)
    await stage.finish()

    assert stage.removed_people == sorted(ends)
    for at, number in stage.removed:
        assert 0 <= at - ends[number] <= 62, number
    names = stage.diary.names
    assert names.count("joined") == people
    assert names.count("confirmed") == people - len(ends)
    assert names.count("removed") == len(ends)
    assert stage.shortest_pause >= 60
    assert all(x.time <= y.time for x, y in pairwise(stage.diary.events))


class Story:
    """What happens by chance, and a simple model of what has to come of it."""

    def __init__(self, stage, seed):
        self.stage = stage
        self.inside = stage.telegram.inside
        self.random = random.Random(seed)
        self.waiting = {}
        self.events = []
        self.trouble = 0.1
        self.troubles = []
        self.is_gone = {}
        # Telegram is removing them just now
        self.leaving = set()
        # Runs after which somebody was still due
        self.crowded = set()
        stage.hook = self.visit
        stage.ring = self.ring

    async def ring(self):
        await Stage.ring(self.stage)
        run = self.stage.runs[-1]
        if any(self.is_over(x, run) for x in self.waiting):
            self.crowded.add(run)

    def chance(self, probability):
        return self.random.random() < probability

    def tell(self, key, name):
        self.events.append((int(time.time()), *key[:2], name))

    def fail(self, error=TelegramServerError):
        if self.chance(self.trouble):
            self.troubles.append(self.stage.time)
            raise error(method=None, message="simulated")

    def is_over(self, key, now=None):
        # Parts of a second have their own test
        return key in self.waiting and (
            self.waiting[key][1] - 1 <= (now or self.stage.time)
        )

    async def visit(self, part, key):
        """The clock asks something, and other things happen meanwhile."""
        if part == "UnbanChatMember":
            self.leaving.add(key)
        for _ in range(self.random.randrange(3)):
            await asyncio.sleep(0)
        # Telegram and the database need some time
        self.stage.time = round(self.stage.time + self.random.random() / 9, 3)
        if self.trouble and self.chance(0.1):
            await self.act()

        if part == "UnbanChatMember":
            self.leaving.discard(key)
            self.fail()
            self.leaving.add(key)
        elif part == "after UnbanChatMember":
            self.leaving.discard(key)
            assert self.is_over(key), key
            # Sometimes the answer is lost
            self.fail(TelegramNetworkError)
            _, end = self.waiting.pop(key)
            # They wait longer after each trouble, and then for the run
            troubles = sum(x >= end - 1 for x in self.troubles)
            pauses = (60 * 2 ** min(x, 4) + 65 for x in range(troubles))
            assert self.stage.time - end <= 75 + sum(pauses)
            self.tell(key, "removed")
        elif part == "GetChatMember":
            self.fail()
            self.is_gone[key] = key not in self.inside
        elif part == "after GetChatMember":
            if self.is_gone.pop(key) and self.is_over(key):
                del self.waiting[key]
                self.tell(key, "left")
        elif part in ("find_door", "is_blocked", "groups", "on_events"):
            self.fail()

    async def act(self):
        """Something happens to somebody."""
        stage = self.stage
        bot_id = self.random.choice((MAIN, SECOND))
        chat_id = self.random.choice((GROUP, GROUP_2, GROUP_3))
        user_id = self.random.randint(1, 6)
        key = bot_id, chat_id, user_id
        minutes = self.random.randint(1, 5)
        end = round(stage.time + minutes * 60, 3)
        known, _ = self.waiting.get(key, (None, None))
        newcomer = Newcomer(
            chat_id,
            user_id,
            is_added=self.chance(0.2),
            joined_at=int(time.time()),
        )
        if key in self.leaving:
            return
        if self.chance(0.02) and not self.leaving:
            for other in [x for x in self.waiting if x[:2] == key[:2]]:
                del self.waiting[other]
            await stage.clock.forget_group(bot_id, chat_id)
        elif key not in self.inside or self.chance(0.05):
            if known and known.joined_at == newcomer.joined_at:
                return
            self.waiting[key] = newcomer, end
            self.tell(key, "joined")
            assert await stage.start(newcomer, minutes, bot_id) is None
        elif known is None:
            assert await stage.send_button(newcomer, minutes, bot_id) is False
            assert await stage.take(user_id, "left", bot_id, chat_id) is None
            if key in self.waiting or key in self.leaving:
                return
            if self.chance(0.3):
                self.waiting[key] = newcomer, end
                await stage.adopt((newcomer, end), bot_id=bot_id)
            elif self.chance(0.3):
                self.inside.discard(key)
        elif self.chance(0.1):
            # The clock does not hear about it
            self.inside.discard(key)
        elif self.chance(0.1):
            await stage.adopt((newcomer, 0), bot_id=bot_id)
        elif self.chance(0.1) and not self.is_over(key):
            again = replace(known, message_id=None)
            if known.message_id is None:
                self.waiting[key] = known, end
            assert await stage.start(again, minutes, bot_id) == known
        elif known.message_id is None and self.chance(0.7):
            self.waiting[key] = replace(known, message_id=77), end
            assert await stage.send_button(known, minutes, bot_id) is True
        else:
            name = self.random.choice(("confirmed", "left"))
            del self.waiting[key]
            self.tell(key, name)
            if name == "left":
                self.inside.discard(key)
            assert await stage.take(user_id, name, bot_id, chat_id) == known


@pytest.mark.parametrize("seed", range(30))
async def test_story_by_chance(stage, monkeypatch, seed):
    if seed % 2:
        # Then there are too many people for one run nearly always
        monkeypatch.setattr(clock_module, "PEOPLE_PER_RUN", 2)
        monkeypatch.setattr(clock_module, "PEOPLE_IN_QUEUE", 6)
    story = Story(stage, seed)
    for _ in range(80):
        stage.forgets = story.chance(0.5)
        await stage.wait(story.random.uniform(1, 20))
        await story.act()
    story.trouble = 0
    await stage.finish()
    assert story.waiting == {}
    assert stage.diary.events == story.events
    assert stage.diary.alone == []
    for run, next_run in pairwise(stage.runs):
        assert next_run - run > 59.9 or run in story.crowded
