import os

PREFIX = "doorty_"
for name in [x for x in os.environ if x.startswith((PREFIX, "sastb_"))]:
    del os.environ[name]
os.environ.update(
    {
        f"{PREFIX}telegram__token": "123456789:" + "A" * 35,
        f"{PREFIX}telegram__webhook_base_url": "https://example.invalid",
        f"{PREFIX}telegram__webhook_secret_token": "tests-only",
        # ADMIN from below
        f"{PREFIX}administrators": "1",
    }
)

from doorty.config import Settings

# Tests must not see the real bot
Settings.model_config["env_file"] = None

import json
import sqlite3
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from aiogram import Bot
from aiogram import types as t
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession

from doorty.additions import Addition
from doorty.bot import doorty
from doorty.cloudflare.clock import Schedule
from doorty.cloudflare.database import D1Database
from doorty.cloudflare.newcomers import ClockNewcomers
from doorty.house import House
from doorty.modules.bot.remove_silent import remove_silent
from doorty.modules.bot.routes import member_join
from doorty.server.app import Server
from doorty.server.database import MIGRATIONS

CHAT = t.Chat(id=-1001234567890, type="supergroup", title="Group")
USER = t.User(id=555, is_bot=False, first_name="New")
ADMIN = t.User(id=1, is_bot=False, first_name="Admin")
OTHER = t.User(id=2, is_bot=False, first_name="Other")
RIGHTS = {
    k: False
    for k, v in t.ChatMemberAdministrator.model_fields.items()
    if k.startswith(("can_", "is_")) and v.is_required()
}
LIMITS = {
    k: False
    for k, v in t.ChatMemberRestricted.model_fields.items()
    if k.startswith("can_") and v.is_required()
}


def left(user=USER):
    return t.ChatMemberLeft(user=user)


def member(user=USER):
    return t.ChatMemberMember(user=user)


def restricted(is_member=True, user=USER, until_date=None):
    return t.ChatMemberRestricted(
        user=user,
        is_member=is_member,
        until_date=until_date or datetime.now(UTC) + timedelta(minutes=7),
        **LIMITS,
    )


def admin(user=ADMIN, can_ban=True):
    return t.ChatMemberAdministrator(
        user=user, **{**RIGHTS, "can_restrict_members": can_ban}
    )


class FakeTelegram(BaseSession):
    """Answers instead of Telegram and remembers requests."""

    def __init__(self):
        super().__init__()
        self.calls = []
        self.errors = {}
        self.members = {}

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        yield b""

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        self.calls.append(method)
        if name in self.errors:
            error = self.errors[name]
            raise error(method=method, message="simulated")
        if name == "GetMe":
            return t.BotFullInfo.model_construct(
                id=bot.id,
                is_bot=True,
                first_name="Bot",
                username="test_bot",
                active_usernames=None,
            )
        if name == "RestrictChatMember":
            user = t.User(id=method.user_id, is_bot=False, first_name="?")
            self.members[method.user_id] = restricted(
                user=user, until_date=method.until_date
            )
        if name in ("SendMessage", "EditMessageText"):
            return make_message(CHAT, text="x").as_(bot)
        if name == "GetChatMember":
            key = (method.chat_id, method.user_id)
            return self.members.get(key) or self.members.get(
                method.user_id, left(t.User(id=method.user_id, is_bot=False,
                                            first_name="?"))
            )
        return True

    @property
    def names(self):
        return [type(x).__name__ for x in self.calls]

    def last(self, name):
        return [x for x in self.calls if type(x).__name__ == name][-1]


def make_message(chat=CHAT, user=ADMIN, **kwargs):
    return t.Message(
        message_id=77,
        date=datetime.now(UTC),
        chat=chat,
        from_user=user,
        **kwargs,
    )


class FakeD1:
    """Answers like D1, but the data is in memory."""

    def __init__(self):
        self.connection = sqlite3.connect(":memory:", isolation_level=None)
        self.connection.row_factory = sqlite3.Row

    def prepare(self, sql):
        return FakeStatement(self.connection, sql)

    async def batch(self, statements):
        self.connection.execute("BEGIN")
        try:
            results = [await x.all() for x in statements]
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        self.connection.execute("COMMIT")
        return results


class FakeStatement:
    def __init__(self, connection, sql, values=()):
        self.connection, self.sql, self.values = connection, sql, values

    def bind(self, *values):
        return FakeStatement(self.connection, self.sql, values)

    async def all(self):
        rows = self.connection.execute(self.sql, self.values).fetchall()
        return {"results": [dict(x) for x in rows]}


class FakeStorage:
    """Answers like the storage of a Durable Object."""

    def __init__(self):
        self.sql = self
        self.d1 = FakeD1()
        self.alarm = None
        self.values = {}

    def exec(self, sql, *values):
        # The real one saves them as text too, and then "false" is true
        values = [str(x).lower() if isinstance(x, bool) else x for x in values]
        rows = self.d1.connection.execute(sql, values).fetchall()
        self.rows = [dict(x) for x in rows]
        return self

    def toArray(self):
        return self.rows

    async def getAlarm(self):
        return self.alarm and self.alarm * 1000

    async def setAlarm(self, at):
        self.alarm = at / 1000

    async def deleteAlarm(self):
        self.alarm = None

    async def get(self, name):
        return self.values.get(name)

    async def deleteAll(self):
        self.__init__()


class FakeClock:
    """
    The clock as other objects see it.

    Calls between objects have only simple values, so a wrong one fails here.
    """

    def __init__(self, house):
        self.jobs = []
        self.schedule = Schedule(FakeStorage(), house, self.ask_hand)

    async def ask_hand(self, names):
        self.jobs.append(names)
        return []

    async def ring(self):
        """The next minute has come."""
        self.schedule.turns.clear()
        await self.schedule.run()

    async def tell_additions(self):
        """The same, but nobody is removed and no job starts."""
        self.schedule.turns.clear()
        await self.schedule._tell_additions(time.time())

    def __getattr__(self, name):
        assert not name.startswith("_"), name
        method = getattr(self.schedule, name)

        async def call(*args):
            answer = await method(*json.loads(json.dumps(args)))
            return json.loads(json.dumps(answer))

        return call


class Listener(Addition):
    """Remembers what the base bot said."""

    def __init__(self):
        self.events = []

    async def on_event(self, door, event):
        self.events.append(event)

    @property
    def names(self):
        return [x.name for x in self.events]


class OwnSession(FakeTelegram):
    """Every bot has its own session, but Telegram is the same."""

    def __init__(self, telegram):
        super().__init__()
        self.make_request = lambda *args, **kwargs: telegram.make_request(
            *args, **kwargs
        )


class FakeHouse(House):
    """The house of Cloudflare with a fake Telegram."""

    def __init__(self, telegram, **kwargs):
        d1 = FakeD1()
        # Additions have their own folders, see public.jsonc
        folder = "**" if kwargs.get("web") else "."
        for file in sorted(MIGRATIONS.glob(f"{folder}/*.sql")):
            d1.connection.executescript(file.read_text())
        self.telegram = telegram
        super().__init__(
            Settings(), D1Database(d1), doorty.additions, **kwargs
        )

    def make_bot(self, token):
        return Bot(
            token,
            session=OwnSession(self.telegram),
            default=DefaultBotProperties(parse_mode="HTML"),
        )


class Env:
    """The bot with a fake Telegram and empty storages of one platform."""

    def __init__(self, telegram, door, listener):
        self.telegram = telegram
        self.door = door
        self.bot = door.bot
        self.groups = door.groups
        self.settings = door.settings
        self.events = listener
        self.me = t.User(id=self.bot.id, is_bot=True, first_name="Bot")
        self.update_id = 0
        # Only on Cloudflare
        self.clock = getattr(door.newcomers, "clock", None)
        # The list itself, updates can't do everything with it
        self.newcomers = (
            self.clock.schedule._get_people(self.bot.id)
            if self.clock
            else door.newcomers
        )

    async def feed(self, **kwargs):
        self.telegram.calls.clear()
        self.events.events.clear()
        self.update_id += 1
        await doorty.feed(
            self.door, t.Update(update_id=self.update_id, **kwargs)
        )
        if self.clock:
            await self.clock.tell_additions()

    async def change_member(
        self, old, new, by=USER, chat=CHAT, me=False, date=None
    ):
        event = t.ChatMemberUpdated(
            chat=chat,
            from_user=by,
            date=date or datetime.now(UTC),
            old_chat_member=old,
            new_chat_member=new,
        )
        await self.feed(**{"my_chat_member" if me else "chat_member": event})

    async def click(self, data, user=USER, chat=CHAT, button=None):
        """Click a button, "button" is what the message really has."""
        keyboard = [[
            t.InlineKeyboardButton(text="x", callback_data=button or data)
        ]]
        await self.feed(
            callback_query=t.CallbackQuery(
                id="1",
                from_user=user,
                chat_instance="x",
                data=data,
                message=make_message(
                    chat,
                    self.me,
                    text="x",
                    reply_markup=t.InlineKeyboardMarkup(
                        inline_keyboard=keyboard
                    ),
                ),
            )
        )

    async def write(self, text, user=ADMIN, chat=CHAT, **kwargs):
        length = len(text.split()[0])
        await self.feed(
            message=make_message(
                chat,
                user,
                text=text,
                entities=[
                    t.MessageEntity(
                        type="bot_command", offset=0, length=length
                    )
                ],
                **kwargs,
            )
        )

    async def waiting(self, chat=CHAT, user=USER):
        return await self.newcomers.get(chat.id, user.id)

    async def timeout(self, chat=CHAT, **changes):
        """The time of the person is over."""
        self.telegram.calls.clear()
        self.events.events.clear()
        newcomer = replace(await self.waiting(chat), **changes)
        if self.clock:
            await self.newcomers.save(newcomer, -1)
            await self.clock.ring()
        else:
            await self.newcomers.save(newcomer, 0)
            await self.remove(newcomer)

    async def remove(self, newcomer):
        """Only the rules of the removal, without the timer."""
        await remove_silent(
            replace(self.door, newcomers=self.newcomers), newcomer
        )


@pytest.fixture
def telegram():
    telegram = FakeTelegram()
    telegram.members[ADMIN.id] = admin()
    return telegram


@pytest.fixture
def listener():
    listener = Listener()
    doorty.use(listener)
    yield listener
    doorty.additions.clear()


@asynccontextmanager
async def open_server(folder, telegram):
    """The door of your own server."""
    settings = Settings()
    assert settings.telegram.webhook_base_url == "https://example.invalid"
    settings.groups.file_name = f"{folder}/db/g.db"
    settings.scheduler.jobstores.file_name = f"{folder}/db/s.db"
    server = Server(doorty, settings)
    door = await server.open()
    door.bot.session = telegram
    try:
        yield door
    finally:
        await server.close()


@asynccontextmanager
async def open_cloudflare(folder, telegram):
    """The door of Cloudflare, for the real one see test_whole_bot.py."""
    house = FakeHouse(telegram)
    newcomers = ClockNewcomers(FakeClock(house), house.main.bot.id)
    yield replace(house.main, newcomers=newcomers)


@pytest.fixture(params=[open_server, open_cloudflare])
async def env(request, tmp_path, monkeypatch, telegram, listener):
    monkeypatch.setattr(member_join, "SEND_RETRY_DELAY", 0)
    async with request.param(tmp_path, telegram) as door:
        yield Env(telegram, door, listener)


@pytest.fixture
async def world(monkeypatch):
    """The public bot, see public.py."""
    from doorty.additions.dashboard import Dashboard, stats
    from doorty.additions.multi_bots import MultiBots

    from .public import SETTINGS, World

    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(member_join, "SEND_RETRY_DELAY", 0)
    # Requests are counted only by chance
    monkeypatch.setattr(stats.random, "random", lambda: 1)
    stats.saved_at.clear()
    doorty.use(Dashboard(), MultiBots())
    try:
        yield await World().start()
    finally:
        doorty.additions.clear()
