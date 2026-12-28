"""The dashboard: who can sign in, and what they can see and change."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from aiogram import types as t
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
)
from aiogram.utils.web_app import check_webapp_signature
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
)
from cryptography.hazmat.primitives.hashes import SHA256

from .conftest import ADMIN, CHAT, OTHER, admin, member
from .public import (
    ADDRESS,
    ISSUER,
    MAIN,
    OWNER,
    get_claims,
    make_launch,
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
    await world.timer()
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
    launch = world.make_launch(ADMIN, auth_date=str(NOW - 590))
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
        world, ADMIN, launch=world.make_launch(ADMIN, auth_date=str(NOW + 25))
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
    world.telegram.errors["SetWebhook"] = TelegramBadRequest
    response = await world.browser().ask("GET", "/connect")
    assert response.status == 502
    assert world.web.timer_starts == starts + 2
    starts += 1
    del world.telegram.errors["SetWebhook"]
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


async def test_requests_are_limited(world):
    world.web.limits = {"API": 2}
    browser = await world.sign_in(ADMIN)
    await browser.get("me")
    await browser.get("me")
    assert await browser.refused("GET", "me") == (429, "too_often")
    await (await world.sign_in(OTHER)).get("me")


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
    for i in range(23):
        chat = CHAT.model_copy(update={"id": -1000 - i, "title": f"{i:02}"})
        await world.add_bot(chat=chat)
    first = await browser.get("groups")
    second = await browser.get(f"groups?from={first['next']}")
    assert second["next"] is None
    titles = [x["title"] for x in first["groups"] + second["groups"]]
    assert titles == [f"{i:02}" for i in range(23)]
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
        await world.timer()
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
    await world.timer()
    [group] = (await browser.get("groups"))["groups"]
    assert (group["title"], group["is_ready"]) == ("Old", True)
    world.telegram.log.clear()
    await world.timer()
    assert not world.telegram.of("GetChatAdministrators")


@pytest.mark.parametrize(
    ("error", "states"),
    [(TelegramNetworkError, []), (TelegramForbiddenError, [0])],
)
async def test_old_group_after_an_error(world, old_group, error, states):
    """It is asked again only if the error can pass by itself."""
    world.telegram.errors["GetChatAdministrators"] = error
    await world.timer()
    rows = await world.sql("SELECT is_ready FROM group_state")
    assert [x["is_ready"] for x in rows] == states


async def test_old_group_after_an_error_of_the_database(
    world, old_group, monkeypatch
):
    async def fail(*args):
        raise RuntimeError("D1")

    monkeypatch.setattr(world.house, "find_door", fail)
    await world.timer()
    assert await world.sql("SELECT is_ready FROM group_state") == []
    monkeypatch.undo()


async def test_many_old_groups(world):
    for i in range(12):
        await world.sql(
            "INSERT INTO groups (bot_id, chat_id, title) VALUES (?, ?, '')",
            MAIN, -1000 - i,
        )
    await world.timer()
    assert len(world.telegram.of("GetChatAdministrators")) == 10
    await world.timer()
    assert len(world.telegram.of("GetChatAdministrators")) == 12
