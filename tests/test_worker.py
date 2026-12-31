"""
The objects of the Worker and the calls between them, in usual Python. The real
ones are only in the slow tests, and these do not have a list of an old version.
"""

import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from aiogram import types as t
from aiogram.exceptions import TelegramNetworkError
from loguru import logger

from doorty.additions import Addition, Job
from doorty.bot import doorty

from .conftest import (
    CHAT,
    USER,
    FakeHouse,
    FakeStorage,
    left,
    make_message,
    member,
    restricted,
)
from .public import MAIN


class JsException(Exception):
    """A problem of Cloudflare."""


class DurableObject:
    def __init__(self, ctx, env):
        self.ctx, self.env = ctx, env


class Stub:
    """An object as others see it: calls have only simple values."""

    def __init__(self, target):
        self.target = target

    def __getattr__(self, name):
        assert not name.startswith("_"), name

        async def call(*args):
            args = json.loads(json.dumps(args))
            answer = await getattr(self.target, name)(*args)
            return json.loads(json.dumps(answer))

        return call


class Binding(dict):
    """All objects of one class by their names, each has its own storage."""

    def __init__(self, kind, env):
        self.kind, self.env = kind, env

    def __missing__(self, name):
        ctx = SimpleNamespace(storage=FakeStorage())
        self[name] = self.kind(ctx, self.env)
        return self[name]

    def getByName(self, name, locationHint=None):
        return Stub(self[name])


class Timers(dict):
    """
    Timers of JavaScript that have not rung yet. Nobody but clearTimeout can
    stop them. A function of Python stays in the memory until it is destroyed.
    """

    def __init__(self):
        self.started = []
        self.functions = set()

    def set(self, function, milliseconds):
        assert function in self.functions
        number = len(self.started) + 1
        self.started.append(milliseconds / 1000)

        def ring():
            del self[number]
            function()

        self[number] = asyncio.get_running_loop().call_later(
            milliseconds / 1000, ring
        )
        return number

    def clear(self, number):
        if number in self:
            self.pop(number).cancel()

    def create_proxy(self, function):
        proxy = MagicMock(side_effect=function)
        proxy.destroy = lambda: self.functions.remove(proxy)
        self.functions.add(proxy)
        return proxy


class Hourly(Addition):
    """An addition with a job, it remembers in which object it has worked."""

    def __init__(self):
        self.starts = 0
        self.names = []

    async def on_events(self, house, events):
        self.names += [x.name for x in events]

    async def work(self, house):
        self.starts += 1

    def get_jobs(self):
        return [Job("hourly", self.work, 3600)]


@pytest.fixture
def place(monkeypatch, telegram):
    """The Worker with its bindings, Cloudflare itself is a stand-in."""
    timers = Timers()
    for name, module in {
        "js": MagicMock(setTimeout=timers.set, clearTimeout=timers.clear),
        "pyodide": MagicMock(),
        "pyodide.ffi": MagicMock(
            JsException=JsException, create_proxy=timers.create_proxy
        ),
        "workers": MagicMock(
            DurableObject=DurableObject, WorkerEntrypoint=DurableObject
        ),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    # Other tests must not get the ones with stand-ins
    parts = ("house", "session", "timeout", "web", "worker")
    names = [f"doorty.cloudflare.{x}" for x in parts]
    for name in names:
        monkeypatch.delitem(sys.modules, name, raising=False)
    with monkeypatch.context() as patch:
        # It chooses where the log goes, the tests have their own place
        patch.setattr(logger, "remove", lambda: None)
        patch.setattr(logger, "add", lambda *args, **kwargs: None)
        worker = import_module("doorty.cloudflare.worker")
    for name in names:
        monkeypatch.delitem(sys.modules, name)
    house = FakeHouse(telegram)
    monkeypatch.setattr(worker, "get_house", lambda: house)
    env = SimpleNamespace(telegram=telegram, house=house, timers=timers)
    env.CLOCK = Binding(worker.Clock, env)
    env.GUARD = Binding(worker.GroupGuard, env)
    env.group = env.GUARD[f"{MAIN}:{CHAT.id}"]
    yield env
    doorty.additions.clear()


async def make_old_list(place, end=300):
    """A person waits in the object of the group, like before 2027."""
    storage, now = place.group.ctx.storage, int(time.time())
    storage.exec(
        "CREATE TABLE newcomers ("
        "chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
        "message_id INTEGER, mute_end INTEGER, is_added INTEGER NOT NULL, "
        "joined_at INTEGER, due_at INTEGER NOT NULL, "
        "PRIMARY KEY (chat_id, user_id))"
    )
    storage.exec(
        "INSERT INTO newcomers VALUES (?, ?, 77, ?, 0, ?, ?)",
        CHAT.id, USER.id, now + 420, now, now + end,
    )
    storage.values = {"bot_id": MAIN}
    await storage.setAlarm((now + end) * 1000)
    place.telegram.members[USER.id] = restricted(
        until_date=datetime.fromtimestamp(now + 420, UTC)
    )


def get_waiting(place):
    rows = place.CLOCK["clock"].sql.exec("SELECT * FROM newcomers").toArray()
    return [(x["bot_id"], x["chat_id"], x["user_id"]) for x in rows]


def make_press():
    data = f"verify_user:confirm:{USER.id}"
    keyboard = [[t.InlineKeyboardButton(text="x", callback_data=data)]]
    me = t.User(id=MAIN, is_bot=True, first_name="Bot")
    update = t.Update(update_id=1, callback_query=t.CallbackQuery(
        id="1",
        from_user=USER,
        chat_instance="x",
        data=data,
        message=make_message(
            user=me,
            text="x",
            reply_markup=t.InlineKeyboardMarkup(inline_keyboard=keyboard),
        ),
    ))
    return update.model_dump_json(exclude_none=True, by_alias=True)


async def test_person_from_the_old_list_can_press_the_button(place):
    """It is the first update of the group after the deploy."""
    await make_old_list(place)
    await place.group.handle(MAIN, make_press())
    lifted = place.telegram.last("RestrictChatMember")
    assert lifted.user_id == USER.id
    assert lifted.permissions.can_send_messages
    assert get_waiting(place) == []
    assert place.group.ctx.storage.alarm is None


async def test_old_alarm_removes_nobody_twice(place):
    """Nothing happens in the group, so only its old alarm rings."""
    await make_old_list(place, end=-1)
    await place.group.alarm()
    assert get_waiting(place) == [(MAIN, CHAT.id, USER.id)]
    clock = place.CLOCK["clock"]
    assert 0 < clock.storage.alarm - time.time() < 3
    for _ in range(2):
        await clock.alarm()
        await place.group.alarm()
    assert place.telegram.names.count("UnbanChatMember") == 1
    assert get_waiting(place) == []


async def test_old_list_stays_until_the_clock_answers(place, monkeypatch):
    await make_old_list(place)
    clock = place.CLOCK["clock"]
    adopt = clock.adopt

    async def fail(*args):
        monkeypatch.setattr(clock, "adopt", adopt)
        raise JsException("simulated")

    monkeypatch.setattr(clock, "adopt", fail)
    # Telegram sends the update again
    with pytest.raises(JsException):
        await place.group.handle(MAIN, make_press())
    assert place.telegram.calls == []
    await place.group.handle(MAIN, make_press())
    assert "RestrictChatMember" in place.telegram.names


async def test_old_list_is_looked_for_only_once(place):
    asked = []
    work = place.group.ctx.storage.exec
    place.group.ctx.storage.exec = lambda sql: asked.append(sql) or work(sql)
    for _ in range(3):
        await place.group.handle(MAIN, make_press())
    assert len(asked) == 1


async def test_jobs_are_done_in_another_object(place):
    addition = Hourly()
    place.house.additions = [addition]
    clock = place.CLOCK["clock"]
    await clock.wake()
    await clock.alarm()
    assert addition.starts == 1
    assert set(place.CLOCK) == {"clock", "hand"}
    # The next time is saved, so the answer of the hand has come back
    [job] = clock.sql.exec("SELECT * FROM jobs").toArray()
    assert job["next_at"] % 3600 == 0
    assert place.CLOCK["hand"].sql.exec("SELECT * FROM jobs").toArray() == []


async def test_no_timer_is_left_after_a_run(place):
    """It would keep the object awake, and Cloudflare counts this time."""
    addition = Hourly()
    place.house.additions = [addition]
    await make_old_list(place, end=-1)
    await place.group.alarm()
    await place.CLOCK["clock"].alarm()
    assert addition.starts == 1
    assert addition.names == ["removed"]
    # The lookup of the bot, the events and the jobs have had a limit
    assert place.timers.started == [45, 45, 30]
    assert place.timers == {}
    assert place.timers.functions == set()


async def test_limit_stops_what_hangs(place):
    timeout = place.CLOCK["clock"].timeout
    begin = time.monotonic()
    with pytest.raises(TimeoutError):
        async with timeout(0.05) as limit:
            await asyncio.sleep(5)
    assert 0.04 < time.monotonic() - begin < 2
    assert limit.expired()
    assert place.timers == {}
    assert place.timers.functions == set()


@pytest.mark.parametrize("error", [
    RuntimeError, TimeoutError, asyncio.CancelledError
])
async def test_limit_does_not_change_other_errors(place, error):
    timeout = place.CLOCK["clock"].timeout
    with pytest.raises(error):
        async with timeout(5) as limit:
            raise error
    # The clock has to know who has stopped the work
    assert not limit.expired()
    assert place.timers == {}
    assert place.timers.functions == set()


@pytest.mark.parametrize("error", [
    TelegramNetworkError(method=None, message="simulated"),
    JsException("simulated"),
])
async def test_errors_that_pass_by_themselves_go_to_telegram(
    place, monkeypatch, error
):
    async def fail(*args):
        raise error

    monkeypatch.setattr(doorty, "feed", fail)
    with pytest.raises(type(error)):
        await place.group.handle(MAIN, make_press())


@pytest.mark.parametrize("part", ["bot", "update"])
async def test_other_errors_would_only_come_again(place, monkeypatch, part):
    lines = []
    number = logger.add(lambda x: lines.append(str(x)), format="{message}")
    update = t.Update(update_id=1, chat_member=t.ChatMemberUpdated(
        chat=CHAT,
        from_user=USER,
        date=1,
        old_chat_member=left(),
        new_chat_member=member(),
    )).model_dump(exclude_none=True, by_alias=True, mode="json")
    if part == "update":
        # A new kind of members that this version does not know
        update["chat_member"]["new_chat_member"]["status"] = "guest"
    else:
        async def fail(*args):
            raise RuntimeError("simulated")

        monkeypatch.setattr(doorty, "feed", fail)
    try:
        await place.group.handle(MAIN, json.dumps(update))
    finally:
        logger.remove(number)
    [line] = lines
    assert "Update skipped" in line
    assert USER.first_name not in line
