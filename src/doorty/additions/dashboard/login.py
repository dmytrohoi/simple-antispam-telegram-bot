"""
Sign-in with Telegram, there are two ways.

In a browser: OpenID Connect with PKCE, then a cookie.
https://core.telegram.org/bots/telegram-login

Inside Telegram, with the menu button of the bot: Telegram gives the page data
with a signature. Such a page can be in a frame, where browsers do not send
cookies, so it sends its session in a header and does not keep it.
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""

__all__ = (
    "Session",
    "finish_login",
    "get_session",
    "login_inside_telegram",
    "require_fresh",
    "sign_out",
    "start_login",
)

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode

from loguru import logger

from doorty.web import Response

from .errors import ApiError, read_body
from .settings import DashboardSettings

if TYPE_CHECKING:
    from doorty.house import House
    from doorty.web import Request

LOGIN_TIME = 10 * 60  # seconds
SESSION_TIME = 12 * 60 * 60
# Dangerous things can be done only this long after a sign-in
FRESH_TIME = 10 * 60
CLOCK_MARGIN = 30

# Browsers accept "__Host-" cookies only from this exact address over HTTPS
SESSION = "__Host-session"
LOGIN = "__Host-login"


@dataclass(frozen=True)
class Session:
    """A person who signed in."""

    id_hash: str
    user_id: int
    name: str
    is_fresh: bool


class LoginError(Exception):
    """The answer of Telegram is not for this sign-in."""


def to_base64(data: bytes) -> str:
    """
    Encode for addresses and cookies.
    """
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def from_base64(text: str) -> bytes:
    """
    Decode a part of a token.
    """
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def get_hash(text: str) -> str:
    """
    Make a value that does not tell the original one.
    """
    return to_base64(hashlib.sha256(text.encode()).digest())


def sign_session(house: "House", name: str) -> str:
    """
    Add a proof, so that nobody can invent a session.
    """
    token = house.settings.telegram.token.get_secret_value()
    proof = hmac.digest(token.encode(), f"session:{name}".encode(), "sha256")
    return f"{name}.{to_base64(proof)}"


def make_cookie(name: str, value: str, max_age: int) -> tuple[str, str]:
    """
    Make a header that sets a cookie, scripts can't read it.
    """
    return ("Set-Cookie", (
        f"{name}={value}; Path=/; Max-Age={max_age}; Secure; HttpOnly; "
        "SameSite=Lax"
    ))


def get_cookie(request: "Request", name: str) -> str:
    """
    Get a cookie, an empty text if there is no such one.

    Two cookies with one name mean that another site under the same domain has
    set one of them, so none of them is used.
    """
    values = []
    for part in (request.headers.get("cookie") or "").split(";"):
        # Without other spaces: strip() would remove Unicode ones, and browsers
        # do not protect "\u2000__Host-..."
        key, _, value = part.strip(" \t").partition("=")
        if key == name:
            values.append(value)
    return values[0] if len(values) == 1 else ""


def redirect(location: str, *cookies: tuple[str, str]) -> Response:
    """
    Send the browser to another page.
    """
    return Response(303, headers=[
        ("Location", location),
        ("Referrer-Policy", "no-referrer"),
        *cookies,
    ])


def get_client_id(house: "House") -> str:
    """
    Get the Client ID, usually it is the ID of the bot.
    """
    settings = house.read(DashboardSettings)
    return settings.client_id or str(house.main.bot.id)


def get_callback_url(house: "House") -> str:
    """
    Get the address that has to be allowed in @BotFather.
    """
    return f"{house.read(DashboardSettings).address}/login/callback"


def start_login(house: "House") -> Response:
    """
    Send the browser to Telegram. The cookie connects the answer to it.
    """
    state, verifier, nonce = (secrets.token_urlsafe(32) for _ in range(3))
    query = urlencode({
        "client_id": get_client_id(house),
        "redirect_uri": get_callback_url(house),
        "response_type": "code",
        "scope": "openid profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": get_hash(verifier),
        "code_challenge_method": "S256",
    })
    return redirect(
        f"{house.read(DashboardSettings).login_url}/auth?{query}",
        make_cookie(LOGIN, f"{state}.{verifier}.{nonce}", LOGIN_TIME),
    )


async def finish_login(house: "House", request: "Request") -> Response:
    """
    Check the answer of Telegram and start a session.
    """
    forget_login = make_cookie(LOGIN, "", 0)
    query = request.query
    try:
        state, _, rest = get_cookie(request, LOGIN).partition(".")
        verifier, _, nonce = rest.partition(".")
        if (
            not (state and verifier and nonce)
            or not hmac.compare_digest(
                state.encode(), query.get("state", "").encode()
            )
        ):
            raise LoginError("the answer is for another sign-in")
        if not query.get("code"):
            return redirect("/?login=cancelled", forget_login)
        user_id, name = await get_person(house, query["code"], verifier, nonce)
        session = await start_session(
            house, user_id, name, int(time.time()),
            old=get_cookie(request, SESSION),
        )
        return redirect(
            "/", forget_login, make_cookie(SESSION, session, SESSION_TIME)
        )
    except Exception as e:
        reason = e if isinstance(e, LoginError) else type(e).__name__
        logger.warning(f"Sign-in is refused: {reason}")
        return redirect("/?login=failed", forget_login)


async def get_person(
    house: "House", code: str, verifier: str, nonce: str
) -> tuple[int, str]:
    """
    Change the code for the Telegram ID and the name of the person.
    """
    settings = house.read(DashboardSettings)
    client_id = get_client_id(house)
    key = f"{client_id}:{settings.client_secret.get_secret_value()}"
    status, text = await house.web.ask(
        f"{settings.login_url}/token",
        form={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": get_callback_url(house),
            "client_id": client_id,
            "code_verifier": verifier,
        },
        headers={
            "Authorization": f"Basic {base64.b64encode(key.encode()).decode()}"
        },
    )
    if status != 200:
        raise LoginError(f"Telegram answered {status}")
    claims = await check_token(house, json.loads(text)["id_token"])

    # Telegram does not promise a nonce, "state" and PKCE do the same job
    if claims.get("nonce", nonce) != nonce:
        raise LoginError("wrong nonce")
    user_id = claims.get("id")
    # "sub" is another number, bots do not know it
    if type(user_id) is str and user_id.isdecimal():
        user_id = int(user_id)
    if type(user_id) is not int or user_id <= 0:
        raise LoginError("wrong user ID")
    return user_id, str(claims.get("name") or "")[:200]


async def check_token(house: "House", token: str) -> dict:
    """
    Check who has signed the token, for whom and when.
    """
    issuer = house.read(DashboardSettings).login_url
    head, body, signature = token.split(".")
    header = json.loads(from_base64(head))
    algorithm = header.get("alg")
    # "none" and algorithms with a shared key are not here on purpose
    if algorithm not in ("RS256", "ES256"):
        raise LoginError("wrong algorithm")

    status, text = await house.web.ask(f"{issuer}/.well-known/jwks.json")
    if status != 200:
        raise LoginError(f"no keys, Telegram answered {status}")
    kind = "RSA" if algorithm == "RS256" else "EC"
    keys = [
        x
        for x in json.loads(text)["keys"]
        if x.get("kid") == header.get("kid") and x.get("kty") == kind
    ]
    if not keys or not await house.web.is_signed(
        keys[0],
        algorithm,
        f"{head}.{body}".encode(),
        from_base64(signature),
    ):
        raise LoginError("wrong signature")

    claims = json.loads(from_base64(body))
    now = time.time()
    audience = claims.get("aud")
    if claims.get("iss") != issuer:
        raise LoginError("wrong issuer")
    if get_client_id(house) not in (
        audience if isinstance(audience, list) else [str(audience)]
    ):
        raise LoginError("it is for another bot")
    if not claims["exp"] > now - CLOCK_MARGIN:
        raise LoginError("it is too old")
    if not -CLOCK_MARGIN < now - claims["iat"] < LOGIN_TIME + CLOCK_MARGIN:
        raise LoginError("it was made at another time")
    return claims


async def login_inside_telegram(
    house: "House", request: "Request"
) -> Response:
    """
    Start a session for the page that Telegram has opened with the menu button.
    """
    if await house.web.is_too_often("VISIT", request.visitor):
        raise ApiError(429, "too_often")
    launch = (await read_body(request)).get("launch")
    try:
        user_id, name, opened_at = check_launch(
            house.settings.telegram.token.get_secret_value(), launch
        )
    except Exception as e:
        reason = e if isinstance(e, LoginError) else type(e).__name__
        logger.warning(f"Sign-in inside Telegram is refused: {reason}")
        raise ApiError(401, "wrong_launch") from None
    # One person can come from many addresses
    if await house.web.is_too_often("FRESH", f"launch:{user_id}"):
        raise ApiError(429, "too_often")
    # Data that is used again does not make the sign-in newer
    session = await start_session(house, user_id, name, opened_at)
    return Response.json({"session": session})


def check_launch(token: str, launch: object) -> tuple[int, str, int]:
    """
    Check the data of Telegram, returns the ID, the name and the time.
    """
    if not isinstance(launch, str):
        raise LoginError("no data")
    pairs = parse_qsl(launch, keep_blank_values=True, strict_parsing=True)
    values = dict(pairs)
    if len(values) != len(pairs):
        raise LoginError("a field is repeated")
    signature = values.pop("hash", "")
    text = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
    key = hmac.digest(b"WebAppData", token.encode(), "sha256")
    expected = hmac.digest(key, text.encode(), "sha256").hex()
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        raise LoginError("wrong signature")

    opened_at, now = int(values["auth_date"]), int(time.time())
    if not -CLOCK_MARGIN < now - opened_at < LOGIN_TIME + CLOCK_MARGIN:
        raise LoginError("it was made at another time")
    user = json.loads(values["user"])
    user_id = user["id"]
    if type(user_id) is not int or user_id <= 0:
        raise LoginError("wrong user ID")
    names = (user.get("first_name"), user.get("last_name"))
    name = " ".join(str(x) for x in names if x)
    return user_id, name[:200], min(opened_at, now)


async def start_session(
    house: "House", user_id: int, name: str, signed_in_at: int, old: str = ""
) -> str:
    """
    Remember the person instead of the one from the old session of the browser.

    Returns the secret that opens the session.
    """
    now = int(time.time())
    ends_at = now + SESSION_TIME
    session = sign_session(
        house, f"{user_id}.{ends_at}.{secrets.token_urlsafe(32)}"
    )
    await house.database.batch(
        ("DELETE FROM sessions WHERE id_hash = ?", get_hash(old)),
        (
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
            get_hash(session), user_id, name, signed_in_at, ends_at,
        ),
        (
            ("INSERT INTO users VALUES (?, ?, ?) "
             "ON CONFLICT DO UPDATE SET last_login_at = excluded.last_login_at"),
            user_id, now, now,
        ),
    )
    return session


async def get_session(
    house: "House", request: "Request"
) -> Session | None:
    """
    Find who sends the request.
    """
    # A page inside Telegram never uses the cookie, another person could have
    # signed in there
    header = request.headers.get("authorization")
    if header is None:
        session = get_cookie(request, SESSION)
    else:
        session = header.removeprefix("Bearer").strip()
    # Everybody can send something, but groups need the same database
    name = session.rpartition(".")[0]
    expected = sign_session(house, name)
    if not hmac.compare_digest(session.encode(), expected.encode()):
        return None
    person, ends_at, _ = name.split(".")
    id_hash, now = get_hash(session), int(time.time())
    if int(ends_at) <= now:
        return None
    # After a sign-out it still has its proof and can be in other hands. So it
    # must not use up all requests of its person, they are counted later. But
    # a person can collect such sessions, so all of them share 64 counters
    if await house.web.is_too_often("API", f"{person}.{id_hash[0]}"):
        raise ApiError(429, "too_often")
    rows = await house.database.run(
        "SELECT * FROM sessions WHERE id_hash = ? AND expires_at > ?",
        id_hash, now,
    )
    if not rows:
        return None
    return Session(
        id_hash=id_hash,
        user_id=rows[0]["user_id"],
        name=rows[0]["user_name"],
        is_fresh=rows[0]["created_at"] > now - FRESH_TIME,
    )


async def sign_out(
    house: "House",
    request: "Request",
    session: Session,
    is_everywhere: bool,
) -> Response:
    """
    Finish the session, or all sessions of the person.
    """
    if is_everywhere:
        await house.database.run(
            "DELETE FROM sessions WHERE user_id = ?", session.user_id
        )
    else:
        await house.database.run(
            "DELETE FROM sessions WHERE id_hash = ?", session.id_hash
        )
    # The cookie can be of another session, see get_session
    if "authorization" in request.headers:
        return Response.json({})
    return Response.json({}, headers=[make_cookie(SESSION, "", 0)])


async def require_fresh(house: "House", session: Session):
    """
    Allow a dangerous change only soon after a sign-in and not too often.
    """
    if not session.is_fresh:
        raise ApiError(403, "sign_in_again")
    if await house.web.is_too_often("FRESH", str(session.user_id)):
        raise ApiError(429, "too_often")
