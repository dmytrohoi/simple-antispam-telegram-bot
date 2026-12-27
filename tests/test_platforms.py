"""What is different on your own server and on Cloudflare."""

import ast
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramBadRequest,
    TelegramServerError,
)
from aiogram.methods import LeaveChat
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger

from doorty.cloudflare import deploy as module
from doorty.cloudflare import newcomers as cloudflare
from doorty.config import PREFIX, Settings
from doorty.modules.bot.remove_silent import remove_silent
from doorty.modules.bot.setup import set_up
from doorty.modules.groups import GroupSettingsUpdate
from doorty.modules.newcomers import Newcomer
from doorty.modules.scheduler import app as scheduler
from doorty.modules.scheduler.routes import kick_user_job
from doorty.server.app import ServerSession

from .conftest import (
    CHAT,
    USER,
    open_cloudflare,
    open_server,
    restricted,
)

TOKEN = "123456789:" + "A" * 35
FOLDER = Path(__file__).parent.parent / "src/doorty"


@pytest.mark.parametrize(
    "folder", ["modules/bot", "modules/groups", "config", "utils"]
)
def test_door_rules_do_not_know_the_platform(folder):
    for file in (FOLDER / folder).rglob("*.py"):
        if "cli" in file.parts:
            continue
        for node in ast.walk(ast.parse(file.read_text())):
            name = getattr(node, "module", None) or ""
            assert not name.startswith(
                ("doorty.server", "doorty.cloudflare", "apscheduler", "aiohttp")
            ), file


async def test_server_starts_the_time_of_the_group(
    tmp_path, telegram, listener
):
    async with open_server(tmp_path, telegram) as door:
        scheduler = door.newcomers.scheduler
        await door.newcomers.save(Newcomer(CHAT.id, USER.id), 10)
        job = scheduler.get_job(f"kick_{CHAT.id}_{USER.id}")
        assert job.trigger.interval == timedelta(minutes=10)


async def test_server_continues_after_a_restart(tmp_path, telegram, listener):
    telegram.members[USER.id] = restricted()
    async with open_server(tmp_path, telegram) as door:
        await door.groups.save(CHAT.id, "Group")
        await door.newcomers.save(Newcomer(CHAT.id, USER.id, 77), 5)
    async with open_server(tmp_path, telegram) as door:
        assert (await door.groups.get(CHAT.id)).title == "Group"
        waiting = await door.newcomers.get(CHAT.id, USER.id)
        assert waiting == Newcomer(CHAT.id, USER.id, 77)
        job = door.newcomers.scheduler.get_job(f"kick_{CHAT.id}_{USER.id}")
        await job.func(**job.kwargs)
        assert "UnbanChatMember" in telegram.names
        assert not await door.newcomers.get(CHAT.id, USER.id)


async def test_job_that_was_saved_by_the_old_version(
    tmp_path, telegram, listener
):
    telegram.members[USER.id] = restricted()
    async with open_server(tmp_path, telegram) as door:
        job_id = f"kick_{CHAT.id}_{USER.id}"
        door.newcomers.scheduler.schedule_job(
            func=kick_user_job,
            trigger=IntervalTrigger(minutes=5),
            job_id=job_id,
            # It did not know when the person joined
            kwargs={"chat_id": CHAT.id, "user_id": USER.id, "message_id": 77},
        )
        job = door.newcomers.scheduler.get_job(job_id)
        await job.func(**job.kwargs)
        assert "UnbanChatMember" in telegram.names
        assert not door.newcomers.scheduler.get_job(job_id)


async def test_server_updates_the_old_database(tmp_path, telegram, listener):
    (tmp_path / "db").mkdir()
    file = tmp_path / "db/g.db"
    with sqlite3.connect(file) as connection:
        connection.executescript(
            """
            CREATE TABLE groups (
                chat_id BIGINT NOT NULL, title VARCHAR NOT NULL,
                remove_user_after INTEGER, timeout_action VARCHAR,
                language VARCHAR, PRIMARY KEY (chat_id)
            );
            CREATE TABLE group_admins (
                chat_id BIGINT NOT NULL, user_id BIGINT NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            );
            INSERT INTO groups VALUES (-1001234567890, 'Old', 9, 'ban', 'uk');
            INSERT INTO group_admins VALUES (-1001234567890, 1);
            """
        )
    # The second start must not change anything
    for title in ("Old", "New"):
        async with open_server(tmp_path, telegram) as door:
            group = await door.groups.get(CHAT.id)
            assert (group.title, group.remove_user_after) == (title, 9)
            assert (group.timeout_action, group.language) == ("ban", "uk")
            await door.groups.save(CHAT.id, "New")
    with sqlite3.connect(file) as connection:
        for table in ("groups_of_one_bot", "group_admins"):
            [[count]] = connection.execute(f"SELECT COUNT(*) FROM {table}")
            assert count == 1


async def test_groups_of_two_bots_are_separate(tmp_path, telegram, listener):
    async with open_server(tmp_path, telegram) as door:
        other = type(door.groups)(door.groups.database, 5, door.settings)
        await door.groups.change(
            CHAT.id, GroupSettingsUpdate(remove_user_after=9)
        )
        await other.save(CHAT.id, "Other")
        await other.delete(CHAT.id)
        assert (await door.groups.get(CHAT.id)).remove_user_after == 9


async def test_alarm_is_set_for_the_first_person(
    tmp_path, telegram, listener, monkeypatch
):
    async with open_cloudflare(tmp_path, telegram) as door:
        newcomers, storage = door.newcomers, door.newcomers.storage
        now = time.time()

        def minutes():
            return round((storage.alarm - now) / 60)

        first, second = Newcomer(CHAT.id, 1), Newcomer(CHAT.id, 2)
        await newcomers.save(first, 5)
        await newcomers.save(second, 10)
        assert minutes() == 5
        assert await newcomers.get_due() == []
        await newcomers.forget(CHAT.id, 1)
        assert minutes() == 10
        # The time has started again meanwhile
        await newcomers.retry(second)
        assert minutes() == 10

        monkeypatch.setattr(cloudflare.time, "time", lambda: now + 600)
        assert await newcomers.get_due() == [second]
        await newcomers.retry(second)
        assert minutes() == 11
        assert await newcomers.get_due() == []
        await newcomers.forget_group(CHAT.id)
        assert storage.alarm is None


async def test_temporary_error_starts_the_alarm_again(
    tmp_path, telegram, listener
):
    async with open_cloudflare(tmp_path, telegram) as door:
        newcomer = Newcomer(CHAT.id, USER.id, 77)
        await door.newcomers.save(newcomer, 0)
        telegram.errors["GetChatMember"] = TelegramServerError
        await remove_silent(door, newcomer)
        assert 50 < door.newcomers.storage.alarm - time.time() < 90


@pytest.mark.parametrize("name", ["g.db", "s.db"])
async def test_server_ends_if_a_file_is_damaged(tmp_path, telegram, name):
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / name).write_text("This is not a database. " * 99)
    before = threading.active_count()
    with pytest.raises(Exception, match="not a database"):
        async with open_server(tmp_path, telegram):
            pass
    # A thread of an open database would keep the program alive
    assert threading.active_count() == before


async def test_only_the_address_is_needed_to_start(env):
    settings, bot = env.settings, env.bot
    for name in ("SetMyDescription", "SetMyCommands"):
        env.telegram.errors[name] = TelegramBadRequest
    await set_up(bot, settings, "https://a.example/doorty/webhook")
    assert env.telegram.names.count("SetMyCommands") == 2
    env.telegram.errors["SetWebhook"] = TelegramBadRequest
    with pytest.raises(TelegramBadRequest):
        await set_up(bot, settings, "https://a.example/doorty/webhook")


@pytest.fixture
def log():
    lines = []
    sink = logger.add(lines.append, format="{level} {message}")
    yield lines
    logger.remove(sink)


@pytest.mark.parametrize(("value", "is_told"), [([], True), ("*", False)])
async def test_log_says_that_nobody_can_add_the_bot(env, log, value, is_told):
    env.settings.administrators = value
    await set_up(env.bot, env.settings, "https://a.example/doorty/webhook")
    assert any("Nobody can add" in x for x in log) is is_told


@pytest.fixture
def deploy(tmp_path, monkeypatch):
    """Run the deploy with a fake Wrangler, returns its commands."""
    commands, secrets = [], {}

    def run(command, check):
        assert command[1:5] == ["run", "--group", "cloudflare", "pywrangler"]
        commands.append(" ".join(command[5:8]))
        if command[5] == "deploy":
            secrets.update(json.loads(Path(command[-1]).read_text()))
            secrets["file"] = command[-1]
        # The database does not exist yet
        return subprocess.CompletedProcess(command, command[6] == "info")

    for name in [x for x in os.environ if x.startswith(PREFIX)]:
        monkeypatch.delenv(name)
    monkeypatch.setitem(Settings.model_config, "env_file", ".env")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module.subprocess, "run", run)

    def start(text):
        Path(".env").write_text(text)
        module.deploy()
        return commands, secrets

    return start


def test_deploy(deploy, log):
    commands, secrets = deploy(
        f"doorty_telegram__token={TOKEN}\n"
        "doorty_administrators=\n"
        "doorty_text_templates__confirm_button_text='Pay $HOME'\n"
        "CLOUDFLARE_API_TOKEN=private\n"
    )
    assert commands[:3] == [
        "d1 info doorty",
        "d1 create doorty",
        "d1 migrations apply",
    ]
    assert commands[3].startswith("deploy --secrets-file")
    assert any("Nobody can add" in x for x in log)
    # The file with the token is deleted, other secrets were never there
    assert not Path(secrets.pop("file")).exists()
    assert secrets == {
        "doorty_telegram__token": TOKEN,
        "doorty_administrators": "",
        "doorty_text_templates__confirm_button_text": "Pay $HOME",
        "DOORTY_NAMES": (
            "doorty_telegram__token,doorty_administrators,"
            "doorty_text_templates__confirm_button_text"
        ),
    }


def test_deploy_for_everyone(deploy, log):
    _, secrets = deploy(
        f"doorty_telegram__token={TOKEN}\ndoorty_administrators=*\n"
    )
    assert secrets["doorty_administrators"] == "*"
    assert not any("Nobody can add" in x for x in log)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "CLOUDFLARE_API_TOKEN=private\n",
        "doorty_telegram__token=x\n",
        "doorty_administrators=1\n",
        f"doorty_telegram__token={TOKEN}\ndoorty_administrators=@owner\n",
        "doorty_telegram__token=\ndoorty_administrators=1\n",
        "doorty_telegram__token=x\ndoorty_administrators=1\n",
    ],
)
def test_nothing_is_sent_with_wrong_settings(deploy, text):
    with pytest.raises(module.DeployError):
        deploy(text)


def test_light_aiogram_can_prepare_every_type():
    code = """
import doorty.cloudflare.light_aiogram
from aiogram import methods, types
from aiogram.methods.base import Response
from pydantic import BaseModel

models = [
    getattr(module, name)
    for module in (types, methods)
    for name in module.__all__
]
models = [x for x in models if isinstance(x, type) and issubclass(x, BaseModel)]
waiting = [x for x in models if not x.__pydantic_complete__]
assert len(waiting) > 200, "aiogram prepares them again, the module is useless"
types.Update.model_validate({"update_id": 1})
for model in models:
    model.model_rebuild()
    assert model.__pydantic_complete__, model
for method in methods.__all__:
    if method not in ("TelegramMethod", "Response", "Request"):
        Response[getattr(methods, method).__returning__](ok=True)
"""
    # In another program, because aiogram is already imported here
    subprocess.run([sys.executable, "-c", code], check=True)


@pytest.mark.parametrize("is_pressed", [True, False])
async def test_time_that_ended_while_the_server_was_off(
    tmp_path, telegram, listener, monkeypatch, is_pressed
):
    monkeypatch.setattr(scheduler, "OVERDUE_DELAY", timedelta(seconds=0.3))
    telegram.members[USER.id] = restricted()
    async with open_server(tmp_path, telegram) as door:
        await door.newcomers.save(Newcomer(CHAT.id, USER.id, 77), 0.2 / 60)
    await asyncio.sleep(0.3)
    async with open_server(tmp_path, telegram) as door:
        await asyncio.sleep(0.1)
        assert telegram.names == []
        if is_pressed:
            await door.newcomers.forget(CHAT.id, USER.id)
        await asyncio.sleep(0.5)
        assert ("UnbanChatMember" in telegram.names) is not is_pressed


@pytest.mark.parametrize(
    ("status", "text", "error"),
    [
        (502, "<html>Bad Gateway</html>", TelegramServerError),
        (200, "<html>Hello</html>", ClientDecodeError),
        (400, '{"ok": false, "error_code": 400}', TelegramBadRequest),
    ],
)
async def test_pages_with_errors(env, status, text, error):
    session = ServerSession()
    with pytest.raises(error):
        session.check_response(
            env.bot, LeaveChat(chat_id=1), status, text
        )
