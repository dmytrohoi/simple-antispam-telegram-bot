"""The public bot with a fake Telegram, for tests of additions."""

import asyncio
import base64
import hmac
import json
import time
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from aiogram import types as t
from aiogram.exceptions import TelegramUnauthorizedError
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import (
    encode_dss_signature,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256

from doorty.additions.dashboard.login import get_hash
from doorty.bot import doorty
from doorty.cloudflare.newcomers import DurableNewcomers
from doorty.modules.bot.remove_silent import remove_silent
from doorty.web import Request, Web, answer

from .conftest import (
    ADMIN,
    CHAT,
    USER,
    FakeHouse,
    FakeStorage,
    FakeTelegram,
    admin,
    left,
    make_message,
    member,
)

ADDRESS = "https://bot.example.com"
ISSUER = "https://oauth.telegram.org"
MAIN = 123456789
SETTINGS = {
    "doorty_administrators": "*",
    # ADMIN is the owner of the service
    "doorty_owners": "1",
    "doorty_dashboard__address": ADDRESS,
    "doorty_dashboard__client_secret": "client secret",
    "doorty_multi_bots__token_key": base64.b64encode(b"k" * 32).decode(),
    "doorty_multi_bots__webhook_key": "w" * 64,
}
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
# Another person, OTHER is a neighbour without rights
OWNER = t.User(id=3, is_bot=False, first_name="Owner of a bot")


def to_base64(data):
    if isinstance(data, int):
        data = data.to_bytes((data.bit_length() + 7) // 8)
    if isinstance(data, dict):
        data = json.dumps(data).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def from_base64(text):
    return base64.urlsafe_b64decode(text + "==")


def make_token(bot_id=555000, letter="B"):
    return f"{bot_id}:{letter * 35}"


class BotFather(FakeTelegram):
    """Telegram with several bots, their webhooks and tokens."""

    def __init__(self):
        super().__init__()
        self.webhooks = {}
        self.secrets = {}
        self.usernames = {MAIN: "test_bot"}
        self.revoked = set()
        # Every request with the bot that has sent it
        self.log = []

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        self.log.append((bot.id, name, method))
        if bot.token in self.revoked:
            self.calls.append(method)
            raise TelegramUnauthorizedError(method=method, message="401")
        result = await super().make_request(bot, method, timeout)
        if name == "GetMe":
            username = self.usernames.get(bot.id, f"bot_{bot.id}_bot")
            return result.model_copy(update={"username": username})
        if name == "SetWebhook":
            self.webhooks[bot.id] = t.WebhookInfo(
                url=method.url,
                has_custom_certificate=False,
                pending_update_count=0,
                allowed_updates=method.allowed_updates,
            )
            self.secrets[bot.id] = method.secret_token
        if name == "DeleteWebhook":
            self.webhooks.pop(bot.id, None)
        if name == "GetWebhookInfo":
            return self.webhooks.get(bot.id) or t.WebhookInfo(
                url="", has_custom_certificate=False, pending_update_count=0
            )
        if name == "GetChatAdministrators":
            return [
                x
                for key, x in self.members.items()
                if isinstance(x, (t.ChatMemberAdministrator, t.ChatMemberOwner))
                and (not isinstance(key, tuple) or key[0] == method.chat_id)
            ]
        return result

    def of(self, name, bot_id=None):
        return [
            method
            for sender, method_name, method in self.log
            if method_name == name and bot_id in (None, sender)
        ]


class FakeWeb(Web):
    """What Cloudflare gives, the cryptography is real."""

    def __init__(self):
        self.house = None
        self.newcomers = {}
        self.limits = {}
        self.attempts = Counter()
        # Codes of Telegram Login that are not used yet
        self.codes = {}
        self.asked = []
        self.timer_starts = 0
        self.is_timer_broken = False

    async def finish(self, work):
        return await asyncio.shield(work)

    async def start_timer(self):
        if self.is_timer_broken:
            raise OSError
        self.timer_starts += 1

    def get_newcomers(self, bot_id, chat_id):
        return self.newcomers.setdefault(
            (bot_id, chat_id), DurableNewcomers(FakeStorage())
        )

    async def send_to_group(self, bot_id, chat_id, update):
        if door := await self.house.find_door(bot_id):
            door = replace(door, newcomers=self.get_newcomers(bot_id, chat_id))
            await doorty.feed(door, t.Update.model_validate_json(update))

    async def is_too_often(self, limit, key):
        self.attempts[limit, key] += 1
        return self.attempts[limit, key] > self.limits.get(limit, 1000)

    async def ask(self, url, form=None, headers=None):
        self.asked.append((url, form, headers))
        if url == f"{ISSUER}/.well-known/jwks.json":
            numbers = KEY.public_key().public_numbers()
            return 200, json.dumps({"keys": [{
                "kty": "RSA",
                "kid": "1",
                "alg": "RS256",
                "n": to_base64(numbers.n),
                "e": to_base64(numbers.e),
            }]})
        assert url == f"{ISSUER}/token"
        code = self.codes.pop(form["code"], None)
        if not code or code["challenge"] != get_hash(form["code_verifier"]):
            return 400, "{}"
        return 200, json.dumps({"id_token": code["token"]})

    async def encrypt(self, key, iv, text, bound_to):
        return AESGCM(key).encrypt(iv, text, bound_to)

    async def decrypt(self, key, iv, data, bound_to):
        try:
            return AESGCM(key).decrypt(iv, data, bound_to)
        except InvalidTag:
            raise ValueError("The key does not fit") from None

    async def is_signed(self, key, algorithm, data, signature):
        try:
            if algorithm == "RS256":
                rsa.RSAPublicNumbers(
                    *(int.from_bytes(from_base64(key[x])) for x in "en")
                ).public_key().verify(
                    signature, data, padding.PKCS1v15(), SHA256()
                )
            else:
                x, y = (int.from_bytes(from_base64(key[x])) for x in "xy")
                r, s = (
                    int.from_bytes(x) for x in (signature[:32], signature[32:])
                )
                ec.EllipticCurvePublicNumbers(
                    x, y, ec.SECP256R1()
                ).public_key().verify(
                    encode_dss_signature(r, s), data, ec.ECDSA(SHA256())
                )
        except InvalidSignature:
            return False
        return True


def sign(claims, header=None, key=KEY):
    """Make a token like the one of Telegram Login."""
    head = to_base64({"alg": "RS256", "kid": "1", **(header or {})})
    text = f"{head}.{to_base64(claims)}"
    signature = key.sign(text.encode(), padding.PKCS1v15(), SHA256())
    return f"{text}.{to_base64(signature)}"


def get_claims(user, **changes):
    now = int(time.time())
    return {
        "iss": ISSUER,
        "aud": str(MAIN),
        # It is not the ID that bots know
        "sub": "99887766",
        "id": user.id,
        "name": user.first_name,
        "iat": now,
        "exp": now + 300,
        **changes,
    }


def make_launch(user, token, /, **changes):
    """Make the data that Telegram gives to a page inside it."""
    data = {
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps({
            "id": user.id,
            "first_name": user.first_name,
            "last_name": "",
            "language_code": "uk",
            "allows_write_to_pm": True,
            "photo_url": "https://t.me/i/userpic/320/a.svg",
        }, ensure_ascii=False, separators=(",", ":")),
        "auth_date": str(int(time.time())),
        "signature": "x" * 86,
        **changes,
    }
    text = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    key = hmac.new(b"WebAppData", token.encode(), "sha256").digest()
    data["hash"] = hmac.new(key, text.encode(), "sha256").hexdigest()
    return urlencode(data, quote_via=quote)


class Browser:
    """A person with cookies on the page."""

    def __init__(self, world, user=None):
        self.world, self.user = world, user
        self.cookies = {}
        self.ip = "1.2.3.4"

    async def ask(self, method, path, body=None, **headers):
        """Send a request, returns the whole answer."""
        text = None if body is None else json.dumps(body)
        headers = {
            "cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items()),
            **({} if method == "GET" else {"origin": ADDRESS}),
            **({} if text is None else {
                "content-length": str(len(text.encode())),
            }),
            **headers,
        }

        async def read():
            return text or ""

        url = path if path.startswith("http") else f"{ADDRESS}{path}"
        # If something is wrong, a request can wait or ask for ever
        async with asyncio.timeout(10):
            response = await answer(self.world.house, Request(
                method, url, headers, read, ip=self.ip
            ))
        for name, value in response.headers:
            if name == "Set-Cookie":
                cookie, *flags = value.split("; ")
                key, _, value = cookie.partition("=")
                assert {"Secure", "HttpOnly", "Path=/", "SameSite=Lax"} <= {
                    *flags
                }
                self.cookies[key] = value
                if "Max-Age=0" in flags:
                    del self.cookies[key]
        return response

    async def call(self, method, path, body=None, status=200, **headers):
        """Send a request to the API, returns the data."""
        response = await self.ask(method, f"/api/{path}", body, **headers)
        assert response.status == status, response.body
        return json.loads(response.body)

    async def get(self, path, status=200):
        return await self.call("GET", path, status=status)

    async def refused(self, method, path, body=None):
        """Send a request that has to fail, returns the status and reason."""
        response = await self.ask(method, f"/api/{path}", body)
        assert response.status >= 400, response.body
        return response.status, json.loads(response.body)["error"]

    async def open_telegram(self):
        """Start a sign-in, returns what Telegram gets."""
        response = await self.ask("GET", "/login")
        assert response.status == 303
        url = dict(response.headers)["Location"]
        assert url.startswith(f"{ISSUER}/auth?")
        return dict(parse_qsl(urlsplit(url).query))

    async def come_back(self, query, token=None, **changes):
        """Finish the sign-in with an answer of Telegram."""
        token = token or sign(
            get_claims(self.user, nonce=query["nonce"], **changes)
        )
        self.world.web.codes["code"] = {
            "challenge": query["code_challenge"], "token": token,
        }
        response = await self.ask(
            "GET", f"/login/callback?code=code&state={query['state']}"
        )
        assert response.status == 303
        return dict(response.headers)["Location"]

    async def sign_in(self):
        assert await self.come_back(await self.open_telegram()) == "/"
        return self

    async def sign_in_long_ago(self):
        """Sign in, but not to change bots."""
        await self.sign_in()
        await self.world.sql(
            "UPDATE sessions SET created_at = created_at - 3600 "
            "WHERE user_id = ?", self.user.id
        )
        return self


class World:
    """The public bot with everything around it."""

    def __init__(self):
        self.telegram = BotFather()
        self.web = FakeWeb()
        self.house = FakeHouse(self.telegram, web=self.web)
        self.web.house = self.house
        self.update_id = 0
        self.sql = self.house.database.run
        self.telegram.usernames[555000] = "own_bot"

    async def start(self):
        response = await Browser(self).ask("GET", "/connect")
        assert response.status == 200, response.body
        # A minute later
        self.house.connected.clear()
        self.telegram.calls.clear()
        self.telegram.log.clear()
        return self

    def make_launch(self, user, /, **changes):
        token = self.house.settings.telegram.token.get_secret_value()
        return make_launch(user, token, **changes)

    def browser(self, user=None):
        return Browser(self, user)

    async def sign_in(self, user):
        return await Browser(self, user).sign_in()

    async def timer(self):
        for addition in self.house.additions:
            await addition.on_timer(self.house)

    # ---- what Telegram sends

    async def send(self, bot_id=MAIN, status=200, **update):
        self.update_id += 1
        update = t.Update(update_id=self.update_id, **update)
        path = "/doorty/webhook" + ("" if bot_id == MAIN else f"/{bot_id}")
        text = update.model_dump_json(exclude_none=True, by_alias=True)

        async def read():
            return text

        response = await answer(self.house, Request(
            "POST",
            f"{ADDRESS}{path}",
            {"x-telegram-bot-api-secret-token": self.telegram.secrets[bot_id]},
            read,
        ))
        assert response.status == status

    async def change(
        self, old, new, by=USER, chat=CHAT, bot_id=MAIN, me=False
    ):
        event = t.ChatMemberUpdated(
            chat=chat,
            from_user=by,
            date=datetime.now(UTC),
            old_chat_member=old,
            new_chat_member=new,
        )
        name = "my_chat_member" if me else "chat_member"
        await self.send(bot_id, **{name: event})

    async def add_bot(
        self, bot_id=MAIN, chat=CHAT, by=ADMIN, can_ban=True, people=None
    ):
        """A person adds the bot to their group."""
        me = t.User(id=bot_id, is_bot=True, first_name="Bot")
        self.telegram.members[chat.id, bot_id] = admin(me, can_ban)
        for user in people or [by]:
            self.telegram.members[chat.id, user.id] = admin(user)
        await self.change(
            left(me), admin(me, can_ban), by, chat, bot_id, me=True
        )

    async def remove_bot(self, bot_id=MAIN, chat=CHAT, by=ADMIN):
        me = t.User(id=bot_id, is_bot=True, first_name="Bot")
        await self.change(admin(me), left(me), by, chat, bot_id, me=True)

    async def join(self, user=USER, chat=CHAT, bot_id=MAIN):
        self.telegram.members.pop(user.id, None)
        await self.change(left(user), member(user), user, chat, bot_id)

    async def leave(self, user=USER, chat=CHAT, bot_id=MAIN):
        self.telegram.members.pop(user.id, None)
        await self.change(member(user), left(user), user, chat, bot_id)

    async def write(self, text, user=ADMIN, chat=CHAT, bot_id=MAIN, **kwargs):
        await self.send(bot_id, message=make_message(
            chat,
            user,
            text=text,
            entities=[t.MessageEntity(
                type="bot_command", offset=0, length=len(text.split()[0])
            )],
            **kwargs,
        ))

    async def press(self, user=USER, chat=CHAT, bot_id=MAIN, data=None):
        data = data or f"verify_user:confirm:{user.id}"
        me = t.User(id=bot_id, is_bot=True, first_name="Bot")
        keyboard = [[t.InlineKeyboardButton(text="x", callback_data=data)]]
        await self.send(bot_id, callback_query=t.CallbackQuery(
            id="1",
            from_user=user,
            chat_instance="x",
            data=data,
            message=make_message(
                chat,
                me,
                text="x",
                reply_markup=t.InlineKeyboardMarkup(inline_keyboard=keyboard),
            ),
        ))

    async def timeout(self, user=USER, chat=CHAT, bot_id=MAIN):
        """The time of the person is over."""
        newcomers = self.web.get_newcomers(bot_id, chat.id)
        newcomer = await newcomers.get(chat.id, user.id)
        await newcomers.save(newcomer, 0)
        door = await self.house.find_door(bot_id)
        await remove_silent(replace(door, newcomers=newcomers), newcomer)

    # ---- other things

    async def connect(self, user=OWNER, token=None, **kwargs):
        """A person connects their own bot, returns their browser."""
        browser = await self.sign_in(user)
        token = token or make_token()
        await browser.call("POST", "bots", {"token": token, **kwargs})
        return browser

    def get_messages(self, chat_id):
        return [
            x.text
            for x in self.telegram.of("SendMessage")
            if x.chat_id == chat_id
        ]
