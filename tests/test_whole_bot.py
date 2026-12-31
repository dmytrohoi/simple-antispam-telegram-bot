"""
The same story with the whole program on both platforms.

Telegram is fake, the rest is real: SQLite and APScheduler on your own server,
the Workers runtime with D1 and alarms for Cloudflare. It waits for the timer,
so it takes more than a minute. Run it with:

    uv run --group cloudflare pytest -m slow

"""

import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

pytestmark = pytest.mark.slow

PROJECT = Path(__file__).parent.parent
TOKEN = "123456789:" + "A" * 35
GROUP = {"id": -1001234567890, "type": "supergroup", "title": "Neighbours"}
ME = {"id": 123456789, "is_bot": True, "first_name": "Doorty"}
OWNER = {"id": 1, "is_bot": False, "first_name": "Owner"}


def flags(names, on=None):
    """Telegram always sends all of them, aiogram needs it."""
    return {name: name == on for name in names.split()}


RIGHTS = flags(
    "can_be_edited is_anonymous can_manage_chat can_delete_messages "
    "can_manage_video_chats can_restrict_members can_promote_members "
    "can_change_info can_invite_users can_post_stories can_edit_stories "
    "can_delete_stories can_send_welcome_messages",
    on="can_restrict_members",
)
ABILITIES = flags(
    "can_join_groups can_read_all_group_messages supports_guest_queries "
    "supports_inline_queries needs_inline_query_location "
    "can_connect_to_business has_main_web_app has_topics_enabled "
    "allows_users_to_create_topics has_topic_sidebar can_manage_bots "
    "supports_join_request_queries",
    on="can_join_groups",
)
MUTED = flags(
    "can_send_messages can_send_audios can_send_documents can_send_photos "
    "can_send_videos can_send_video_notes can_send_voice_notes "
    "can_send_polls can_send_other_messages can_add_web_page_previews "
    "can_react_to_messages can_edit_tag can_change_info can_invite_users "
    "can_pin_messages can_manage_topics"
)


def get_port():
    with socket.socket() as x:
        x.bind(("127.0.0.1", 0))
        return x.getsockname()[1]


def person(user_id, **kwargs):
    return {"id": user_id, "is_bot": False, "first_name": "<New>", **kwargs}


def wait_for(check, seconds, step=0.2):
    end = time.time() + seconds
    while time.time() < end:
        if result := check():
            return result
        time.sleep(step)
    raise AssertionError(f"It did not happen in {seconds} seconds")


class FakeTelegram(ThreadingHTTPServer):
    """Telegram Bot API that remembers requests and members of the group."""

    handler: type

    def __init__(self):
        self.calls = []
        # Method: the code of the error
        self.errors = {}
        self.delays = {}
        # The next call of these methods gets no answer in time
        self.stuck = set()
        self.members = {OWNER["id"]: {"status": "administrator", **RIGHTS}}
        super().__init__(("127.0.0.1", 0), self.handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}"

    def answer(self, method, data):
        self.calls.append((method, data))
        if method == "getMe":
            return {**ME, "username": "doorty_bot", **ABILITIES}
        if method == "getChatMember":
            user_id = int(data["user_id"])
            return {
                "status": "member",
                **self.members.get(user_id, {}),
                "user": person(user_id),
            }
        if method == "restrictChatMember":
            self.members[int(data["user_id"])] = {
                "status": "restricted",
                "is_member": True,
                "until_date": get_time(data["until_date"]),
                **MUTED,
            }
        if method in ("sendMessage", "editMessageText"):
            message_id = int(data.get("message_id") or len(self.calls))
            return {"message_id": message_id, "date": 1, "chat": GROUP}
        return True

    def of(self, method):
        return [data for name, data in self.calls if name == method]


def get_time(text):
    return int(float(text)) if text.replace(".", "").isdigit() else 0


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"] or 0))
        kind = self.headers["Content-Type"] or ""
        if kind.startswith("multipart/form-data"):
            data = parse_form(body, kind.split("boundary=")[1])
        else:
            data = dict(parse_qsl(body.decode()))
        method = self.path.split("/")[-1]
        time.sleep(self.server.delays.get(method, 0))
        if method in self.server.stuck:
            self.server.stuck.discard(method)
            time.sleep(12)
        result = self.server.answer(method, data)
        answer = {"ok": True, "result": result}
        if status := self.server.errors.get(method, 0):
            answer = {"ok": False, "error_code": status, "description": "No"}
        answer = json.dumps(answer).encode()
        self.send_response(status or 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args):
        pass


FakeTelegram.handler = Handler


def parse_form(body, boundary):
    result = {}
    for part in body.split(b"--" + boundary.strip('"').encode())[1:-1]:
        head, value = part.strip(b"\r\n").split(b"\r\n\r\n", 1)
        name = head.split(b'name="')[1].split(b'"')[0].decode()
        result[name] = value.decode()
    return result


class Program:
    """The started bot."""

    def __init__(self, folder, command, telegram, port, secret):
        self.telegram, self.port, self.secret = telegram, port, secret
        self.webhook = "/doorty/webhook"
        self.update_id = 0
        self.log = folder / "output.log"
        self.process = subprocess.Popen(
            command,
            cwd=folder,
            stdout=self.log.open("w"),
            stderr=subprocess.STDOUT,
            env=get_environment(),
            start_new_session=True,
        )

    def stop(self):
        if self.process.poll() is not None:
            return
        os.killpg(self.process.pid, signal.SIGTERM)
        self.process.wait(20)
        # Programs that it has started close the database a moment later
        wait_for(self.is_gone, 20)

    def find_ports(self):
        """Get ports of all programs that belong to it."""
        output = subprocess.run(
            ["lsof", "-nP", "-a", "-g", str(self.process.pid), "-iTCP",
             "-sTCP:LISTEN"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        return {int(x) for x in re.findall(r":(\d+) \(LISTEN\)", output)}

    def open_and_leave(self, port, path, is_enough):
        """Open a page and cut the connection before the answer comes."""
        with socket.create_connection(("127.0.0.1", port)) as connection:
            connection.sendall(
                f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode()
            )
            wait_for(is_enough, 20, 0.01)
            # Without it the other side sees only that nothing more is sent
            connection.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )

    def is_gone(self):
        try:
            os.killpg(self.process.pid, 0)
        except (ProcessLookupError, PermissionError):
            # The second one on macOS, if only ended programs are left
            return True
        return False

    def request(self, path, data=None, secret=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(data).encode() if data else None,
            headers={
                "Content-Type": "application/json",
                "X-Telegram-Bot-Api-Secret-Token": secret or self.secret(),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
        except OSError:
            return 0, ""

    def visit(self):
        """Open the page of the bot, None if the bot has not started yet."""
        status, text = self.request("/", secret="x")
        return (status, text) if status not in (0, 429) else None

    def send(self, status=200, is_last=False, **update):
        """Send an update and wait until the bot has finished with it."""
        self.update_id += 1
        update = {"update_id": self.update_id, **update}
        assert self.request(self.webhook, update)[0] == status
        count = len(self.telegram.calls) if is_last else -1
        while count != len(self.telegram.calls):
            count = len(self.telegram.calls)
            time.sleep(0.4)

    def change_member(
        self, user, old, new, by=None, kind="chat_member", is_last=False
    ):
        self.send(is_last=is_last, **{kind: {
            "chat": GROUP,
            "from": by or user,
            "date": int(time.time()),
            "old_chat_member": {**old, "user": user},
            "new_chat_member": {**new, "user": user},
        }})

    def join(self, user_id, by=None, **kwargs):
        self.change_member(
            person(user_id),
            {"status": "left"},
            {"status": "member"},
            by,
            **kwargs,
        )

    def write(self, text, chat=GROUP, user=OWNER, status=200):
        command = text.split()[0]
        self.send(status, message={
            "message_id": 5,
            "date": int(time.time()),
            "chat": chat,
            "from": user,
            "text": text,
            "entities": [
                {"type": "bot_command", "offset": 0, "length": len(command)}
            ] if text.startswith("/") else [],
        })

    def press(self, user, data, message_id=5, chat=GROUP):
        self.send(callback_query={
            "id": "1",
            "from": user,
            "chat_instance": "1",
            "data": data,
            "message": {
                "message_id": message_id,
                "date": 1,
                "chat": chat,
                "from": ME,
                "text": "x",
                "reply_markup": {
                    "inline_keyboard": [[{"text": "x", "callback_data": data}]]
                },
            },
        })


def get_environment():
    """Nothing about the real bot can get into the tests."""
    return {
        **{
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("doorty_", "sastb_", "VIRTUAL_ENV"))
        },
        "WRANGLER_SEND_METRICS": "false",
        "CI": "1",
    }


def write_settings(folder, telegram, **kwargs):
    values = {
        "doorty_telegram__token": TOKEN,
        "doorty_telegram__api_url": telegram.url,
        "doorty_administrators": OWNER["id"],
        **kwargs,
    }
    (folder / ".env").write_text(
        "".join(f"{k}={v}\n" for k, v in values.items())
    )


def start_server(folder, telegram):
    port = get_port()
    write_settings(
        folder,
        telegram,
        doorty_telegram__webhook_base_url="https://bot.example.com",
        doorty_telegram__host="127.0.0.1",
        doorty_telegram__port=port,
    )
    command = [sys.executable, "-m", "doorty", "start"]
    return command, port, "https://bot.example.com"


def copy_project(folder):
    """Make a copy, because Wrangler reads .env in the folder of the project."""
    for name in (
        "src", "pyproject.toml", "wrangler.jsonc", "public.jsonc", "pylock.toml",
    ):
        path = PROJECT / name
        if path.is_dir():
            shutil.copytree(
                path,
                folder / name,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        elif path.exists():
            shutil.copy(path, folder / name)


PYWRANGLER = (sys.executable, "-m", "pywrangler")


def run_wrangler(folder, *args):
    result = subprocess.run(
        [*PYWRANGLER, *args],
        cwd=folder,
        env=get_environment(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def start_cloudflare(folder, telegram):
    if not shutil.which("node"):
        pytest.skip("Node.js is not installed")
    port = get_port()
    copy_project(folder)
    write_settings(
        folder,
        telegram,
        # Cloudflare still has a setting that was deleted from .env
        doorty_text_templates__confirm_button_text="Deleted",
        DOORTY_NAMES=(
            "doorty_telegram__token,doorty_telegram__api_url,"
            "doorty_administrators"
        ),
    )
    run_wrangler(folder, "d1", "migrations", "apply", "DB", "--local")
    command = [*PYWRANGLER, "dev", "--port", str(port)]
    return command, port, f"https://127.0.0.1:{port}"


@pytest.fixture(params=[start_server, start_cloudflare])
def program(request, tmp_path):
    telegram = FakeTelegram()
    command, port, address = request.param(tmp_path, telegram)
    program = Program(
        tmp_path,
        command,
        telegram,
        port,
        lambda: telegram.of("setWebhook")[-1]["secret_token"],
    )
    # The clock of Cloudflare rings once a minute, so it can be the next time
    program.last_removal = 75 if request.param is start_server else 130
    try:
        # Your own server connects at start, Cloudflare when the page is opened
        status, text = wait_for(program.visit, 120)
        assert status in (200, 404), (status, text)
        wait_for(lambda: telegram.of("setMyCommands")[1:], 20)
        [webhook] = telegram.of("setWebhook")
        assert webhook["url"] == f"{address}/doorty/webhook"
        yield program
    except BaseException:
        print(program.log.read_text()[-6000:], telegram.calls[-5:], sep="\n")
        raise
    finally:
        program.stop()
        telegram.shutdown()


def test_story(program):
    telegram = program.telegram

    # Only Telegram knows the secret
    assert program.request("/doorty/webhook", {"update_id": 1}, "x")[0] == 401
    assert program.request("/doorty/webhook")[0] == 405
    assert program.request("/api/me")[0] == 404

    # A stranger can't add the bot, the owner can

    left, admin = {"status": "left"}, {"status": "administrator", **RIGHTS}
    program.change_member(
        ME, left, admin, by=person(66), kind="my_chat_member"
    )
    assert len(telegram.of("leaveChat")) == 1
    program.change_member(
        ME,
        left,
        admin,
        by={**OWNER, "language_code": "uk"},
        kind="my_chat_member",
    )
    assert "Починаю" in telegram.of("sendMessage")[-1]["text"]

    # Settings are saved
    program.press(OWNER, "settings:language:en")
    program.press(OWNER, "settings:remove_user_after:1")
    program.write("/settings@doorty_bot")
    text = telegram.of("sendMessage")[-1]["text"]
    assert "Settings of this group" in text and "1 min" in text
    program.press(OWNER, "settings:timeout_action:ban")
    program.press(person(66), "settings:remove_user_after:30")
    assert "Only administrators" in telegram.of("answerCallbackQuery")[-1]["text"]

    # Telegram must not repeat an update that can't work
    telegram.errors["editMessageText"] = 400
    program.press(OWNER, "settings:open:")
    telegram.errors.clear()

    # Or one that this version of the bot does not know yet
    program.change_member(person(10), left, {"status": "new"})

    # But it has to if Telegram itself did not work. Your own server answers
    # before it handles the update, so there it can't ask to repeat it
    telegram.errors["sendMessage"] = 502
    program.write(
        "/settings",
        status=200 if "doorty" in program.process.args else 500,
    )
    telegram.errors.clear()

    # Usual messages are not touched
    count = len(telegram.calls)
    program.write("hello /settings")
    assert len(telegram.calls) == count

    # The first person presses the button, the second one is silent, the third
    # one is silent too but somebody else added them
    program.join(5)
    message = telegram.of("sendMessage")[-1]
    assert "&lt;New&gt;" in message["text"]
    assert "verify_user:confirm:5" in message["reply_markup"]
    assert "Deleted" not in message["reply_markup"]
    program.join(6)
    joined_at = time.time()
    program.join(7, by=person(8))
    assert len(telegram.of("restrictChatMember")) == 3
    program.press(person(5), "verify_user:confirm:5")
    allowed = json.loads(telegram.of("restrictChatMember")[-1]["permissions"])
    assert allowed["can_send_messages"] is True
    assert "You are now a member" in telegram.of("editMessageText")[-1]["text"]

    # Private chats and channels
    program.write("/start", {"id": 1, "type": "private"})
    markup = telegram.of("sendMessage")[-1]["reply_markup"]
    assert "https://t.me/doorty_bot?startgroup" in markup
    assert '"callback_data":"trial"' in markup.replace(" ", "")
    program.press(person(1), "trial", chat={"id": 1, "type": "private"})
    assert "The door is open" in telegram.of("editMessageText")[-1]["text"]
    channel = {"id": -1009, "type": "channel", "title": "News"}
    program.send(my_chat_member={
        "chat": channel,
        "from": OWNER,
        "date": int(time.time()),
        "old_chat_member": {**left, "user": ME},
        "new_chat_member": {
            **admin,
            "can_post_messages": True,
            "can_edit_messages": True,
            "user": ME,
        },
    })
    assert telegram.of("leaveChat")[-1]["chat_id"] == str(channel["id"])

    # The timer
    assert telegram.of("banChatMember") == telegram.of("unbanChatMember") == []
    count = len(telegram.of("editMessageText"))
    [banned] = wait_for(lambda: telegram.of("banChatMember"), 140)
    assert 55 < time.time() - joined_at < program.last_removal
    assert (banned["chat_id"], banned["user_id"]) == (str(GROUP["id"]), "6")
    # On Cloudflare the clock rings once a minute, so it can be the next time
    [removed] = wait_for(lambda: telegram.of("unbanChatMember"), 75)
    assert removed["user_id"] == "7"
    wait_for(lambda: len(telegram.of("editMessageText")) == count + 2, 5)
    assert "kicked" in telegram.of("editMessageText")[-1]["text"]

    # The group is forgotten with the bot
    program.change_member(ME, admin, left, by=OWNER, kind="my_chat_member")
    count = len(telegram.of("sendMessage"))
    program.write("/start@doorty_bot m10", user=person(67))
    assert len(telegram.of("sendMessage")) == count

    # A person who joins when the bot is being stopped also gets the button
    telegram.delays["restrictChatMember"] = 1
    count = len(telegram.of("sendMessage"))
    program.join(9, is_last=True)
    program.stop()
    assert len(telegram.of("sendMessage")) == count + 1

    # The token is a password, it can't be in logs
    log = program.log.read_text()
    assert TOKEN.split(":")[1] not in log
    if "doorty" in program.process.args:
        assert program.process.returncode == 0
        assert "Bot stopped" in log
    else:
        # Names of people can't be there too
        assert "Update skipped" in log
        assert person(10)["first_name"] not in log
