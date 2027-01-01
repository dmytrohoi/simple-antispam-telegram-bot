"""
Everything that comes to the address of the bot: updates and pages.

Only platforms with pages use it. Your own server takes updates with aiogram.
"""

__all__ = ("Request", "Response", "Web", "answer")

import hmac
import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from ipaddress import IPv6Network, ip_address
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlsplit

from aiogram.exceptions import (
    TelegramNotFound,
    TelegramUnauthorizedError,
)
from aiogram.utils.token import TokenValidationError
from loguru import logger

from doorty.modules.bot.setup import set_up

if TYPE_CHECKING:
    from doorty.house import House

COMMAND = re.compile(r"/(settings|start)(@|\s|$)")
CONNECT_TIME = 60  # seconds


@dataclass(frozen=True)
class Request:
    """
    A request from a browser or from Telegram.

    Attributes:
        method: GET, POST and so on.
        url: The full address.
        headers: Headers, their names are in lower case.
        read: Reads the body. It is not read before somebody needs it.
        ip: The IP address, empty if it is not known.

    """

    method: str
    url: str
    headers: Mapping[str, str]
    read: Callable[[], Awaitable[str]]
    ip: str = ""

    @property
    def visitor(self) -> str:
        """
        Get whose attempts a limit has to count together.

        One home or server has a whole /64 network of IPv6 and can use another
        address from it for every request.
        """
        try:
            ip = ip_address(self.ip)
            if ip.version == 4:
                return str(ip)
            return str(ip.ipv4_mapped or IPv6Network((int(ip), 64), False))
        except ValueError:
            return self.ip

    @property
    def path(self) -> str:
        """
        Get the path of the address.
        """
        return urlsplit(self.url).path

    @property
    def query(self) -> dict[str, str]:
        """
        Get values after "?" in the address.
        """
        return dict(parse_qsl(urlsplit(self.url).query))


@dataclass
class Response:
    """An answer. Several headers can have the same name, like Set-Cookie."""

    status: int = 200
    body: str = ""
    headers: list[tuple[str, str]] = field(default_factory=list)
    content_type: str = "text/plain; charset=utf-8"

    @classmethod
    def json(cls, data: object, status: int = 200, headers=()) -> "Response":
        """
        Answer with data.
        """
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        return cls(status, body, list(headers), "application/json")


class Web(ABC):
    """What pages need from the platform."""

    @abstractmethod
    async def send_to_group(self, bot_id: int, chat_id: int, update: str):
        """
        Give an update to the place that guards the group.
        """

    @abstractmethod
    async def is_too_often(self, limit: str, key: str) -> bool:
        """
        Count one more attempt.

        Args:
            limit (str): VISIT for pages that everybody can open, API for
                people who signed in, FRESH for dangerous changes.
            key (str): Who does it.

        """

    @abstractmethod
    async def finish[T](self, work: Coroutine[Any, Any, T]) -> T:
        """
        Do something to its end, also if the visitor leaves meanwhile.
        """

    @abstractmethod
    async def ask(
        self, url: str, form: dict | None = None, headers: dict | None = None
    ) -> tuple[int, str]:
        """
        Ask another site, with POST if there is a form.
        """

    @abstractmethod
    async def encrypt(
        self, key: bytes, iv: bytes, text: bytes, bound_to: bytes
    ) -> bytes:
        """
        Encrypt with AES-256-GCM. It can be read only with the same "bound_to".
        """

    @abstractmethod
    async def decrypt(
        self, key: bytes, iv: bytes, data: bytes, bound_to: bytes
    ) -> bytes:
        """
        Decrypt, ValueError if the key or "bound_to" is wrong.
        """

    @abstractmethod
    async def is_signed(
        self, key: dict, algorithm: str, data: bytes, signature: bytes
    ) -> bool:
        """
        Check a signature, RS256 or ES256, with a public key (JWK).
        """

    @abstractmethod
    async def start_timer(self):
        """
        Start jobs of additions now, and then again and again.
        """


def get_chat_id(update: dict) -> int | None:
    """
    Find the chat of an update.
    """
    event = (
        update.get("my_chat_member")
        or update.get("chat_member")
        or (update.get("callback_query") or {}).get("message")
        or update.get("message")
    )
    return event["chat"]["id"] if event else None


def is_needed(update: dict, bot_id: int) -> bool:
    """
    Check if the bot has something to do with an update.

    An administrator gets all messages of a group, only commands are used.
    Telegram also tells the bot about its own mutes and removals. Whom it has
    let in or made an administrator is another thing: its owner can use the
    same bot for that.
    """
    if change := update.get("chat_member"):
        before, after = change["old_chat_member"], change["new_chat_member"]
        was_inside = before.get(
            "is_member", before["status"] not in ("left", "kicked")
        )
        return (
            change["from"]["id"] != bot_id
            or not was_inside
            or "administrator" in (before["status"], after["status"])
        )
    message = update.get("message")
    return (
        not message
        or bool(message.get("migrate_to_chat_id"))
        or COMMAND.match(message.get("text") or "") is not None
    )


async def answer(house: "House", request: Request) -> Response:
    """
    Choose what to do with a request.
    """
    path = request.path
    webhook = house.settings.telegram.webhook_path
    if path == webhook or path.startswith(f"{webhook}/"):
        return await take_update(house, request, path[len(webhook) + 1:])

    await count_request(house)
    for addition in house.additions:
        if response := await addition.on_request(house, request):
            return response
    # An addition can have its own first page, then the second address is left
    if path in ("/", "/connect") and request.method == "GET":
        return await connect(house, request)
    return Response(404, "Not found")


async def count_request(
    house: "House", bot_id: int | None = None, chat_id: int | None = None
):
    """
    Tell additions about a request. Their errors never stop the bot.
    """
    for addition in house.additions:
        try:
            await addition.count_request(house, bot_id, chat_id)
        except Exception as e:
            logger.error(f"{type(addition).__name__} failed: {e}")


async def take_update(house: "House", request: Request, name: str) -> Response:
    """
    Take an update from Telegram, others do not know the secret.
    """
    if request.method != "POST":
        return Response(405, "Only for Telegram")
    is_id = re.fullmatch(r"[1-9]\d{0,15}", name) is not None
    bot_id = int(name) if is_id else house.main.bot.id
    # The main bot has only the short address
    is_right = not name or (is_id and bot_id != house.main.bot.id)
    expected = house.get_webhook_secret(bot_id) if is_right else None
    secret = request.headers.get("x-telegram-bot-api-secret-token") or ""
    if not expected or not hmac.compare_digest(
        secret.encode(), expected.encode()
    ):
        await count_request(house)
        return Response(401, "Wrong secret")

    text = await request.read()
    update = json.loads(text)
    chat_id = get_chat_id(update)
    await count_request(house, bot_id, chat_id)
    if chat_id is not None and is_needed(update, bot_id):
        await house.web.send_to_group(bot_id, chat_id, text)
    return Response()


async def connect(house: "House", request: Request) -> Response:
    """
    Connect the main bot, but only once a minute.

    Everybody can open this page, so it does not say whose bot it is. A flood
    can come from more addresses than a limit can count, and each visit would
    be many requests to Telegram.
    """
    if await house.web.is_too_often("VISIT", request.visitor):
        return Response(429, "Too many attempts. Try again in a minute.")
    address = house.get_address() or f"https://{urlsplit(request.url).netloc}"
    until, response = house.connected.get(address, (0, Response()))
    if until <= time.time():
        house.connected[address] = time.time() + CONNECT_TIME, Response(429, (
            "The bot is being connected now.\n\n"
            "Open this page again in a minute."
        ))

        async def work() -> Response:
            response = await connect_all(house, address)
            house.connected[address] = time.time() + CONNECT_TIME, response
            return response

        response = await house.web.finish(work())
    return response


async def connect_all(house: "House", address: str) -> Response:
    """
    Connect the main bot and start the timer of additions.
    """
    response = await connect_bot(house, address)
    if not any(x.needs_web for x in house.additions):
        return response
    try:
        # Also if the bot is not connected: the timer tries it again
        await house.web.start_timer()
    except Exception as e:
        logger.error(f"The timer is not started: {type(e).__name__}")
        if response.status == 200:
            return Response(502, (
                "❌ The bot is connected, but its timer does not work.\n\n"
                "Open this page again in a minute."
            ))
    return response


async def connect_bot(house: "House", address: str) -> Response:
    """
    Tell Telegram that the main bot is here.
    """
    try:
        await set_up(house.main, address)
    except (
        TelegramUnauthorizedError,
        TelegramNotFound,
        TokenValidationError,
    ):
        return Response(502, (
            "❌ Telegram does not accept the token.\n\n"
            "Check doorty_telegram__token and deploy again."
        ))
    except Exception as e:
        logger.error(f"The bot is not connected: {e}")
        return Response(502, (
            "❌ The bot is not connected.\n\n"
            "Open this page again in a minute."
        ))
    return Response(200, (
        "✅ The bot is connected.\n\n"
        "Press Start in your bot, then add it to your group."
    ))
