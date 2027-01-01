"""What is different on your own server and on Cloudflare."""

import ast
import asyncio
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram import Bot
from aiogram import types as t
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramServerError,
)
from aiogram.methods import (
    AnswerCallbackQuery,
    BanChatMember,
    GetChatMember,
    LeaveChat,
    SendMessage,
    UnbanChatMember,
)
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger

from doorty.additions.dashboard import Dashboard
from doorty.additions.dashboard.settings import DashboardSettings
from doorty.additions.multi_bots.settings import MultiBotsSettings
from doorty.bot import doorty
from doorty.cloudflare import deploy as module
from doorty.cloudflare.newcomers import give_to_clock
from doorty.config import PREFIX, Settings
from doorty.config.models.telegram import TelegramConfig
from doorty.modules.bot.setup import set_up
from doorty.modules.groups import GroupSettingsUpdate
from doorty.modules.newcomers import Newcomer
from doorty.modules.scheduler import app as scheduler
from doorty.modules.scheduler.routes import kick_user_job
from doorty.server.app import ServerSession
from doorty.server.database import MIGRATIONS

from .conftest import (
    ADMIN,
    CHAT,
    USER,
    FakeClock,
    FakeHouse,
    FakeStorage,
    admin,
    left,
    member,
    open_server,
    restricted,
)
from .public import MAIN, SETTINGS

TOKEN = f"{MAIN}:" + "A" * 35
OWN = 555000
PROJECT = Path(__file__).parent.parent
FOLDER = PROJECT / "src/doorty"


def get_imports(*names):
    """Get names of modules that are imported in files and folders."""
    for name in names:
        path = FOLDER / name
        for file in [path] if path.is_file() else path.rglob("*.py"):
            if "cli" in file.parts:
                continue
            for node in ast.walk(ast.parse(file.read_text())):
                if isinstance(node, ast.ImportFrom) and not node.level:
                    yield file, node.module
                if isinstance(node, ast.Import):
                    yield from ((file, x.name) for x in node.names)


BASE_FILES = (
    "app.py", "bot.py", "database.py", "door.py", "house.py", "web.py",
    "config", "modules/bot", "modules/groups", "modules/newcomers.py",
)


def test_door_rules_do_not_know_the_platform():
    platforms = (
        "doorty.server", "doorty.cloudflare", "apscheduler", "aiohttp",
        "workers", "js", "pyodide",
    )
    for file, name in get_imports(*BASE_FILES, "utils", "additions"):
        assert not f"{name}.".startswith(
            tuple(f"{x}." for x in platforms)
        ), (file, name)


def test_timers_of_python_are_not_used_in_a_worker():
    """They can't be stopped there, see cloudflare/timeout.py."""
    words = (
        r"asyncio\.(timeout|timeout_at|wait_for|wait)\((?!None)"
        r"|from asyncio import"
    )
    folders = ("additions", "cloudflare", "config", "modules", "utils")
    files = [x for name in folders for x in (FOLDER / name).rglob("*.py")]
    assert FOLDER / "cloudflare/clock.py" in files
    for file in [*files, *FOLDER.glob("*.py")]:
        assert not re.search(words, file.read_text()), file


def test_the_base_does_not_know_additions():
    for file, name in get_imports(*BASE_FILES, "server", "cloudflare"):
        if name == "doorty.public":
            # The deploy checks settings of additions
            assert file.name == "deploy.py"
        assert not name.startswith("doorty.additions."), (file, name)
    # And the dashboard does not know who uses it
    for file, name in get_imports("additions/dashboard"):
        assert "multi_bots" not in name, file


def read_config(name):
    text = (PROJECT / name).read_text()
    return json.loads(
        "\n".join(x for x in text.split("\n") if not x.strip().startswith("//"))
    )


def test_configs_of_cloudflare():
    base, public = read_config("wrangler.jsonc"), read_config("public.jsonc")
    for name in (
        "compatibility_date", "compatibility_flags", "observability",
    ):
        assert base[name] == public[name], name
    for config in (base, public):
        assert config["durable_objects"]["bindings"] == [
            {"name": "GUARD", "class_name": "GroupGuard"},
            {"name": "CLOCK", "class_name": "Clock"},
        ]
        # An object with the old code does not understand the new ones
        assert config["durable_objects"]["code_update_strategy"] == {
            "mode": "immediate"
        }
        # Cloudflare remembers these, so an old one is never changed
        assert config["migrations"] == [
            {"tag": "v1", "new_sqlite_classes": ["GroupGuard"]},
            {"tag": "v2", "new_sqlite_classes": ["Clock"]},
        ]
        # An account on the free plan has only 5 of them
        assert not config.get("triggers", {}).get("crons")
    # Addresses of requests have tokens of bots
    assert base["observability"]["logs"]["invocation_logs"] is False
    assert base["observability"]["traces"]["enabled"] is False
    # They are two different programs in one account
    assert base["name"] != public["name"]
    names = [
        [x["namespace_id"] for x in config["ratelimits"]]
        for config in (base, public)
    ]
    assert not set(names[0]) & set(names[1])
    databases = [x["d1_databases"][0]["database_name"] for x in (base, public)]
    assert databases == [module.BASE.database, module.PUBLIC.database]
    assert databases[0] != databases[1]
    assert {x["name"] for x in public["ratelimits"]} == {
        "VISIT_LIMIT", "API_LIMIT", "FRESH_LIMIT",
    }
    assert (PROJECT / public["main"]).is_file()
    assert (PROJECT / public["assets"]["directory"] / "index.html").is_file()
    # Two files with one name would be one migration
    files = [
        x.relative_to(MIGRATIONS).as_posix() for x in MIGRATIONS.rglob("*.sql")
    ]
    assert len(files) == len(set(files))
    assert not {x.split("/")[0] for x in files if "/" in x} - {
        "dashboard", "multi_bots",
    }


@pytest.mark.parametrize(("by", "bot_id", "is_sent"), [
    (USER.id, MAIN, True),
    (MAIN, MAIN, False),
    # Another bot in the same group is like a person
    (MAIN, OWN, True),
    (OWN, OWN, False),
])
async def test_updates_about_what_the_bot_did(world, by, bot_id, is_sent):
    await world.connect()
    sent = []

    async def send_to_group(*args):
        sent.append(args)

    world.web.send_to_group = send_to_group
    by = t.User(id=by, is_bot=by != USER.id, first_name="?")
    await world.change(member(), restricted(), by, bot_id=bot_id)
    assert len(sent) == is_sent
    # The rights of the bot itself are always needed
    me = t.User(id=bot_id, is_bot=True, first_name="?")
    await world.change(left(me), admin(me), by, bot_id=bot_id, me=True)
    assert len(sent) == is_sent + 1


@pytest.mark.parametrize(("before", "after", "is_sent"), [
    (left(), member(), True),
    (t.ChatMemberBanned(user=USER, until_date=0), member(), True),
    (restricted(is_member=False), member(), True),
    (restricted(is_member=True), member(), False),
    (member(), member(), False),
    # The dashboard remembers who is an administrator
    (member(ADMIN), admin(), True),
    (admin(), member(ADMIN), True),
    (admin(), admin(can_ban=False), True),
])
async def test_people_whom_the_bot_lets_in_or_promotes(
    world, before, after, is_sent
):
    """Its owner can use the same bot in another program for that."""
    sent = []

    async def send_to_group(*args):
        sent.append(args)

    world.web.send_to_group = send_to_group
    by = t.User(id=MAIN, is_bot=True, first_name="?")
    await world.change(before, after, by)
    assert len(sent) == is_sent


@pytest.mark.parametrize(("method", "limits"), [
    (AnswerCallbackQuery(callback_query_id="1"), [8, 8]),
    (LeaveChat(chat_id=1), [8, 8]),
    (SendMessage(chat_id=1, text="x"), [25]),
    (BanChatMember(chat_id=1, user_id=1), [8]),
    (UnbanChatMember(chat_id=1, user_id=1), [8]),
])
async def test_calls_that_get_stuck(monkeypatch, method, limits):
    seen = []

    async def fetch(url, **options):
        raise OSError(url)

    def set_timeout(stop, milliseconds):
        seen.append(milliseconds / 1000)

    abort = SimpleNamespace(bind=lambda controller: None)
    controller = SimpleNamespace(abort=abort, signal=None)
    monkeypatch.setitem(sys.modules, "js", SimpleNamespace(
        AbortController=SimpleNamespace(new=lambda: controller),
        setTimeout=set_timeout,
        clearTimeout=lambda timer: None,
    ))
    monkeypatch.setitem(sys.modules, "workers", SimpleNamespace(fetch=fetch))
    monkeypatch.delitem(sys.modules, "doorty.cloudflare.session", False)
    session = import_module("doorty.cloudflare.session")
    monkeypatch.delitem(sys.modules, "doorty.cloudflare.session")
    bot = Bot(TOKEN, session=session.FetchSession())
    with pytest.raises(TelegramNetworkError) as e:
        await bot(method)
    assert seen == limits
    assert TOKEN not in str(e.value)


# What a person has in the address, what the page takes from it
# "inside" is how the app answers the page: "Telegram.WebView" in Android,
# "TelegramGameProxy" in others. The browser inside Telegram does not answer
@pytest.mark.parametrize(("address", "inside", "kept", "taken"), [
    ("#tgWebAppData=new", "Telegram.WebView", "", "new"),
    ("#tgWebAppData=evil", "nobody", "", None),
    ("#tgWebAppData=evil", "another event", "", None),
    ("", "nobody", "old", None),
    # Signed out here before, the web version loads the first address again
    ("", True, "signed out", ""),
    ("#tgWebAppData=old", True, "signed out", ""),
    ("#tgWebAppData=new", True, "signed out", "new"),
    # In a frame
    ("#tgWebAppData=new", "https://web.telegram.org", "", "new"),
    ("#tgWebAppData=evil", "https://evil.example", "", None),
    ("#tgWebAppData=evil", "another frame", "", None),
    ("#tgWebAppData=evil", "a game", "", None),
    ("#tgWebAppData=a%3D1%26b%3D2&tgWebAppVersion=9.1", True, "", "a=1&b=2"),
    ("#tgWebAppData=new", True, "old", "new"),
    ("", True, "old", "old"),
    ("", True, "", None),
    ("", False, "old", None),
    ("#/house", True, "", None),
    ("#tgWebAppData=a", False, "", None),
    ("#tgWebAppVersion=9.1", True, "old", None),
    ("#tgWebAppData=evil&tgWebAppData=real", True, "", None),
    ("#tgWebAppData=evil?tgWebAppData=real", True, "", None),
    ("#tgWebAppD%61ta=evil&tgWebAppData=real", True, "", None),
    ("#tgWebAppD%61ta=evil&x?tgWebAppData=real&y=1", True, "", None),
    ("#x&tgWebAppData=real", True, "", None),
    ("#%74gWebAppData=evil&tgWebAppVersion=9.1", True, "", None),
])
def test_data_in_the_address_of_the_page(address, inside, kept, taken):
    if not shutil.which("node"):
        pytest.skip("Node.js is not installed")
    file = PROJECT / "src/doorty/additions/dashboard/pages/parts/telegram.js"
    values = {"address": address, "inside": inside, "kept": kept}
    code = f"""
        const {{ address, inside, kept }} = {json.dumps(values)};
        let listen;
        const isFrame = /^(https|another frame|a game)/.test(inside);
        const frame = {{ postMessage(text, target) {{
          if (target !== 'https://web.telegram.org') throw Error(target);
          if (JSON.parse(text).eventType !== 'web_app_request_theme') return;
          if (inside === 'a game') return;
          const other = inside === 'another frame';
          listen({{
            source: other ? {{}} : frame,
            origin: other ? 'https://web.telegram.org' : inside,
            data: JSON.stringify({{ eventType: 'theme_changed' }}),
          }});
        }} }};
        const store = new Map(kept ? [['tgWebAppData', kept]] : []);
        const answer = (name) => {{
          if (name !== 'web_app_request_theme' || inside === 'nobody') return;
          const event = inside === 'another event' ? 'x' : 'theme_changed';
          if (inside === 'Telegram.WebView') Telegram.WebView.receiveEvent(event);
          else TelegramGameProxy.receiveEvent(event);
        }};
        Object.assign(globalThis, {{
          window: globalThis, parent: isFrame ? frame : globalThis,
          addEventListener: (name, work) => {{ listen = work; }},
          location: {{ hash: address, origin: 'https://a.example' }},
          history: {{ replaceState() {{ location.hash = ''; }} }},
          document: {{ addEventListener() {{}} }},
          TelegramWebviewProxy: inside && !isFrame && {{ postEvent: answer }},
          setTimeout: queueMicrotask,
        }});
        Object.defineProperty(globalThis, 'sessionStorage', {{ value: {{
          getItem: (x) => store.get(x) ?? null,
          setItem: (x, y) => store.set(x, y),
          removeItem: (x) => store.delete(x),
        }} }});
        const {{ forgetLaunch, takeLaunch }} = await import(
          {json.dumps(file.as_uri())});
        if (kept === 'signed out') forgetLaunch('old');
        const taken = await takeLaunch();
        const left = store.get('tgWebAppData') ?? null;
        console.log(JSON.stringify([taken, location.hash, left]));
    """
    result = subprocess.run(
        ["node", "--input-type=module", "-e", code],
        capture_output=True, text=True, check=True,
    )
    rest = "" if "tgWebApp" in address else address
    left = taken if "tgWebApp" in address or taken is not None else kept or None
    assert json.loads(result.stdout) == [taken, rest, left]


def test_page_knows_the_plan_of_cloudflare():
    """Bots stop for the rest of the day only on the free plan."""
    if not shutil.which("node"):
        pytest.skip("Node.js is not installed")
    file = PROJECT / "src/doorty/additions/dashboard/pages/parts/house.js"
    free = [
        {"today": x, "month": 3_000_000, "limit": 100_000}
        for x in (0, 57_000, 79_999, 80_000)
    ]
    paid = [
        {"today": 400_000, "month": x, "limit": None}
        for x in (0, 9_999_999, 10_000_000)
    ]
    code = f"""
        const element = () => (
          {{ append() {{}}, setAttribute() {{}}, addEventListener() {{}} }});
        globalThis.document = {{ createElement: element }};
        const {{ readState }} = await import({json.dumps(file.as_uri())});
        const lines = {json.dumps(free + paid)}.map((requests) => readState(
          null, {{ requests, main_bot: {{}}, unguarded: {{}}, can_write: true }},
        )[1]);
        console.log(JSON.stringify(lines));
    """
    result = subprocess.run(
        ["node", "--input-type=module", "-e", code],
        capture_output=True, text=True, check=True,
    )
    lines = json.loads(result.stdout)
    assert [(state, title.split()[0]) for state, title, _ in lines] == [
        ("ok", "0%"), ("ok", "57%"), ("ok", "79%"), ("bad", "80%"),
        ("ok", "0%"), ("ok", "99%"), ("wait", "100%"),
    ]
    for number, (_, title, text) in enumerate(lines):
        is_free = number < len(free)
        assert ("daily requests" in title) == is_free
        assert ("stop until midnight" in text) == is_free
        assert ("10 million in 30 days" in text) != is_free


def test_secrets_are_not_in_git():
    lines = (PROJECT / ".gitignore").read_text().split("\n")
    assert {".env", ".env.public"} <= {*lines}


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


@pytest.mark.parametrize("saved_bot", [None, MAIN, OWN])
async def test_group_with_its_own_list(telegram, saved_bot):
    """Before 2027 every group on Cloudflare had its own list and alarm."""
    old, clock = FakeStorage(), FakeClock(FakeHouse(telegram))
    old.exec(
        "CREATE TABLE newcomers ("
        "chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
        "message_id INTEGER, mute_end INTEGER, is_added INTEGER NOT NULL, "
        "joined_at INTEGER, due_at INTEGER NOT NULL, "
        "PRIMARY KEY (chat_id, user_id))"
    )
    now = int(time.time())
    for user_id, button in ((5, 77), (6, None)):
        old.exec(
            "INSERT INTO newcomers VALUES (?, ?, ?, ?, 1, ?, ?)",
            CHAT.id, user_id, button, now + 420, now, now + 300,
        )
    # The first versions did not save the bot, because there was only one
    old.values = {"bot_id": saved_bot} if saved_bot else {}
    await old.setAlarm((now + 300) * 1000)

    async def fail(*args):
        raise OSError

    for _ in range(8):
        # The alarm that rings now is not there any more. Cloudflare repeats it
        # after an error, but only 6 times
        old.alarm = None
        with pytest.raises(OSError):
            await give_to_clock(old, SimpleNamespace(adopt=fail), MAIN)
        assert 55 < old.alarm - now < 65
    assert len(old.exec("SELECT * FROM newcomers").toArray()) == 2

    # The clock knows the second one already, with a new time
    people = clock.schedule._get_people(saved_bot or MAIN)
    known = Newcomer(CHAT.id, 6, joined_at=now + 1)
    await people.save(known, 9)
    for _ in range(2):
        await give_to_clock(old, clock, MAIN)
        assert await people.get(CHAT.id, 5) == Newcomer(
            CHAT.id, 5, 77, now + 420, True, now
        )
        assert await people.get(CHAT.id, 6) == known
        assert (old.alarm, old.values) == (None, {})
        assert not old.exec("SELECT name FROM sqlite_master").toArray()
    [first, _] = clock.schedule.sql.exec(
        "SELECT due_at FROM newcomers ORDER BY due_at"
    ).toArray()
    assert first == {"due_at": now + 300}


async def test_groups_of_two_bots_are_separate(tmp_path, telegram, listener):
    async with open_server(tmp_path, telegram) as door:
        other = type(door.groups)(door.groups.database, 5, door.settings)
        await door.groups.change(
            CHAT.id, GroupSettingsUpdate(remove_user_after=9)
        )
        await other.save(CHAT.id, "Other")
        await other.delete(CHAT.id)
        assert (await door.groups.get(CHAT.id)).remove_user_after == 9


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
    for name in ("SetMyDescription", "SetMyCommands"):
        env.telegram.errors[name] = TelegramBadRequest
    await set_up(env.door, "https://a.example/")
    assert env.telegram.names.count("SetMyCommands") == 2
    env.telegram.errors["SetWebhook"] = TelegramBadRequest
    with pytest.raises(TelegramBadRequest):
        await set_up(env.door, "https://a.example/")


@pytest.fixture
def log():
    lines = []
    sink = logger.add(lines.append, format="{level} {message}")
    yield lines
    logger.remove(sink)


@pytest.mark.parametrize(("value", "is_told"), [([], True), ("*", False)])
async def test_log_says_that_nobody_can_add_the_bot(env, log, value, is_told):
    env.settings.administrators = value
    await set_up(env.door, "https://a.example")
    assert any("Nobody can add" in x for x in log) is is_told


@pytest.fixture
def deploy(tmp_path, monkeypatch):
    """Run the deploy with a fake Wrangler, returns its commands."""
    commands, secrets = [], {}

    def run(command, check):
        assert command[1:5] == ["run", "--group", "cloudflare", "pywrangler"]
        commands.append(" ".join(command[5:8]))
        if command[5] == "deploy":
            file = command[command.index("--secrets-file") + 1]
            secrets.update(json.loads(Path(file).read_text()))
            secrets["file"] = file
        secrets["options"] = command[8:]
        # The database does not exist yet
        return subprocess.CompletedProcess(command, command[6] == "info")

    for name in [x for x in os.environ if x.startswith(PREFIX)]:
        monkeypatch.delenv(name)
    monkeypatch.setitem(Settings.model_config, "env_file", ".env")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module.subprocess, "run", run)

    def start(text, target=module.BASE):
        Path(target.env_file).write_text(text)
        secrets["address"] = module.deploy(target)
        return commands, secrets

    yield start
    doorty.additions.clear()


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
    assert secrets.pop("address") is None
    assert "--config" not in secrets.pop("options")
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


PUBLIC = {
    "doorty_telegram__token": TOKEN,
    **SETTINGS,
}


def write(values):
    return "".join(f"{k}='{v}'\n" for k, v in values.items())


@pytest.fixture
def public_deploy(deploy, monkeypatch):
    # The module applies additions only once
    monkeypatch.delitem(sys.modules, "doorty.public", raising=False)
    return lambda values: deploy(write(values), module.PUBLIC)


def test_public_deploy(public_deploy):
    Path(".env").write_text(f"doorty_telegram__token={TOKEN}1\n")
    commands, secrets = public_deploy(PUBLIC)
    assert commands == [
        "d1 info doorty-public",
        "d1 create doorty-public",
        "d1 migrations apply",
        "deploy --domain bot.example.com",
    ]
    assert secrets["options"][-2:] == ["--config", "public.jsonc"]
    assert secrets["address"] == "https://bot.example.com"
    # Not from .env
    assert secrets["doorty_telegram__token"] == TOKEN
    assert secrets["doorty_owners"] == "1"


def test_public_deploy_to_the_free_address(public_deploy):
    address = "https://doorty-public.name.workers.dev"
    commands, secrets = public_deploy(
        {**PUBLIC, "doorty_dashboard__address": address}
    )
    assert commands[-1].startswith("deploy --secrets-file")
    assert secrets["address"] == address


@pytest.mark.parametrize("name", module.PUBLIC.required)
def test_public_deploy_needs_all_settings(public_deploy, name):
    values = {**PUBLIC}
    del values[f"doorty_{name}"]
    with pytest.raises(module.DeployError, match=name):
        public_deploy(values)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("dashboard__address", "bot.example.com"),
        ("dashboard__client_secret", ""),
        ("multi_bots__token_key", "short"),
        ("multi_bots__webhook_key", "short"),
        ("owners", "@me"),
    ],
)
def test_public_deploy_checks_settings(public_deploy, name, value):
    with pytest.raises(module.DeployError, match=name.split("__")[-1]):
        public_deploy({**PUBLIC, f"doorty_{name}": value})


@pytest.mark.parametrize("name", [".env.template", ".env.public.template"])
def test_templates_of_settings(name):
    """Names in templates are the real ones."""
    names = {
        x.lstrip("# ").split("=")[0]
        for x in (PROJECT / name).read_text().split("\n")
        if "doorty_" in x and "=" in x
    }
    if name == ".env.public.template":
        assert {f"doorty_{x}" for x in module.PUBLIC.required} <= names
    known = {f"doorty_{x}" for x in Settings.model_fields} | {
        f"doorty_telegram__{x}" for x in TelegramConfig.model_fields
    } | {
        f"doorty_dashboard__{x}" for x in DashboardSettings.model_fields
    } | {
        f"doorty_multi_bots__{x}" for x in MultiBotsSettings.model_fields
    } | {"doorty_owners"}
    assert names <= known, names - known


async def test_server_refuses_additions_with_pages(tmp_path, telegram):
    doorty.use(Dashboard())
    try:
        with pytest.raises(ValueError, match="only on Cloudflare"):
            async with open_server(tmp_path, telegram):
                pass
    finally:
        doorty.additions.clear()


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


async def test_names_of_people_are_not_in_errors(env):
    """Telegram can have a new kind of answer, and errors go to the log."""
    text = json.dumps({"ok": True, "result": {
        "status": "new", "user": {"id": 555000111, "first_name": "Olena"},
    }})
    with pytest.raises(ClientDecodeError) as error:
        ServerSession().check_response(
            env.bot, GetChatMember(chat_id=1, user_id=2), 200, text
        )
    assert "ValidationError" in str(error.value)
    assert "Olena" not in str(error.value)
    assert "555000111" not in str(error.value)
