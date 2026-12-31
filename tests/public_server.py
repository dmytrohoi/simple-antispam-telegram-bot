"""
The whole public bot on this computer: the Workers runtime and the pages are
real, Telegram and its sign-in are fake.

It is used by test_public_bot.py and local.py.
"""

import html
import json
import re
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlencode, urlsplit

from .public import (
    KEY,
    SETTINGS,
    get_claims,
    sign,
    to_base64,
)
from .test_whole_bot import (
    ABILITIES,
    MUTED,
    OWNER,
    PYWRANGLER,
    RIGHTS,
    FakeTelegram,
    Handler,
    Program,
    copy_project,
    get_port,
    get_time,
    person,
    run_wrangler,
    wait_for,
    write_settings,
)

MAIN = 123456789
OWN = 555000
CONFIG = ("--config", "public.jsonc")
PEOPLE = {
    1: "Olena, owner of the service",
    2: "Taras, a neighbour",
    3: "Nobody, no groups",
}


class PublicHandler(Handler):
    """Also the sign-in of Telegram, and buttons to play Telegram."""

    def do_GET(self):
        url = urlsplit(self.path)
        query = dict(parse_qsl(url.query))
        if url.path == "/auth":
            return self.open_sign_in(query)
        if url.path == "/.well-known/jwks.json":
            numbers = KEY.public_key().public_numbers()
            return self.reply(json.dumps({"keys": [{
                "kty": "RSA",
                "kid": "1",
                "n": to_base64(numbers.n),
                "e": to_base64(numbers.e),
            }]}))
        if self.server.control and url.path.startswith("/control"):
            try:
                text = self.server.control(url.path[9:], query)
            except Exception as e:
                return self.reply(f"{type(e).__name__}: {e}\n", 400)
            kind = "text/html" if text.startswith("<") else "text/plain"
            return self.reply(text, kind=f"{kind}; charset=utf-8")
        return self.reply("{}", 404)

    def open_sign_in(self, query):
        """The person chooses who they are, or it is in the address."""
        server = self.server
        if "user" not in query:
            links = "".join(
                f'<p><a href="/auth?{html.escape(urlencode({**query, "user": x}))}">'
                f"{name}</a></p>"
                for x, name in PEOPLE.items()
            )
            back = urlencode({"error": "x", "state": query["state"]})
            links += f'<p><a href="{query["redirect_uri"]}?{back}">Cancel</a>'
            return self.reply(
                f"<h1>Not real Telegram. Who are you?</h1>{links}",
                kind="text/html; charset=utf-8",
            )
        code = f"code{len(server.codes)}"
        server.codes[code] = query
        back = urlencode({"code": code, "state": query["state"]})
        self.send_response(303)
        self.send_header("Location", f"{query['redirect_uri']}?{back}")
        self.end_headers()
        return None

    def do_POST(self):
        if self.path != "/token":
            token = re.match(r"/bot([^/]+)/", self.path)[1]
            self.server.now.bot_id = int(token.split(":")[0])
            if token in self.server.revoked:
                self.rfile.read(int(self.headers["Content-Length"] or 0))
                return self.reply(json.dumps({
                    "ok": False,
                    "error_code": 401,
                    "description": "Unauthorized",
                }), 401)
            return super().do_POST()
        size = int(self.headers["Content-Length"])
        form = dict(parse_qsl(self.rfile.read(size).decode()))
        query = self.server.codes.pop(form["code"])
        user_id = int(query["user"])
        claims = get_claims(
            get_user(user_id),
            iss=self.server.url,
            aud=form["client_id"],
            nonce=query["nonce"],
            name=PEOPLE[user_id].split(",")[0],
        )
        return self.reply(json.dumps({"id_token": sign(claims)}))

    def reply(self, text, status=200, kind="application/json"):
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def get_user(user_id):
    class User:
        id = user_id
        first_name = "?"

    return User


class PublicTelegram(FakeTelegram):
    """Telegram with several bots and groups."""

    handler = PublicHandler

    def __init__(self):
        self.now = threading.local()
        self.codes = {}
        self.webhooks = {}
        self.revoked = set()
        self.usernames = {MAIN: "doorty_bot"}
        # (group, person): what Telegram knows about them
        self.people = {}
        self.control = None
        super().__init__()

    def get_username(self, bot_id):
        return self.usernames.get(bot_id, f"front_{bot_id}_bot")

    def answer(self, method, data):
        bot_id = self.now.bot_id
        self.calls.append((method, {**data, "bot_id": bot_id}))
        chat_id = int(data.get("chat_id") or 0)
        if method == "getMe":
            return {
                "id": bot_id,
                "is_bot": True,
                "first_name": "Doorty" if bot_id == MAIN else "Front door",
                "username": self.get_username(bot_id),
                **ABILITIES,
            }
        if method == "setWebhook":
            self.webhooks[bot_id] = data
        if method == "deleteWebhook":
            self.webhooks.pop(bot_id, None)
        if method == "getWebhookInfo":
            data = self.webhooks.get(bot_id, {})
            return {
                "url": data.get("url", ""),
                "has_custom_certificate": False,
                "pending_update_count": 0,
                "allowed_updates": json.loads(
                    data.get("allowed_updates", "[]")
                ),
            }
        if method == "getChatMember":
            return self.get_member(chat_id, int(data["user_id"]))
        if method == "getChatAdministrators":
            return [
                self.get_member(chat_id, user_id)
                for (group, user_id), x in self.people.items()
                if group == chat_id and x["status"] == "administrator"
            ]
        if method == "restrictChatMember":
            self.people[chat_id, int(data["user_id"])] = {
                "status": "restricted",
                "is_member": True,
                "until_date": get_time(data["until_date"]),
                **MUTED,
            }
        if method in ("sendMessage", "editMessageText"):
            return {
                "message_id": int(data.get("message_id") or len(self.calls)),
                "date": 1,
                "chat": {"id": chat_id, "type": "supergroup", "title": "x"},
            }
        return True

    def get_member(self, chat_id, user_id):
        bots = (MAIN, *self.webhooks)
        name = {} if user_id not in bots else {
            "is_bot": True, "first_name": "Bot",
        }
        return {
            "status": "left",
            **self.people.get((chat_id, user_id), {}),
            "user": person(user_id, **name),
        }

    def allow(self, chat_id, user_id, is_on=True):
        """Make a person or a bot an administrator."""
        self.people[chat_id, user_id] = {
            "status": "administrator",
            **RIGHTS,
            "can_restrict_members": is_on,
        }
        return self.get_member(chat_id, user_id)


class PublicProgram(Program):
    """The started public bot, and what Telegram sends to it."""

    def __init__(self, folder, telegram, port):
        self.address = f"http://127.0.0.1:{port}"
        command = [*PYWRANGLER, "dev", *CONFIG, "--port", str(port)]
        super().__init__(folder, command, telegram, port, self.get_secret)

    def get_secret(self):
        return self.telegram.webhooks[self.bot_id]["secret_token"]

    @property
    def bot_id(self):
        name = self.webhook.split("/")[-1]
        return int(name) if name.isdigit() else MAIN

    def use(self, bot_id):
        """Next updates are for this bot."""
        self.webhook = "/doorty/webhook" + (
            "" if bot_id == MAIN else f"/{bot_id}"
        )
        return self

    def get_me(self):
        return {"id": self.bot_id, "is_bot": True, "first_name": "Bot"}

    def tell(self, user, old, new, chat, kind="chat_member", by=None):
        self.send(**{kind: {
            "chat": chat,
            "from": by or user,
            "date": int(time.time()),
            "old_chat_member": {**old, "user": user},
            "new_chat_member": {**new, "user": user},
        }})

    def add_bot(self, chat, by=OWNER, is_on=True):
        """A person adds the bot to a group."""
        self.telegram.allow(chat["id"], by["id"])
        me = self.telegram.allow(chat["id"], self.bot_id, is_on)
        self.tell(
            self.get_me(), {"status": "left"}, me, chat, "my_chat_member", by
        )

    def give_rights(self, chat, by=OWNER, is_on=True):
        old = self.telegram.allow(chat["id"], self.bot_id, not is_on)
        new = self.telegram.allow(chat["id"], self.bot_id, is_on)
        self.tell(self.get_me(), old, new, chat, "my_chat_member", by)

    def remove_bot(self, chat, by=OWNER):
        old = self.telegram.get_member(chat["id"], self.bot_id)
        self.telegram.people.pop((chat["id"], self.bot_id), None)
        self.tell(
            self.get_me(), old, {"status": "left"}, chat, "my_chat_member", by
        )

    def move(self, chat, new_id):
        """The group becomes a supergroup, everybody is there."""
        people = self.telegram.people
        for old_id, user_id in list(people):
            if old_id == chat["id"]:
                people[new_id, user_id] = people.pop((old_id, user_id))
        self.send(message={
            "message_id": 6,
            "date": int(time.time()),
            "chat": {**chat, "type": "group"},
            "from": OWNER,
            "migrate_to_chat_id": new_id,
        })

    def come(self, chat, user_id):
        self.telegram.people.pop((chat["id"], user_id), None)
        self.tell(
            person(user_id), {"status": "left"}, {"status": "member"}, chat
        )

    def go(self, chat, user_id):
        self.telegram.people.pop((chat["id"], user_id), None)
        self.tell(
            person(user_id), {"status": "member"}, {"status": "left"}, chat
        )

    def click(self, chat, user_id):
        data = f"verify_user:confirm:{user_id}"
        self.send(callback_query={
            "id": "1",
            "from": person(user_id),
            "chat_instance": "1",
            "data": data,
            "message": {
                "message_id": 5,
                "date": 1,
                "chat": chat,
                "from": self.get_me(),
                "text": "x",
                "reply_markup": {
                    "inline_keyboard": [[{"text": "x", "callback_data": data}]]
                },
            },
        })

    def start(self, user=OWNER):
        """A person presses Start in a private chat."""
        self.write("/start", {"id": user["id"], "type": "private"}, user)

    def tick(self):
        """Do all jobs of the clock now, see Default.scheduled."""
        url = f"{self.address}/cdn-cgi/handler/scheduled"
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.status


class Visitor:
    """A browser: it keeps cookies and does not follow redirects."""

    def __init__(self, program):
        self.program = program
        self.cookies = {}

    def open(self, method, url, body=None, headers=None):
        if url.startswith("/"):
            url = self.program.address + url
        headers = {
            "Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items()),
            "Origin": self.program.address,
            "Content-Type": "application/json",
            **(headers or {}),
        }
        request = urllib.request.Request(
            url,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers=headers,
        )
        opener = urllib.request.build_opener(StayHere)
        try:
            response = opener.open(request, timeout=60)
        except urllib.error.HTTPError as e:
            response = e
        with response:
            for line in response.headers.get_all("Set-Cookie") or []:
                name, _, value = line.split(";")[0].partition("=")
                self.cookies[name] = value
                if not value:
                    del self.cookies[name]
            return response.status, response.headers, response.read().decode()

    def call(self, method, path, body=None):
        status, _, text = self.open(method, f"/api/{path}", body)
        return status, json.loads(text)

    def get(self, path):
        status, data = self.call("GET", path)
        assert status == 200, data
        return data

    def sign_in(self, user_id):
        _, headers, _ = self.open("GET", "/login")
        _, headers, _ = self.open("GET", f"{headers['Location']}&user={user_id}")
        status, headers, _ = self.open("GET", headers["Location"])
        assert (status, headers["Location"]) == (303, "/")
        return self


class StayHere(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def start_public_bot(folder, port=None, prepare=None):
    """Start everything, "prepare" can add data to the empty database."""
    telegram, port = PublicTelegram(), port or get_port()
    copy_project(folder)
    write_settings(folder, telegram, **{
        **SETTINGS,
        "doorty_dashboard__address": f"http://127.0.0.1:{port}",
        "doorty_dashboard__login_url": telegram.url,
    })
    run_wrangler(folder, "d1", "migrations", "apply", "DB", "--local", *CONFIG)
    if prepare:
        prepare(folder)
    program = PublicProgram(folder, telegram, port)
    try:
        visitor = Visitor(program)

        def connect():
            try:
                status, _, text = visitor.open("GET", "/connect")
            except OSError:
                return None
            if status == 429:
                return None
            assert status == 200, text
            return text

        wait_for(connect, 120, 1)
        program.connected_at = time.time()
    except BaseException:
        print(program.log.read_text()[-6000:])
        stop(program)
        raise
    return program


def stop(program):
    program.stop()
    program.telegram.shutdown()
