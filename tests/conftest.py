import os

PREFIX = "doorty_"
for name in [x for x in os.environ if x.startswith((PREFIX, "sastb_"))]:
    del os.environ[name]
os.environ.update(
    {
        f"{PREFIX}telegram__token": "123456789:" + "A" * 35,
        f"{PREFIX}telegram__webhook_base_url": "https://example.invalid",
        f"{PREFIX}telegram__webhook_secret_token": "tests-only",
    }
)

from doorty.config import ApplicationSettings

# Tests must not see the real bot
ApplicationSettings.model_config["env_file"] = None

from datetime import UTC, datetime, timedelta

import pytest
from aiogram import types as t
from aiogram.client.session.base import BaseSession

from doorty.config.models.groups import GroupsConfig
from doorty.config.models.scheduler import (
    SchedulerConfig,
    SchedulerJobStores,
)
from doorty.modules.bot import BotApp, routes
from doorty.modules.bot.routes import member_join
from doorty.modules.groups import GroupsApp
from doorty.modules.scheduler import SchedulerApp
from doorty.modules.scheduler.routes import kick_user_job
from doorty.utils.singleton import Singleton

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
        if name == "GetChatAdministrators":
            return [admin()]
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


class Env:
    """The bot with a fake Telegram and empty storages."""

    def __init__(self, telegram, bot_app, scheduler, groups):
        self.telegram = telegram
        self.app = bot_app
        self.bot = bot_app.bot
        self.me = t.User(id=self.bot.id, is_bot=True, first_name="Bot")
        self.scheduler = scheduler
        self.groups = groups
        self.update_id = 0

    async def feed(self, **kwargs):
        self.telegram.calls.clear()
        self.update_id += 1
        await self.app.dispatcher.feed_update(
            self.bot, t.Update(update_id=self.update_id, **kwargs)
        )

    async def change_member(self, old, new, by=USER, chat=CHAT, me=False):
        event = t.ChatMemberUpdated(
            chat=chat,
            from_user=by,
            date=datetime.now(UTC),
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

    def job(self, chat=CHAT):
        return self.scheduler.get_job(f"kick_{chat.id}_{USER.id}")

    async def timeout(self, chat=CHAT, **kwargs):
        self.telegram.calls.clear()
        await kick_user_job(
            **{
                "chat_id": chat.id,
                "user_id": USER.id,
                "message_id": 77,
                **kwargs,
            }
        )


@pytest.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setattr(member_join, "SEND_RETRY_DELAY", 0)
    Singleton._instances.clear()
    settings = ApplicationSettings()
    assert settings.telegram.webhook_base_url == "https://example.invalid"
    groups = GroupsApp(config=GroupsConfig(file_name=f"{tmp_path}/g.db"))
    scheduler = SchedulerApp(
        config=SchedulerConfig(
            jobstores=SchedulerJobStores(file_name=f"{tmp_path}/s.db")
        )
    )
    app = BotApp(config=settings.telegram)
    telegram = FakeTelegram()
    app.bot.session = telegram
    routers = [getattr(routes, x) for x in routes.__all__]
    for router in routers:
        router._parent_router = None
    app.dispatcher.include_routers(*routers)
    scheduler.start()
    env = Env(telegram, app, scheduler, groups)
    telegram.members[ADMIN.id] = admin()
    yield env
    scheduler._SchedulerApp__scheduler.shutdown(wait=False)
    Singleton._instances.clear()
