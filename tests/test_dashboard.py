"""The dashboard: who can sign in, and what they can see and change."""

import asyncio
import json
import re
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram import types as t
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.utils.web_app import check_webapp_signature
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
)
from cryptography.hazmat.primitives.hashes import SHA256
from pydantic import SecretStr

from doorty.additions import dashboard
from doorty.additions.dashboard.alerts import write_to
from doorty.additions.dashboard.login import get_hash, sign_session
from doorty.modules.bot.setup import set_up
from doorty.web import Request

from .conftest import ADMIN, CHAT, OTHER, admin, member
from .public import (
    ADDRESS,
    ISSUER,
    MAIN,
    OWNER,
    get_claims,
    make_launch,
    make_token,
    sign,
    to_base64,
)

GROUP = f"groups/{MAIN}/{CHAT.id}"
SETTINGS = {
    "remove_user_after": 5, "timeout_action": "remove", "language": "en",
}


# ---- sign-in


async def test_sign_in(world):
    browser = world.browser(ADMIN)
    query = await browser.open_telegram()
    assert query["client_id"] == str(MAIN)
    assert query["redirect_uri"] == f"{ADDRESS}/login/callback"
    assert query["code_challenge_method"] == "S256"
    assert await browser.come_back(query) == "/"
    url, form, headers = world.web.asked[0]
    assert url == f"{ISSUER}/token"
    assert form["code"] == "code" and "client secret" not in str(form)
    assert headers["Authorization"].startswith("Basic ")

    me = await browser.get("me")
    assert me == {
        "id": ADMIN.id,
        "name": "Admin",
        "is_owner": True,
        "bot": {
            "id": MAIN, "username": "test_bot", "name": "Bot", "can_add": True,
        },
        "bots": [],
        "max_bots": 3,
        "can_change_bots": True,
    }
    # The database has no value that opens the page
    [cookie] = browser.cookies.values()
    rows = await world.sql("SELECT * FROM sessions")
    assert cookie not in str(rows)


NOW = int(datetime.now(UTC).timestamp())


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "https://evil.example"},
        {"aud": "5"},
        {"aud": ["5", "6"]},
        {"exp": NOW - 100},
        {"iat": NOW - 3600},
        {"iat": NOW + 3600},
        {"id": None},
        {"id": -1001234567890},
        {"id": True},
        {"id": "1 or 1"},
        {"nonce": "other"},
    ],
)
async def test_wrong_answers_of_telegram(world, changes):
    browser = world.browser(ADMIN)
    query = await browser.open_telegram()
    location = await browser.come_back(
        query, sign(get_claims(ADMIN, **{"nonce": query["nonce"], **changes}))
    )
    assert location == "/?login=failed"
    assert browser.cookies == {}
    assert await browser.refused("GET", "me") == (401, "signed_out")


def make_forged(name):
    claims = get_claims(ADMIN)
    head, body, signature = sign(claims).split(".")
    if name == "another key":
        return sign(claims, key=rsa.generate_private_key(65537, 2048))
    if name == "changed":
        return f"{head}.{to_base64({**claims, 'id': 5})}.{signature}"
    if name == "none":
        return f"{to_base64({'alg': 'none', 'kid': '1'})}.{body}."
    if name == "shared key":
        return f"{to_base64({'alg': 'HS256', 'kid': '1'})}.{body}.{signature}"
    if name == "unknown key":
        return sign(claims, {"kid": "2"})
    return "x"


@pytest.mark.parametrize(
    "name",
    ["another key", "changed", "none", "shared key", "unknown key", "text"],
)
async def test_forged_tokens(world, name):
    browser = world.browser(ADMIN)
    query = await browser.open_telegram()
    assert (
        await browser.come_back(query, make_forged(name)) == "/?login=failed"
    )
    assert await world.sql("SELECT * FROM sessions") == []


async def test_the_other_algorithm_and_a_text_id(world, monkeypatch):
    """Telegram can use ES256, and can send numbers as a text."""
    key = ec.generate_private_key(ec.SECP256R1())
    numbers = key.public_key().public_numbers()
    ask = world.web.ask

    async def answer(url, form=None, headers=None):
        if not url.endswith("jwks.json"):
            return await ask(url, form, headers)
        return 200, json.dumps({"keys": [{
            "kty": "EC", "kid": "e", "crv": "P-256",
            "x": to_base64(numbers.x.to_bytes(32)),
            "y": to_base64(numbers.y.to_bytes(32)),
        }]})

    monkeypatch.setattr(world.web, "ask", answer)
    claims = {**get_claims(ADMIN), "id": str(ADMIN.id), "aud": [str(MAIN)]}
    text = f"{to_base64({'alg': 'ES256', 'kid': 'e'})}.{to_base64(claims)}"
    r, s = decode_dss_signature(key.sign(text.encode(), ec.ECDSA(SHA256())))
    signature = to_base64(r.to_bytes(32) + s.to_bytes(32))
    browser = world.browser(ADMIN)
    query = await browser.open_telegram()
    assert await browser.come_back(query, f"{text}.{signature}") == "/"


async def test_the_answer_is_for_another_browser(world):
    """Nobody can sign in a person into a strange account."""
    query = await world.browser(OTHER).open_telegram()
    browser = world.browser(OTHER)
    assert await browser.come_back(query) == "/?login=failed"
    await browser.open_telegram()
    assert await browser.come_back(query) == "/?login=failed"
    # The right one works only once
    query = await browser.open_telegram()
    assert await browser.come_back(query) == "/"
    response = await browser.ask(
        "GET", f"/login/callback?code=code&state={query['state']}"
    )
    assert dict(response.headers)["Location"] == "/?login=failed"


async def test_cancelled_sign_in(world):
    browser = world.browser(ADMIN)
    query = await browser.open_telegram()
    response = await browser.ask(
        "GET", f"/login/callback?error=access_denied&state={query['state']}"
    )
    assert dict(response.headers)["Location"] == "/?login=cancelled"
    assert browser.cookies == {}


async def test_attempts_are_limited(world):
    world.web.limits = {"VISIT": 5}
    browser = world.browser(ADMIN)
    # The first one was "/connect" in the fixture
    for _ in range(4):
        assert (await browser.ask("GET", "/login")).status == 303
    for path in ("/login", "/login/callback?code=x", "/connect"):
        assert (await browser.ask("GET", path)).status == 429


@pytest.mark.parametrize(("ip", "visitor"), [
    ("1.2.3.4", "1.2.3.4"),
    ("2001:db8:1:2::5", "2001:db8:1:2::/64"),
    ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),
    ("2001:db8:1:3::5", "2001:db8:1:3::/64"),
    # These are IPv4 addresses of different people
    ("::ffff:1.2.3.4", "1.2.3.4"),
    ("fe80::1%en0", "fe80::/64"),
    ("", ""),
    ("unknown", "unknown"),
])
def test_visitor_is_a_network(ip, visitor):
    assert Request("GET", ADDRESS, {}, None, ip).visitor == visitor


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/connect"),
    ("GET", "/login"),
    ("GET", "/login/callback"),
    ("POST", "/api/telegram"),
])
async def test_other_addresses_of_one_home_do_not_help(world, method, path):
    world.web.limits = {"VISIT": 5}
    browser = world.browser()
    for number in range(5):
        browser.ip = f"2001:db8:1:2::{number}"
        assert (await browser.ask(method, path)).status != 429
    browser.ip = "2001:db8:1:2:3:4:5:6"
    assert (await browser.ask(method, path)).status == 429
    browser.ip = "2001:db8:1:3::1"
    assert (await browser.ask(method, path)).status != 429


async def test_sessions_end(world):
    first, second, other = [
        await world.sign_in(x) for x in (ADMIN, ADMIN, OTHER)
    ]
    cookies = dict(first.cookies)
    await first.call("DELETE", "session")
    assert first.cookies == {}
    first.cookies = cookies
    assert await first.refused("GET", "me") == (401, "signed_out")
    await second.get("me")

    third = await world.sign_in(ADMIN)
    await third.call("DELETE", "sessions")
    assert await second.refused("GET", "me") == (401, "signed_out")
    await other.get("me")
    await world.sql("UPDATE sessions SET expires_at = unixepoch()")
    assert await other.refused("GET", "me") == (401, "signed_out")
    # Not once a day: PRIVACY.md promises that sign-ins are kept for 12 hours
    await world.timer("dashboard.connection")
    assert await world.sql("SELECT * FROM sessions") == []


async def test_a_new_sign_in_replaces_the_old_one(world):
    browser = await world.sign_in(ADMIN)
    old = dict(browser.cookies)
    await browser.sign_in()
    assert browser.cookies != old
    browser.cookies = old
    assert await browser.refused("GET", "me") == (401, "signed_out")


async def test_cookie_of_another_site_under_the_domain(world):
    good, evil = [await world.sign_in(x) for x in (ADMIN, OTHER)]
    [[name, value]] = good.cookies.items()
    [strange] = evil.cookies.values()
    browser = world.browser()
    for cookie in (
        f"{name}={value}; {name}={strange}",
        f"\u2000{name}={strange}",
        f"{name}=",
        name,
    ):
        response = await browser.ask("GET", "/api/me", cookie=cookie)
        assert response.status == 401, cookie


# ---- inside Telegram


async def sign_in_inside(world, user, status=200, launch=None, **headers):
    answer = await world.browser().call(
        "POST", "telegram", {"launch": launch or world.make_launch(user)},
        status, **headers,
    )
    return answer.get("session") or answer["error"]


async def test_sign_in_inside_telegram(world):
    launch = world.make_launch(ADMIN)
    token = world.house.settings.telegram.token.get_secret_value()
    # The function of aiogram, it is written by other people
    assert check_webapp_signature(token, launch)
    browser = world.browser()
    response = await browser.ask("POST", "/api/telegram", {"launch": launch})
    assert response.status == 200 and browser.cookies == {}
    session = json.loads(response.body)["session"]
    header = {"authorization": f"Bearer {session}"}
    me = await browser.call("GET", "me", **header)
    assert (me["id"], me["name"], me["is_owner"], me["can_change_bots"]) == (
        ADMIN.id, "Admin", True, True,
    )
    assert session not in str(await world.sql("SELECT * FROM sessions"))
    await browser.call("DELETE", "session", **header)
    await browser.call("GET", "me", status=401, **header)


@pytest.mark.parametrize("change", [
    lambda world: "",
    lambda world: "x",
    lambda world: "hash=",
    lambda world: 5,
    lambda world: {"user": 1},
    lambda world: make_launch(ADMIN, "555000:" + "B" * 35),
    lambda world: world.make_launch(OTHER).replace("%3A2%2C", "%3A1%2C"),
    lambda world: world.make_launch(ADMIN) + "&user=%7B%22id%22%3A5%7D",
    lambda world: world.make_launch(ADMIN) + "&x=y",
    lambda world: "user=%7B%22id%22%3A5%7D&" + world.make_launch(ADMIN),
    lambda world: world.make_launch(ADMIN).split("&hash=")[0],
    lambda world: world.make_launch(ADMIN, auth_date=str(NOW - 3600)),
    lambda world: world.make_launch(ADMIN, auth_date=str(NOW + 3600)),
    lambda world: world.make_launch(ADMIN, auth_date="soon"),
    lambda world: world.make_launch(ADMIN, user="{}"),
    lambda world: world.make_launch(ADMIN, user="x"),
    lambda world: world.make_launch(ADMIN, user='{"id":true}'),
    lambda world: world.make_launch(ADMIN, user='{"id":"1"}'),
    lambda world: world.make_launch(ADMIN, user='{"id":-5}'),
])
async def test_wrong_data_inside_telegram(world, change):
    launch = change(world)
    if isinstance(launch, str) and launch.startswith("query_id"):
        assert launch != world.make_launch(ADMIN)
    assert await world.browser().refused(
        "POST", "telegram", {"launch": launch}
    ) == (401, "wrong_launch")
    assert await world.sql("SELECT * FROM sessions") == []


async def test_only_our_page_signs_in_inside_telegram(world):
    launch = world.make_launch(ADMIN)
    for headers in ({"origin": "https://evil.example"}, {"origin": "null"}):
        assert await sign_in_inside(
            world, ADMIN, 403, launch, **headers
        ) == "wrong_origin"
    assert await sign_in_inside(world, ADMIN, 413, "x" * 5000) == "too_big"
    world.web.limits["VISIT"] = world.web.attempts["VISIT", "1.2.3.4"] + 1
    await sign_in_inside(world, ADMIN)
    assert await sign_in_inside(world, ADMIN, 429) == "too_often"
    # Another address does not help the same person
    world.web.limits = {"FRESH": 1}
    assert await sign_in_inside(world, OTHER)
    assert await sign_in_inside(world, OTHER, 429) == "too_often"


async def test_old_data_does_not_make_a_new_sign_in(world):
    # Not NOW: the file can be loaded long before this test begins
    now = int(datetime.now(UTC).timestamp())
    launch = world.make_launch(ADMIN, auth_date=str(now - 590))
    for _ in range(2):
        session = await sign_in_inside(world, ADMIN, launch=launch)
    header = {"authorization": f"Bearer {session}"}
    browser = world.browser()
    me = await browser.call("GET", "me", **header)
    assert me["can_change_bots"] is True
    await world.sql("UPDATE sessions SET created_at = created_at - 11")
    me = await browser.call("GET", "me", **header)
    assert me["can_change_bots"] is False
    # Data from a clock that is a bit ahead is not "fresh" for longer
    session = await sign_in_inside(
        world, ADMIN, launch=world.make_launch(ADMIN, auth_date=str(now + 25))
    )
    [row] = await world.sql("SELECT max(created_at) AS last FROM sessions")
    assert row["last"] <= int(datetime.now(UTC).timestamp())


async def test_the_page_inside_telegram_does_not_use_the_cookie(world):
    browser = await world.sign_in(OTHER)
    for value in ("", "Bearer", "Bearer ", "Bearer x", "x"):
        answer = await browser.call(
            "GET", "me", status=401, authorization=value
        )
        assert answer == {"error": "signed_out"}, value
    session = await sign_in_inside(world, ADMIN)
    header = {"authorization": f"Bearer {session}"}
    assert (await browser.call("GET", "me", **header))["id"] == ADMIN.id
    await browser.call("DELETE", "session", **header)
    assert (await browser.get("me"))["id"] == OTHER.id


async def test_menu_button_and_the_clock(world):
    await world.connect(OWNER)
    # A bot of another person keeps its own button
    assert not world.telegram.of("SetChatMenuButton")
    starts = world.web.timer_starts
    world.telegram.errors["SetChatMenuButton"] = TelegramBadRequest
    response = await world.browser().ask("GET", "/connect")
    assert response.status == 200
    [method] = world.telegram.of("SetChatMenuButton", MAIN)
    assert method.chat_id is None
    assert method.menu_button.text == "Dashboard"
    assert method.menu_button.web_app.url == ADDRESS
    assert world.web.timer_starts == starts + 1
    # Telegram does not answer now, then the clock connects the bot later
    world.house.connected.clear()
    world.telegram.errors["SetWebhook"] = TelegramBadRequest
    response = await world.browser().ask("GET", "/connect")
    assert response.status == 502
    assert world.web.timer_starts == starts + 2
    starts += 1
    del world.telegram.errors["SetWebhook"]
    world.house.connected.clear()
    world.web.is_timer_broken = True
    response = await world.browser().ask("GET", "/connect")
    assert response.status == 502 and "timer" in response.body
    world.web.is_timer_broken = False
    owner = await world.sign_in(ADMIN)
    await owner.get("overview")
    assert world.web.timer_starts == starts + 2


async def test_another_site_can_not_send_changes(world):
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    for origin in ("https://evil.example", "null", "", f"{ADDRESS}.evil.example"):
        for method, path in (
            ("PATCH", GROUP), ("DELETE", "session"), ("POST", "bots"),
        ):
            answer = await browser.call(
                method, path, {"language": "uk"}, 403, origin=origin
            )
            assert answer == {"error": "wrong_origin"}
    assert (await browser.get(GROUP))["settings"] == SETTINGS


def listen_to_sessions(world, monkeypatch):
    """Get a list of questions to the database about sessions."""
    questions = []
    run = world.house.database.run

    async def listen(sql, *values):
        if "FROM sessions" in sql:
            questions.append(sql)
        return await run(sql, *values)

    monkeypatch.setattr(world.house.database, "run", listen)
    return questions


@pytest.mark.parametrize("header", ["cookie", "authorization"])
async def test_invented_sessions_do_not_reach_the_database(
    world, monkeypatch, header
):
    """The database is needed to guard groups, a flood must not use it up."""
    start = {"cookie": "__Host-session=", "authorization": "Bearer "}[header]
    real = (await world.sign_in(ADMIN)).cookies["__Host-session"]
    name, _, proof = real.rpartition(".")
    other = name.replace(f"{ADMIN.id}.", f"{OTHER.id}.", 1)
    stranger = world.browser()
    questions = listen_to_sessions(world, monkeypatch)
    for session in (
        "x", ".", "..", "x.y.z", "é", name, f"{name}.", f".{proof}", proof,
        f"{name}x.{proof}", f"{name}.{proof}x", f"{name}.{proof}.{proof}",
        f"{name}.{proof[:-1]}", f"{name}.{proof.swapcase()}",
        f"{other}.{proof}",
    ):
        answer = await stranger.call(
            "GET", "me", status=401, **{header: start + session}
        )
        assert answer == {"error": "signed_out"}
    assert questions == []
    # Else a stranger could stop a person
    assert "API" not in {limit for limit, _ in world.web.attempts}
    await stranger.call("GET", "me", **{header: start + real})
    assert len(questions) == 1


async def test_session_can_not_flood_the_database(world, monkeypatch):
    browser = await world.sign_in(ADMIN)
    world.web.limits = {"API": 3}
    questions = listen_to_sessions(world, monkeypatch)
    for _ in range(3):
        await browser.get("me")
    for _ in range(9):
        assert await browser.refused("GET", "me") == (429, "too_often")
    assert len(questions) == 3


async def test_collected_sessions_can_not_flood_the_database(
    world, monkeypatch
):
    """One that has ended still has its proof, and a person can have many."""
    world.web.limits = {"API": 2}
    questions = listen_to_sessions(world, monkeypatch)
    ends_at = int(time.time()) + 60
    answers = Counter()
    for number in range(1000):
        session = sign_session(world.house, f"{ADMIN.id}.{ends_at}.{number}")
        answers[(await world.browser().ask(
            "GET", "/api/me", authorization=f"Bearer {session}"
        )).status] += 1
    assert answers == {401: 128, 429: 872}
    assert len(questions) == 128
    # Nobody else has to wait
    await (await world.sign_in(OTHER)).get("me")


async def test_more_sessions_do_not_give_more_requests(world):
    browsers = [await world.sign_in(ADMIN) for _ in range(5)]
    world.web.limits = {"API": 4}
    answers = [(await x.ask("GET", "/api/groups")).status for x in browsers]
    assert answers == [200, 200, 200, 200, 429]


async def test_old_session_does_not_reach_the_database(world, monkeypatch):
    """Else one that somebody has collected would be good for a flood forever."""
    now = int(time.time())
    session = (await world.sign_in(ADMIN)).cookies["__Host-session"]
    assert 0 <= int(session.split(".")[1]) - now - 12 * 60 * 60 < 10
    world.web.attempts.clear()
    questions = listen_to_sessions(world, monkeypatch)
    for ends_at, count in ((now - 1, 0), (now, 0), (now + 60, 1)):
        session = sign_session(world.house, f"{ADMIN.id}.{ends_at}.x")
        await world.browser().call(
            "GET", "me", status=401, authorization=f"Bearer {session}"
        )
        assert len(questions) == world.web.attempts.total() == count


async def sign_in_twice(world):
    """Get two sessions of one person that are counted apart, 1 of 64 is not."""
    def get_letter(browser):
        return get_hash(browser.cookies["__Host-session"])[0]

    first, second = [await world.sign_in(ADMIN) for _ in range(2)]
    while get_letter(first) == get_letter(second):
        second = await world.sign_in(ADMIN)
    world.web.attempts.clear()
    return first, second


async def test_ended_session_does_not_stop_its_person(world):
    thief, person = await sign_in_twice(world)
    stolen = dict(thief.cookies)
    await thief.call("DELETE", "session")
    thief.cookies = stolen
    world.web.attempts.clear()
    world.web.limits = {"API": 3}
    answers = [await thief.refused("GET", "me") for _ in range(9)]
    assert answers == [(401, "signed_out")] * 3 + [(429, "too_often")] * 6
    for _ in range(3):
        await person.get("groups")
    assert await person.refused("GET", "groups") == (429, "too_often")


@pytest.mark.parametrize("what", ["session", "sessions"])
async def test_person_can_sign_out_although_a_thief_is_busy(world, what):
    thief, person = await sign_in_twice(world)
    world.web.limits = {"API": 3}
    for _ in range(5):
        await thief.ask("GET", "/api/groups")
    assert await person.refused("GET", "me") == (429, "too_often")
    await person.call("DELETE", what)
    # A minute later
    world.web.attempts.clear()
    assert await person.refused("GET", "me") == (401, "signed_out")
    is_over = (await thief.ask("GET", "/api/me")).status == 401
    assert is_over is (what == "sessions")


async def test_new_sign_in_ends_a_copied_session(world):
    """A copy has the same counter, so the thief can stop the sign-out too."""
    person = await world.sign_in(ADMIN)
    thief = world.browser()
    thief.cookies = dict(person.cookies)
    world.web.limits = {"API": 3}
    for _ in range(5):
        await thief.ask("GET", "/api/me")
    assert await person.refused("DELETE", "sessions") == (429, "too_often")
    # The page offers it
    await person.sign_in()
    # A minute later
    world.web.attempts.clear()
    await person.get("me")
    assert await thief.refused("GET", "me") == (401, "signed_out")


async def test_session_ends_with_the_token_of_the_bot(world):
    """It is signed with the token, so an old copy of the database is not enough."""
    browser = await world.sign_in(ADMIN)
    settings = world.house.settings
    telegram = settings.telegram.model_copy(
        update={"token": SecretStr(make_token(MAIN, "Z"))}
    )
    world.house.settings = settings.model_copy(update={"telegram": telegram})
    assert await browser.refused("GET", "me") == (401, "signed_out")


async def test_requests_are_limited(world):
    world.web.limits = {"API": 2}
    browser = await world.sign_in(ADMIN)
    await browser.get("me")
    await browser.get("me")
    assert await browser.refused("GET", "me") == (429, "too_often")
    await (await world.sign_in(OTHER)).get("me")


async def test_flood_of_public_numbers_does_not_reach_telegram(world):
    """They are remembered, but not while Telegram or the database fails."""
    world.telegram.errors["GetMe"] = TelegramBadRequest
    world.web.limits = {"API": 3}
    answers = Counter()
    for number in range(9):
        browser = world.browser()
        browser.ip = f"1.2.3.{number}"
        answers[(await browser.ask("GET", "/api/public")).status] += 1
    assert answers == {500: 3, 429: 6}
    assert len(world.telegram.of("GetMe")) == 3
    # A minute later
    world.web.attempts.clear()
    world.telegram.errors.clear()
    for _ in range(9):
        assert (await browser.ask("GET", "/api/public")).status == 200
    assert world.web.attempts["API", "public"] == 1


async def test_button_in_messages_opens_a_page_that_exists(world):
    await write_to(world.house, ADMIN.id, "Raid")
    [message] = world.telegram.of("SendMessage")
    [[button]] = message.reply_markup.inline_keyboard
    path, _, page = button.url.removeprefix(ADDRESS).partition("#/")
    assert path == "/"
    script = Path(dashboard.__file__).parent / "pages/app.js"
    pages = re.findall(
        r"(?m)^  \[/\^(.+)\$/, show\w+\],$", script.read_text()
    )
    assert "house" in pages
    assert any(re.fullmatch(x, page) for x in pages)


# ---- groups


async def test_administrator_changes_a_group(world):
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    empty = {"joined": 0, "confirmed": 0, "left": 0, "removed": 0}
    assert await browser.get("groups?from=0") == {
        "groups": [{
            "bot_id": MAIN,
            "chat_id": CHAT.id,
            "title": "Group",
            "bot": "test_bot",
            "is_ready": True,
            "today": empty,
            "month": empty,
        }],
        "next": None,
    }
    group = await browser.get(f"{GROUP}?days=7")
    assert group["settings"] == SETTINGS
    assert (group["is_ready"], group["can_change"]) == (True, True)
    assert [x["name"] for x in group["events"]] == ["rights_on", "group_added"]
    assert group["days"] == []

    changes = {"remove_user_after": 9, "timeout_action": "ban"}
    answer = await browser.call("PATCH", GROUP, changes)
    assert answer == {"settings": {**SETTINGS, **changes}}
    group = await world.house.main.groups.get(CHAT.id)
    assert (group.remove_user_after, group.timeout_action) == (9, "ban")

    for wrong in (
        {},
        [],
        {"remove_user_after": 0},
        {"remove_user_after": "9"},
        {"remove_user_after": True},
        {"language": "ru"},
        {"language": "uk", "title": "x"},
        {"language": None},
    ):
        assert await browser.refused("PATCH", GROUP, wrong) == (
            400, "wrong_request",
        ), wrong
    big = {"language": "uk" * 5000}
    assert await browser.refused("PATCH", GROUP, big) == (413, "too_big")


async def test_rights_are_checked_every_time(world):
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    stranger = await world.sign_in(OTHER)
    unknown = f"groups/{MAIN}/-100777"
    # A group of others looks like the one that does not exist
    for path in (GROUP, unknown, f"groups/5/{CHAT.id}", "groups/x/y"):
        for method, body in (("GET", None), ("PATCH", {"language": "uk"})):
            assert await stranger.refused(method, path, body) == (
                404, "not_found",
            )
    assert (await stranger.get("groups"))["groups"] == []
    assert (await stranger.get("feed"))["events"] == []

    # Telegram has not told that the rights are gone
    key = (CHAT.id, ADMIN.id)
    for rights in (admin(can_ban=False), member(ADMIN)):
        world.telegram.members[key] = rights
        assert await browser.refused("GET", GROUP) == (404, "not_found")
        assert await browser.refused("PATCH", GROUP, {"language": "uk"}) == (
            404, "not_found",
        )
        assert (await browser.get("groups"))["groups"] == []
        assert (await browser.get("feed"))["events"] == []
    # An owner of the service sees numbers, but not groups of others
    assert (await browser.get("me"))["is_owner"] is True


@pytest.fixture
def lists(world, monkeypatch):
    """What the two lists show, and time that passes only for them."""
    real, passed = time.time, 0

    def later(seconds):
        nonlocal passed
        passed += seconds

    async def look(browser):
        groups = (await browser.get("groups"))["groups"]
        events = (await browser.get("feed"))["events"]
        assert bool(events) == bool(groups)
        return [x["is_ready"] for x in groups]

    def count():
        return len(world.telegram.of("GetChatMember"))

    clock = SimpleNamespace(time=lambda: real() + passed)
    monkeypatch.setattr("doorty.additions.dashboard.rights.time", clock)
    [page] = [
        x for x in world.house.additions if isinstance(x, dashboard.Dashboard)
    ]
    return SimpleNamespace(
        look=look, later=later, count=count, clock=clock, rights=page.rights
    )


def answer_slowly(world, before):
    """Let every question about rights wait for something."""
    answer = world.telegram.make_request

    async def make_request(bot, method, timeout=None):
        if type(method).__name__ == "GetChatMember":
            await before()
        return await answer(bot, method, timeout)

    world.telegram.make_request = make_request


def hold_answers(world):
    """Let every question about rights wait for its own event."""
    questions = asyncio.Queue()

    def wait():
        can_answer = asyncio.Event()
        questions.put_nowait(can_answer)
        return can_answer.wait()

    answer_slowly(world, wait)
    return questions


async def test_lists_ask_telegram_once_a_minute(world, lists):
    await world.add_bot()
    browser = await world.sign_in(ADMIN)

    async def wait():
        lists.later(5)

    # The minute starts with the question, not with the answer
    answer_slowly(world, wait)
    for _ in range(3):
        assert await lists.look(browser) == [True]
    # About the person and about the bot, so 10 seconds have passed
    assert lists.count() == 2
    lists.later(49)
    assert await lists.look(browser) == [True]
    assert lists.count() == 2
    lists.later(2)
    assert await lists.look(browser) == [True]
    assert lists.count() == 4


async def test_lists_know_what_the_bot_has_heard(world, lists):
    """An older answer does not hide a change of its rights."""
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    me = t.User(id=MAIN, is_bot=True, first_name="Bot")
    can, can_not = admin(me), admin(me, can_ban=False)

    async def change(old, new):
        world.telegram.members[CHAT.id, MAIN] = new
        await world.change(old, new, ADMIN, me=True)

    assert await lists.look(browser) == [True]
    await world.remove_bot()
    await world.add_bot(can_ban=False)
    assert await lists.look(browser) == [False]
    await change(can_not, can)
    assert await lists.look(browser) == [True]
    await change(can, can_not)
    assert await lists.look(browser) == [False]

    # Some time later the list is faster than the message for the bot
    await world.house.database.run("UPDATE group_state SET reminded_at = 1")
    world.telegram.members[CHAT.id, MAIN] = can
    assert await lists.look(browser) == [True]
    await change(can_not, can)
    await change(can, can_not)
    assert await lists.look(browser) == [False]


async def test_former_administrator_sees_only_an_old_list(world, lists):
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    assert await lists.look(browser) == [True]
    # Telegram has not told that the rights are gone
    world.telegram.members[CHAT.id, ADMIN.id] = member(ADMIN)
    for method, body in (("GET", None), ("PATCH", {"language": "uk"})):
        assert await browser.refused(method, GROUP, body) == (404, "not_found")
    assert await lists.look(browser) == [True]
    lists.later(61)
    assert await lists.look(browser) == []
    # What the lists remember is not used for the group itself
    world.telegram.members[CHAT.id, ADMIN.id] = admin()
    assert (await browser.get(GROUP))["can_change"] is True
    assert await lists.look(browser) == []
    lists.later(61)
    assert await lists.look(browser) == [True]


async def test_rights_that_the_bot_has_not_heard_about(world, lists):
    await world.add_bot(can_ban=False)
    browser = await world.sign_in(ADMIN)
    assert await lists.look(browser) == [False]
    assert (await browser.get(GROUP))["is_ready"] is False
    me = t.User(id=MAIN, is_bot=True, first_name="Bot")
    world.telegram.members[CHAT.id, MAIN] = admin(me)
    # The group itself does not remember anything
    assert (await browser.get(GROUP))["is_ready"] is True
    count = lists.count()
    lists.later(55)
    assert await lists.look(browser) == [False]
    assert lists.count() == count
    lists.later(6)
    assert await lists.look(browser) == [True]
    assert lists.count() == count + 2


async def test_many_lists_at_once_ask_telegram_once(world, lists):
    people = [ADMIN, OTHER]
    chats = [CHAT.model_copy(update={"id": -1000 - i}) for i in range(4)]
    for chat in chats:
        await world.add_bot(chat=chat, people=people)
    # Telegram has not told that this person has no rights any more
    for chat in chats:
        world.telegram.members[chat.id, OTHER.id] = member(OTHER)
    browsers = [await world.sign_in(x) for x in people]
    answer_slowly(world, lambda: asyncio.sleep(0.01))
    answers = await asyncio.gather(*(
        browser.get(path)
        for _ in range(20)
        for browser in browsers
        for path in ("groups", "feed")
    ))
    assert [len(x["groups"]) for x in answers[::2]] == [4, 0] * 20
    assert [len(x["events"]) for x in answers[1::2]] == [8, 0] * 20
    questions = Counter(
        (x.chat_id, x.user_id) for x in world.telegram.of("GetChatMember")
    )
    # Two people can ask about the bot at the same time
    assert len(questions) == 4 * 3
    assert {v for (_, x), v in questions.items() if x != MAIN} == {1}
    assert lists.rights.asked == {}


async def test_lists_after_a_visitor_who_leaves(world, lists):
    """The next one takes the answers and does not ask again."""
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    is_asked, can_answer, questions = asyncio.Event(), asyncio.Event(), []

    def wait():
        questions.append(1)
        is_asked.set()
        return can_answer.wait()

    answer_slowly(world, wait)
    visitor = asyncio.create_task(browser.ask("GET", "/api/groups"))
    await is_asked.wait()
    visitor.cancel()
    look = asyncio.create_task(lists.look(browser))
    await asyncio.wait([look], timeout=0.05)
    assert visitor.cancelled() and not look.done()
    can_answer.set()
    assert await look == [True]
    # About the person and about the bot
    assert len(questions) == 2


async def test_lists_do_not_wait_for_ever(world, lists, monkeypatch):
    """Cloudflare can stop a request in the middle."""
    await world.add_bot(people=[ADMIN, OTHER])
    browser, other = [await world.sign_in(x) for x in (ADMIN, OTHER)]
    is_asked, is_over, pauses = asyncio.Event(), asyncio.Event(), []

    def stop():
        is_asked.set()
        return is_over.wait()

    async def sleep(pause):
        pauses.append(pause)
        lists.later(pause)
        await asyncio.sleep(0)

    monkeypatch.setattr(
        "doorty.additions.dashboard.rights.asyncio",
        SimpleNamespace(sleep=sleep, gather=asyncio.gather),
    )
    answer = world.telegram.make_request
    answer_slowly(world, stop)
    stopped = asyncio.create_task(browser.get("groups"))
    await is_asked.wait()
    world.telegram.make_request = answer
    # Another person does not wait for it
    assert await asyncio.wait_for(lists.look(other), 5) == [True]
    assert pauses == []
    assert await asyncio.wait_for(lists.look(browser), 5) == [True]
    # Each look costs time of the processor, and Telegram is mostly fast
    assert 20 <= sum(pauses) <= 21
    assert pauses[0] < 0.1
    assert len(pauses) < 30
    is_over.set()
    await stopped


async def test_lists_after_an_answer_that_is_too_late(world, lists):
    """The next one asks already, so all others still wait."""
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    questions, looks = hold_answers(world), []
    for _ in range(2):
        look = asyncio.create_task(browser.get("groups"))
        # About the person and about the bot
        looks.append((look, [await questions.get() for _ in range(2)]))
        lists.later(21)
    for (look, answers), asked in zip(looks, (2, 0), strict=True):
        for can_answer in answers:
            can_answer.set()
        await look
        assert len(lists.rights.asked) == asked


async def test_lists_do_not_wait_one_after_another(world, lists):
    """Else the page gives up while Telegram is slow."""
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    questions = hold_answers(world)
    feed = asyncio.create_task(browser.get("feed"))
    about_person = await questions.get()
    groups = asyncio.create_task(browser.get("groups"))
    about_bot = await asyncio.wait_for(questions.get(), 5)
    world.telegram.errors["GetChatMember"] = TelegramNetworkError
    about_person.set()
    assert (await feed)["events"] == []
    # That is too old now, but it has come while the second one was waiting
    lists.later(16)
    about_bot.set()
    assert (await asyncio.wait_for(groups, 5))["groups"] == []
    assert lists.count() == 2


@pytest.mark.parametrize(
    "error", [None, TelegramNetworkError, partial(TelegramRetryAfter, retry_after=99)]
)
async def test_lists_keep_the_newer_answer(world, lists, error):
    """Another person has asked about the bot before, and hears it later."""
    await world.add_bot(people=[ADMIN, OTHER])
    browser, other = [await world.sign_in(x) for x in (ADMIN, OTHER)]
    questions = hold_answers(world)
    slow = asyncio.create_task(browser.get("groups"))
    old = [await questions.get() for _ in range(2)]
    lists.later(5)
    look = asyncio.create_task(lists.look(other))
    for _ in range(2):
        (await questions.get()).set()
    assert await look == [True]
    # Telegram refuses, or it says what was true before
    if error:
        world.telegram.errors["GetChatMember"] = error
    else:
        me = t.User(id=MAIN, is_bot=True, first_name="Bot")
        world.telegram.members[CHAT.id, MAIN] = admin(me, can_ban=False)
    for can_answer in old:
        can_answer.set()
    await slow
    lists.later(20)
    assert await lists.look(other) == [True]
    assert lists.count() == 4


async def test_lists_while_telegram_does_not_answer(world, lists):
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    assert await lists.look(browser) == [True]
    lists.later(61)
    world.telegram.errors["GetChatMember"] = TelegramNetworkError
    assert await asyncio.wait_for(lists.look(browser), 5) == []
    world.telegram.errors.clear()
    lists.later(14)
    assert await lists.look(browser) == []
    lists.later(2)

    async def fail(bot, method, timeout=None):
        if getattr(method, "user_id", None) == MAIN:
            raise TelegramNetworkError(method=method, message="simulated")
        return await answer(bot, method, timeout)

    answer, world.telegram.make_request = world.telegram.make_request, fail
    # The person is an administrator, and nobody knows about the bot
    assert await lists.look(browser) == [None]


@pytest.mark.parametrize(("asked", "used"), [(3, 15), (40, 40), (999, 60)])
async def test_lists_after_too_many_requests(world, lists, asked, used):
    """Telegram says how long it does not want to be asked."""
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    world.telegram.errors["GetChatMember"] = partial(
        TelegramRetryAfter, retry_after=asked
    )
    assert await lists.look(browser) == []
    count = lists.count()
    lists.later(used - 1)
    assert await lists.look(browser) == []
    assert lists.count() == count
    world.telegram.errors.clear()
    lists.later(2)
    assert await lists.look(browser) == [True]


LONG = partial(TelegramRetryAfter, retry_after=99)


@pytest.mark.parametrize(("errors", "pause"), [
    ((LONG, None), 45),
    ((LONG, TelegramNetworkError), 20),
    ((TelegramNetworkError, LONG), 20),
])
async def test_lists_after_errors_of_two_people(world, lists, errors, pause):
    """Both ask about the bot at the same moment."""
    await world.add_bot(people=[ADMIN, OTHER])
    browsers = [await world.sign_in(x) for x in (ADMIN, OTHER)]
    questions, looks = hold_answers(world), []
    for browser in browsers:
        look = asyncio.create_task(browser.get("groups"))
        looks.append((look, [await questions.get() for _ in range(2)]))
    lists.later(16)
    ready = []
    for error, (look, answers) in zip(errors, looks, strict=True):
        world.telegram.errors = {"GetChatMember": error} if error else {}
        for can_answer in answers:
            can_answer.set()
        ready += [x["is_ready"] for x in (await look)["groups"]]
    # A long error does not hide an answer that comes after it
    assert ready == [True] * (None in errors)
    # The answer about the bot is over, or the short error. The long one is
    # not, so Telegram is asked only about the person
    world.telegram.errors = {}
    lists.later(pause)
    browser = browsers[1 - errors.index(LONG)]
    look = asyncio.create_task(browser.get("groups"))
    (await questions.get()).set()
    [group] = (await asyncio.wait_for(look, 5))["groups"]
    assert group["is_ready"] is None
    assert lists.count() == 5


async def test_lists_keep_an_answer_for_a_slow_request(world, lists):
    """Its minute ends meanwhile, and Telegram refuses somebody else."""
    await world.add_bot(people=[ADMIN, OTHER])
    browser, other = [await world.sign_in(x) for x in (ADMIN, OTHER)]
    assert await lists.look(other) == [True]
    lists.later(59)
    questions = hold_answers(world)
    look = asyncio.create_task(browser.get("groups"))
    about_person = await questions.get()
    lists.later(2)
    world.telegram.errors["GetChatMember"] = TelegramNetworkError
    refused = asyncio.create_task(other.get("groups"))
    for _ in range(2):
        (await questions.get()).set()
    assert (await refused)["groups"] == []
    world.telegram.errors.clear()
    about_person.set()
    [group] = (await asyncio.wait_for(look, 5))["groups"]
    assert group["is_ready"] is True


async def test_lists_show_a_group_as_soon_as_the_bot_is_ready(world, lists):
    """Before, Telegram can refuse to say something about people."""
    await world.add_bot(can_ban=False)
    browser = await world.sign_in(ADMIN)
    world.telegram.errors["GetChatMember"] = partial(
        TelegramRetryAfter, retry_after=60
    )
    assert await lists.look(browser) == []
    world.telegram.errors.clear()
    me = t.User(id=MAIN, is_bot=True, first_name="Bot")
    world.telegram.members[CHAT.id, MAIN] = admin(me)
    await world.change(admin(me, can_ban=False), admin(me), ADMIN, me=True)
    assert await lists.look(browser) == [True]


async def test_lists_while_telegram_is_very_slow(world, lists):
    """An answer can be too old before the next one comes, or at once."""
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    await browser.get("feed")
    lists.later(55)

    async def wait():
        lists.later(61)

    answer_slowly(world, wait)
    # About the bot. The answer about the person was good enough at the start
    [group] = (await asyncio.wait_for(browser.get("groups"), 5))["groups"]
    assert group["is_ready"] is True
    assert lists.count() == 2


async def test_lists_share_a_slow_error(world, lists):
    """If it was too old at once, each one who waits would ask again."""
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    world.telegram.errors["GetChatMember"] = TelegramNetworkError

    async def wait():
        lists.later(8)
        await asyncio.sleep(0)

    answer_slowly(world, wait)
    answers = await asyncio.gather(*(browser.get("groups") for _ in range(5)))
    assert [x["groups"] for x in answers] == [[]] * 5
    # About the person and about the bot
    assert lists.count() == 2


async def test_old_answers_are_thrown_away(world, lists):
    browser = await world.sign_in(ADMIN)

    async def look(added=None):
        if added:
            await world.add_bot(chat=CHAT.model_copy(update={"id": added}))
        await browser.get("groups")
        return {x[1] for x in lists.rights.answers}

    assert await look(-1000) == {-1000}
    await world.remove_bot(chat=CHAT.model_copy(update={"id": -1000}))
    lists.later(70)
    # Who has begun 10 seconds ago can still use it
    assert await look(-1001) == {-1000, -1001}
    lists.later(55)
    # Not each time, with many people it takes long
    assert await look(-1002) == {-1000, -1001, -1002}
    lists.later(10)
    # Cloudflare has stopped somebody who asked, and somebody else asks now
    now = lists.clock.time()
    lists.rights.asked = {"stopped": now - 61, "new": now - 1}
    lists.rights.errors = {"old": now - 61, "new": now - 1}
    assert await look() == {-1001, -1002}
    assert list(lists.rights.asked) == ["new"]
    assert list(lists.rights.errors) == ["new"]


async def test_telegram_does_not_answer(world):
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    world.telegram.errors["GetChatMember"] = TelegramNetworkError
    assert await browser.refused("GET", GROUP) == (502, "telegram")
    world.telegram.errors["GetChatMember"] = TelegramBadRequest
    assert await browser.refused("GET", GROUP) == (404, "not_found")


async def test_bot_without_rights(world):
    """The page waits for the group, and then for the rights."""
    world.telegram.errors["GetChatAdministrators"] = TelegramBadRequest
    await world.add_bot(can_ban=False)
    browser = await world.sign_in(ADMIN)
    [group] = (await browser.get("groups"))["groups"]
    assert group["is_ready"] is False
    world.telegram.errors.clear()

    me = t.User(id=MAIN, is_bot=True, first_name="Bot")
    world.telegram.members[CHAT.id, MAIN] = admin(me)
    world.telegram.members[CHAT.id, OTHER.id] = admin(OTHER)
    await world.change(admin(me, can_ban=False), admin(me), ADMIN, me=True)
    group = await browser.get(GROUP)
    assert group["is_ready"] is True
    names = [x["name"] for x in group["events"]]
    assert names == ["rights_on", "rights_off", "group_added"]
    # The other administrator sees it too
    [group] = (await (await world.sign_in(OTHER)).get("groups"))["groups"]
    assert group["chat_id"] == CHAT.id


async def test_long_lists_have_parts(world):
    browser = await world.sign_in(ADMIN)
    # Old news of a group, more than the page reads
    await world.sql(
        "INSERT INTO events (time, bot_id, chat_id, name) "
        "SELECT 1, ?, -1000, 'joined' FROM json_each(?)",
        MAIN, json.dumps([0] * 100),
    )
    for i in range(23):
        chat = CHAT.model_copy(update={"id": -1000 - i, "title": f"{i:02}"})
        await world.add_bot(chat=chat)
    first = await browser.get("groups")
    second = await browser.get(f"groups?from={first['next']}")
    assert second["next"] is None
    titles = [x["title"] for x in first["groups"] + second["groups"]]
    assert titles == [f"{i:02}" for i in range(23)]
    # News only of the 20 groups where something has happened last
    events = (await browser.get("feed"))["events"]
    assert {x["chat_id"] for x in events} == {-1000 - i for i in range(3, 23)}
    for wrong in ("-1", "x", "1e3", "9" * 20):
        assert await browser.refused("GET", f"groups?from={wrong}") == (
            400, "wrong_request",
        )


async def test_administrators_change(world):
    await world.add_bot()
    browser = await world.sign_in(OTHER)

    async def promote(old, new):
        world.telegram.members[CHAT.id, OTHER.id] = new
        await world.change(old, new, ADMIN)

    async def count():
        return len((await browser.get("groups"))["groups"])

    await promote(member(OTHER), admin(OTHER))
    assert await count() == 1
    await promote(admin(OTHER), member(OTHER))
    assert await count() == 0
    assert len(await world.sql("SELECT * FROM group_admins")) == 1
    # A person who was an administrator before the dashboard
    world.telegram.members[CHAT.id, OTHER.id] = admin(OTHER)
    await world.write("/settings", OTHER)
    assert await count() == 1


async def test_a_group_moves_and_is_forgotten(world):
    await world.add_bot()
    await world.join()
    browser = await world.sign_in(ADMIN)
    await browser.call("PATCH", GROUP, {"language": "uk"})
    new = CHAT.model_copy(update={"id": -100555})
    world.telegram.members[new.id, ADMIN.id] = admin()
    await world.send(message=t.Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=CHAT,
        from_user=ADMIN,
        migrate_to_chat_id=new.id,
    ))
    assert await browser.refused("GET", GROUP) == (404, "not_found")
    group = await browser.get(f"groups/{MAIN}/{new.id}")
    assert group["settings"]["language"] == "uk"
    assert group["days"][0]["joined"] == 1
    assert "joined" in [x["name"] for x in group["events"]]

    await world.remove_bot(chat=new)
    for table in ("groups", "group_admins", "group_state", "group_stats"):
        assert await world.sql(f"SELECT * FROM {table}") == [], table
    assert [x["name"] for x in await world.sql("SELECT * FROM events")] == [
        "group_removed",
    ]


# ---- addresses


async def test_addresses(world):
    browser = await world.sign_in(ADMIN)
    for method, path in (
        ("GET", "/api"),
        ("GET", "/nothing"),
        ("GET", "/doorty"),
        ("POST", "/login"),
        ("GET", "/api/"),
        ("GET", "/api/groups/"),
        ("GET", "/api/me/x"),
        ("PUT", "/api/me"),
        ("GET", "/api/overview/x"),
        ("DELETE", f"/api/{GROUP}"),
        ("POST", "/connect"),
    ):
        response = await browser.ask(method, path)
        assert response.status == 404, path
    for wrong in ("1", "x", "365", ""):
        path = f"overview?days={wrong}"
        if wrong:
            assert await browser.refused("GET", path) == (400, "wrong_request")


async def test_errors_tell_nothing(world, monkeypatch):
    browser = await world.sign_in(ADMIN)

    async def fail(*args):
        raise RuntimeError("123456789:secret")

    monkeypatch.setattr(world.house.database, "run", fail)
    response = await browser.ask("GET", "/api/me")
    assert (response.status, response.body) == (500, '{"error":"failed"}')


async def test_connect_uses_the_main_address(world):
    response = await world.browser().ask(
        "GET", "https://doorty-public.example.workers.dev/connect"
    )
    assert response.status == 200
    assert world.telegram.webhooks[MAIN].url == f"{ADDRESS}/doorty/webhook"


@pytest.mark.parametrize("is_at_once", [True, False])
@pytest.mark.parametrize(("status", "text"), [
    (200, "is connected"), (502, "is not connected"),
])
async def test_flood_of_connect_does_not_reach_telegram(
    world, monkeypatch, status, text, is_at_once
):
    """It can come from more addresses than a limit can count."""
    if status == 502:
        world.telegram.errors["SetWebhook"] = TelegramBadRequest
    starts = world.web.timer_starts

    async def visit(number):
        browser = world.browser()
        browser.ip = f"2001:db8:0:{number:x}::1"
        return await browser.ask("GET", "/connect")

    async def set_up_slowly(*args):
        await asyncio.sleep(0.01)
        await set_up(*args)

    if is_at_once:
        monkeypatch.setattr("doorty.web.set_up", set_up_slowly)
        answers = await asyncio.gather(*(visit(x) for x in range(30)))
        assert [x.status for x in answers] == [status, *[429] * 29]
        assert all("is being connected" in x.body for x in answers[1:])
    answers = [await visit(x) for x in range(30, 60)]
    assert {x.status for x in answers} == {status}
    assert all(text in x.body for x in answers)
    assert len(world.telegram.of("SetWebhook")) == 1
    assert world.web.timer_starts == starts + 1
    # A minute later
    until, response = world.house.connected[ADDRESS]
    assert 50 < until - time.time() <= 60
    world.house.connected[ADDRESS] = until - 60, response
    world.telegram.errors.clear()
    assert (await visit(1)).status == 200
    assert len(world.telegram.of("SetWebhook")) == 2


async def test_visitor_who_leaves_does_not_stop_the_work(world, monkeypatch):
    """Else a stranger could keep the owner out, once a minute is enough."""
    is_asked, can_answer = asyncio.Event(), asyncio.Event()

    async def set_up_slowly(*args):
        is_asked.set()
        await can_answer.wait()
        await set_up(*args)

    monkeypatch.setattr("doorty.web.set_up", set_up_slowly)
    stranger = asyncio.create_task(world.browser().ask("GET", "/connect"))
    await is_asked.wait()
    stranger.cancel()
    assert (await world.browser().ask("GET", "/connect")).status == 429
    can_answer.set()
    await asyncio.sleep(0.05)
    assert stranger.cancelled()
    assert (await world.browser().ask("GET", "/connect")).status == 200
    assert len(world.telegram.of("SetWebhook")) == 1


async def test_second_address_is_connected_at_once(world):
    world.house.additions = ()
    for name in ("a", "b", "a"):
        url = f"https://{name}.example.com/connect"
        assert (await world.browser().ask("GET", url)).status == 200
    assert [x.url for x in world.telegram.of("SetWebhook")] == [
        "https://a.example.com/doorty/webhook",
        "https://b.example.com/doorty/webhook",
    ]


async def test_updates_need_the_secret(world):
    browser = world.browser()
    secret = world.telegram.secrets[MAIN]
    for path, value in (
        ("/doorty/webhook", "x"),
        ("/doorty/webhook", ""),
        ("/doorty/webhook/5", secret),
        ("/doorty/webhook/x", secret),
        # The main bot has only one address
        (f"/doorty/webhook/{MAIN}", secret),
        ("/doorty/webhook/", "x"),
    ):
        response = await browser.ask(
            "POST", path, {}, **{"x-telegram-bot-api-secret-token": value}
        )
        assert response.status == 401, path


async def test_the_main_bot_connects_itself(world):
    connected = world.telegram.webhooks[MAIN]

    async def is_connected():
        world.telegram.log.clear()
        await world.timer("dashboard.connection")
        assert len(world.telegram.of("GetWebhookInfo")) == 1
        return bool(world.telegram.of("SetWebhook"))

    assert not await is_connected()
    for changes, is_needed in (
        ({"url": ""}, True),
        ({"url": "https://other.example"}, True),
        ({"allowed_updates": ["message"]}, True),
        ({"last_error_message": "Wrong response: 401 Unauthorized",
          "last_error_date": datetime.now(UTC)}, True),
        ({"last_error_message": "Wrong response: 401 Unauthorized",
          "last_error_date": datetime.now(UTC) - timedelta(days=2)}, False),
        ({"last_error_message": "Wrong response: 500",
          "last_error_date": datetime.now(UTC)}, False),
    ):
        world.telegram.webhooks[MAIN] = connected.model_copy(update=changes)
        assert await is_connected() is is_needed, changes


async def test_messages_have_a_link(world):
    await world.add_bot()
    await world.write("/settings")
    private = t.Chat(id=ADMIN.id, type="private")
    await world.press(ADMIN, private, data="trial")
    for name in ("SendMessage", "EditMessageText"):
        message = world.telegram.of(name)[-1]
        links = [
            (button.text, button.url)
            for [button, *_] in message.reply_markup.inline_keyboard
        ]
        assert ("Open dashboard", ADDRESS) in links


# ---- groups that were there before the dashboard


@pytest.fixture
async def old_group(world):
    await world.sql(
        "INSERT INTO groups (bot_id, chat_id, title, language) "
        "VALUES (?, ?, 'Old', 'uk')", MAIN, CHAT.id
    )
    me = t.User(id=MAIN, is_bot=True, first_name="Bot")
    world.telegram.members[CHAT.id, MAIN] = admin(me)
    world.telegram.members[CHAT.id, OWNER.id] = admin(OWNER)


async def test_old_groups_appear(world, old_group):
    browser = await world.sign_in(OWNER)
    assert (await browser.get("groups"))["groups"] == []
    # Other jobs do not ask about groups
    await world.timer("dashboard.connection", "dashboard.cleaning")
    assert not world.telegram.of("GetChatAdministrators")
    assert await world.timer("dashboard.groups") == []
    [group] = (await browser.get("groups"))["groups"]
    assert (group["title"], group["is_ready"]) == ("Old", True)
    world.telegram.log.clear()
    await world.timer("dashboard.groups")
    assert not world.telegram.of("GetChatAdministrators")


@pytest.mark.parametrize(
    ("error", "states"),
    [(TelegramNetworkError, []), (TelegramForbiddenError, [0])],
)
async def test_old_group_after_an_error(world, old_group, error, states):
    """It is asked again only if the error can pass by itself."""
    world.telegram.errors["GetChatAdministrators"] = error
    unfinished = await world.timer("dashboard.groups")
    rows = await world.sql("SELECT is_ready FROM group_state")
    assert [x["is_ready"] for x in rows] == states
    # Then the job starts again soon, and not in an hour
    assert unfinished == ([] if states else ["dashboard.groups"])


async def test_old_group_after_an_error_of_the_database(
    world, old_group, monkeypatch
):
    async def fail(*args):
        raise RuntimeError("D1")

    monkeypatch.setattr(world.house, "find_door", fail)
    assert await world.timer("dashboard.groups") == ["dashboard.groups"]
    assert await world.sql("SELECT is_ready FROM group_state") == []
    monkeypatch.undo()


@pytest.mark.parametrize(
    ("bot_id", "asked"),
    # Nobody can ask about groups of a bot that is not here any more. They stay
    # in the list, so the job must not start again and again because of them
    [(MAIN, [10, 12]), (555000, [0, 0])],
)
async def test_many_old_groups(world, bot_id, asked):
    for i in range(12):
        await world.sql(
            "INSERT INTO groups (bot_id, chat_id, title) VALUES (?, ?, '')",
            bot_id, -1000 - i,
        )
    unfinished = await world.timer("dashboard.groups")
    assert unfinished == (["dashboard.groups"] if asked[0] else [])
    assert len(world.telegram.of("GetChatAdministrators")) == asked[0]
    assert await world.timer("dashboard.groups") == []
    assert len(world.telegram.of("GetChatAdministrators")) == asked[1]
