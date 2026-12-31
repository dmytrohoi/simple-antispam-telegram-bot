"""Bots of other people: their tokens, groups and owners."""

import base64

import pytest
from aiogram import types as t
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramNetworkError,
)
from pydantic import SecretStr

from doorty.additions.multi_bots.settings import MultiBotsSettings
from doorty.additions.multi_bots.tokens import decrypt_token, encrypt_token
from doorty.config import Settings

from .conftest import ADMIN, CHAT, OTHER, USER, make_message
from .public import ADDRESS, MAIN, OWNER, SETTINGS, make_token

OWN = 555000
TOKEN = make_token()
GROUP = f"groups/{OWN}/{CHAT.id}"


async def get_row(world):
    [row] = await world.sql("SELECT * FROM own_bots")
    return row


async def test_connect(world):
    browser = await world.sign_in(OWNER)
    answer = await browser.call("POST", "bots", {"token": f" {TOKEN}\n"})
    bot = {"id": OWN, "username": "own_bot", "name": "Bot", "is_working": True}
    assert answer == {"bot": bot}
    assert (await browser.get("me"))["bots"] == [bot]
    webhook = world.telegram.webhooks[OWN]
    assert webhook.url == f"{ADDRESS}/doorty/webhook/{OWN}"
    # Nobody can guess the secret from the one of another bot
    assert world.telegram.secrets[OWN] != world.telegram.secrets[MAIN]
    # Its description stays
    assert not world.telegram.of("SetMyDescription", OWN)
    assert world.telegram.of("SetMyCommands", OWN)

    # The token is only in one place, and nobody can read it there
    row = await get_row(world)
    assert row["owner_id"] == OWNER.id
    secret = TOKEN.split(":")[1]
    tables = await world.sql(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    )
    for table in tables:
        rows = await world.sql(f"SELECT * FROM {table['name']}")
        assert secret not in str(rows)
    for path in ("me", f"bots/{OWN}", f"bots/{OWN}/check", "feed", "groups"):
        text = str(await browser.get(path))
        assert secret not in text and row["token"] not in text


async def test_check(world):
    browser = await world.connect()
    check = {
        "token": True,
        "webhook": "ok",
        "webhook_error": None,
        "started_at": None,
        "last_update_at": None,
        "groups": 0,
        "groups_not_ready": 0,
    }
    path = f"bots/{OWN}/check"
    assert await browser.get(path) == check

    await world.write(
        "/start", OWNER, t.Chat(id=OWNER.id, type="private"), OWN
    )
    await world.add_bot(OWN, CHAT, OWNER, can_ban=False)
    answer = await browser.get(path)
    assert answer["started_at"] and answer["last_update_at"]
    assert (answer["groups"], answer["groups_not_ready"]) == (1, 1)

    connected = world.telegram.webhooks[OWN]
    now = make_message().date
    for changes, state, error in (
        ({"url": ""}, "missing", None),
        ({"url": "https://other.example"}, "other", None),
        ({"pending_update_count": 1, "last_error_date": now,
          "last_error_message": "Timeout"}, "error", "Timeout"),
        ({"last_error_date": now, "last_error_message": "Timeout"}, "ok", None),
    ):
        world.telegram.webhooks[OWN] = connected.model_copy(update=changes)
        answer = await browser.get(path)
        assert (answer["webhook"], answer["webhook_error"]) == (state, error)

    # "Connect again" repairs it
    world.telegram.webhooks.clear()
    await browser.call("POST", f"bots/{OWN}/connect")
    assert (await browser.get(path))["webhook"] == "ok"
    world.telegram.errors["GetMe"] = TelegramNetworkError
    assert await browser.refused("GET", path) == (502, "telegram")


async def test_wrong_tokens(world):
    browser = await world.sign_in(OWNER)

    async def refused(token):
        return await browser.refused("POST", "bots", {"token": token})

    for token in (
        "", "x", None, 5, [TOKEN], "555000:short", TOKEN + "/getMe?x=",
        f"{TOKEN}\n{TOKEN}", "٥٥٥٠٠٠:" + "B" * 35, "0" + TOKEN,
        "555000:" + "B" * 30 + "/../x",
    ):
        assert await refused(token) == (400, "bad_token"), token
    # Nothing was sent to Telegram
    assert world.telegram.log == []
    main = world.house.settings.telegram.token.get_secret_value()
    assert await refused(main) == (400, "main_bot")
    assert await refused(make_token(MAIN)) == (400, "main_bot")
    world.telegram.revoked.add(TOKEN)
    assert await refused(TOKEN) == (400, "bad_token")
    world.telegram.revoked.clear()
    world.telegram.errors["GetMe"] = TelegramNetworkError
    assert await refused(TOKEN) == (502, "telegram")
    assert await world.sql("SELECT * FROM own_bots") == []


async def test_bot_that_works_elsewhere(world):
    world.telegram.webhooks[OWN] = t.WebhookInfo(
        url="https://other.example",
        has_custom_certificate=False,
        pending_update_count=0,
    )
    browser = await world.sign_in(OWNER)
    for body in ({}, {"replace": False}, {"replace": 1}, {"replace": "true"}):
        assert await browser.refused(
            "POST", "bots", {"token": TOKEN, **body}
        ) == (409, "used_elsewhere")
    assert world.telegram.webhooks[OWN].url == "https://other.example"
    await browser.call("POST", "bots", {"token": TOKEN, "replace": True})
    # The next time it is already here
    await browser.call("POST", "bots", {"token": TOKEN})


async def test_token_is_not_kept_without_a_connection(world):
    browser = await world.sign_in(OWNER)
    world.telegram.errors["SetWebhook"] = TelegramNetworkError
    assert await browser.refused("POST", "bots", {"token": TOKEN}) == (
        502, "telegram",
    )
    assert await world.sql("SELECT * FROM own_bots") == []
    world.telegram.errors.clear()
    await browser.call("POST", "bots", {"token": TOKEN})
    # But a connected bot stays
    world.telegram.errors["SetWebhook"] = TelegramBadRequest
    status, _ = await browser.refused("POST", "bots", {"token": TOKEN})
    assert status == 500
    assert (await get_row(world))["owner_id"] == OWNER.id


async def test_changes_need_a_fresh_sign_in(world):
    await world.connect()
    browser = await world.browser(OWNER).sign_in_long_ago()
    assert (await browser.get("me"))["can_change_bots"] is False
    for method, path, body in (
        ("POST", "bots", {"token": TOKEN}),
        ("POST", f"bots/{OWN}/connect", None),
        ("DELETE", f"bots/{OWN}", None),
    ):
        assert await browser.refused(method, path, body) == (
            403, "sign_in_again",
        )
    assert await get_row(world)

    world.web.limits = {"FRESH": 5}
    world.web.attempts.clear()
    browser = await world.sign_in(OTHER)
    for _ in range(5):
        await browser.refused("POST", "bots", {"token": "x"})
    assert await browser.refused("POST", "bots", {"token": "x"}) == (
        429, "too_often",
    )


async def test_a_bot_has_one_owner(world):
    await world.connect()
    other = await world.sign_in(OTHER)
    body = {"token": TOKEN, "replace": True}
    assert await other.refused("POST", "bots", body) == (400, "taken")
    for method, path in (
        ("GET", f"bots/{OWN}"),
        ("GET", f"bots/{OWN}/check"),
        ("POST", f"bots/{OWN}/connect"),
        ("DELETE", f"bots/{OWN}"),
    ):
        assert await other.refused(method, path) == (404, "not_found")
    # Telegram does not answer: nobody can take the bot meanwhile
    find, make_request = world.telegram.errors, world.telegram.make_request
    count = 0

    async def fail_later(bot, method, timeout=None):
        nonlocal count
        count += type(method).__name__ == "GetMe"
        find.update({"GetMe": TelegramNetworkError} if count == 2 else {})
        return await make_request(bot, method, timeout)

    world.telegram.make_request = fail_later
    assert await other.refused("POST", "bots", body) == (400, "taken")
    world.telegram.make_request = make_request
    find.clear()

    # The old token was stolen, its owner has made a new one
    world.telegram.revoked.add(TOKEN)
    new = make_token(letter="C")
    await other.call("POST", "bots", {"token": new})
    assert (await get_row(world))["owner_id"] == OTHER.id
    assert (await (await world.sign_in(OWNER)).get("me"))["bots"] == []


async def test_three_bots_for_a_person(world):
    browser = await world.sign_in(OWNER)
    for i in range(3):
        await browser.call("POST", "bots", {"token": make_token(700000 + i)})
    body = {"token": make_token(700005)}
    assert await browser.refused("POST", "bots", body) == (400, "too_many")
    # A new token for one of them is not a new bot
    await browser.call("POST", "bots", {"token": make_token(700001, "C")})
    await browser.call("DELETE", "bots/700000")
    await browser.call("POST", "bots", body)
    assert len((await browser.get("me"))["bots"]) == 3


async def test_own_bot_works_only_for_its_owner(world):
    browser = await world.connect()
    # Everybody can add the main bot, but not this one
    await world.add_bot(OWN, CHAT, ADMIN)
    assert world.telegram.of("LeaveChat", OWN)
    assert await world.sql("SELECT * FROM groups") == []

    await world.add_bot(OWN, CHAT, OWNER)
    await world.join(bot_id=OWN)
    assert world.telegram.of("RestrictChatMember", OWN)
    assert not world.telegram.of("RestrictChatMember", MAIN)
    await world.press(bot_id=OWN)

    bot = await browser.get(f"bots/{OWN}")
    assert (bot["days"][0]["joined"], bot["days"][0]["confirmed"]) == (1, 1)
    [group] = bot["groups"]
    [same] = (await browser.get("groups"))["groups"]
    assert group == same
    assert bot["events"][0] == {
        "time": bot["events"][0]["time"],
        "name": "confirmed",
        "bot_id": OWN,
        "chat_id": CHAT.id,
        "title": "Group",
    }
    assert (await browser.get("feed"))["events"] == bot["events"]


async def test_owner_who_is_not_in_the_group(world):
    """They see the group of their bot, but its administrators rule it."""
    browser = await world.connect()
    await world.add_bot(OWN, CHAT, OWNER)
    world.telegram.members.pop((CHAT.id, OWNER.id))
    assert len((await browser.get("feed"))["events"]) == 2
    assert not world.telegram.of("GetChatMember", OWN)
    assert (await browser.get("groups"))["groups"] == []
    [group] = (await browser.get(f"bots/{OWN}"))["groups"]
    assert group["chat_id"] == CHAT.id
    assert (await browser.get(GROUP))["can_change"] is False
    assert await browser.refused("PATCH", GROUP, {"language": "uk"}) == (
        403, "not_admin",
    )


async def test_two_bots_in_one_group(world):
    browser = await world.connect()
    await world.add_bot(OWN, CHAT, OWNER)
    await world.add_bot(MAIN, CHAT, OWNER)
    await browser.call("PATCH", GROUP, {"language": "uk"})
    main = await browser.get(f"groups/{MAIN}/{CHAT.id}")
    own = await browser.get(GROUP)
    assert main["settings"]["language"] == "en"
    assert own["settings"]["language"] == "uk"


async def test_disconnect(world):
    browser = await world.connect()
    await world.add_bot(OWN, CHAT, OWNER)
    await world.add_bot(MAIN, CHAT, OWNER)
    await world.join(bot_id=OWN)
    await browser.call("DELETE", f"bots/{OWN}")
    assert OWN not in world.telegram.webhooks
    for table in (
        "own_bots", "groups", "group_admins", "group_state", "group_stats",
        "events", "bot_state",
    ):
        rows = await world.sql(f"SELECT * FROM {table} WHERE bot_id = ?", OWN)
        assert rows == [], table
    assert len(await world.sql("SELECT * FROM groups")) == 1
    assert await world.house.find_door(OWN) is None
    assert await browser.refused("GET", f"bots/{OWN}") == (404, "not_found")
    # An update that was already on the way
    world.telegram.log.clear()
    await world.join(OTHER, bot_id=OWN)
    assert world.telegram.log == []
    # The next owner of the bot sees nothing old
    other = await world.connect(OTHER)
    bot = await other.get(f"bots/{OWN}")
    assert (bot["days"], bot["groups"], bot["events"]) == ([], [], [])
    # The owner of the service still has the sums
    overview = await (await world.sign_in(ADMIN)).get("overview")
    [day] = overview["days"]
    assert (day["group_added"], day["group_removed"]) == (2, 1)
    assert (day["joined"], overview["totals"]["joined"]) == (1, 1)


async def test_disconnect_when_telegram_does_not_answer(world):
    """Otherwise its updates would come here forever."""
    browser = await world.connect()
    world.telegram.errors["DeleteWebhook"] = TelegramNetworkError
    assert await browser.refused("DELETE", f"bots/{OWN}") == (502, "telegram")
    assert await get_row(world)
    world.telegram.errors["DeleteWebhook"] = TelegramBadRequest
    await browser.call("DELETE", f"bots/{OWN}")
    assert await world.sql("SELECT * FROM own_bots") == []


async def test_blocked_bot_does_not_wait_for_telegram(world):
    await world.connect()
    world.telegram.errors["DeleteWebhook"] = TelegramNetworkError
    browser = await world.sign_in(ADMIN)
    await browser.call("POST", "overview/blocks", {"target": str(OWN)})
    assert await world.sql("SELECT * FROM own_bots") == []


async def test_owner_of_the_service_only_looks_at_other_bots(world):
    await world.connect()
    browser = await world.sign_in(ADMIN)
    assert (await browser.get(f"bots/{OWN}/check"))["token"] is True
    world.telegram.webhooks.clear()
    for method, path in (
        ("POST", f"bots/{OWN}/connect"), ("DELETE", f"bots/{OWN}"),
    ):
        assert await browser.refused(method, path) == (404, "not_found")
    assert world.telegram.webhooks == {}
    await browser.call("POST", f"bots/{MAIN}/connect")
    assert list(world.telegram.webhooks) == [MAIN]


async def test_disconnect_with_a_revoked_token(world):
    browser = await world.connect()
    world.telegram.revoked.add(TOKEN)
    await browser.call("DELETE", f"bots/{OWN}")
    assert await world.sql("SELECT * FROM own_bots") == []


async def test_revoked_token_is_shown(world):
    browser = await world.connect()
    world.telegram.revoked.add(TOKEN)
    assert (await browser.get("me"))["bots"][0]["is_working"] is True
    check = await browser.get(f"bots/{OWN}/check")
    assert check["token"] is False
    assert (await browser.get("me"))["bots"][0]["is_working"] is False
    # Its page still opens
    assert (await browser.get(f"bots/{OWN}"))["username"] == "own_bot"
    overview = await (await world.sign_in(ADMIN)).get("overview")
    assert overview["bots"][1]["is_working"] is False
    await browser.call("POST", "bots", {"token": make_token(letter="C")})
    assert (await browser.get("me"))["bots"][0]["is_working"] is True


async def test_new_name(world):
    browser = await world.connect()
    world.telegram.usernames[OWN] = "new_name_bot"
    await browser.get(f"bots/{OWN}/check")
    assert (await browser.get("me"))["bots"][0]["username"] == "new_name_bot"


async def test_name_is_not_asked_for_every_update(world):
    await world.connect()
    await world.add_bot(OWN, CHAT, OWNER)
    world.telegram.log.clear()
    await world.write("/settings@own_bot", OWNER, bot_id=OWN)
    assert world.telegram.of("SendMessage", OWN)
    assert not world.telegram.of("GetMe")


async def test_only_chosen_people_connect_bots(world):
    old = await world.connect(OTHER)
    world.house.settings.administrators = [OWNER.id]
    await world.connect(OWNER, make_token(700000))
    # A person who was allowed before can still take the bot away
    assert len((await old.get("me"))["bots"]) == 1
    assert await old.refused("POST", "bots", {"token": make_token(700001)}) == (
        404, "not_found",
    )
    await old.call("DELETE", f"bots/{OWN}")
    assert (await old.get("me"))["bots"] is None


async def test_blocked_bot(world):
    owner = await world.connect()
    await world.add_bot(OWN, CHAT, OWNER)
    browser = await world.sign_in(ADMIN)
    answer = await browser.call(
        "POST", "overview/blocks", {"target": "@OWN_bot"}
    )
    [block] = answer["blocks"]
    assert (block["kind"], block["id"], block["label"]) == (
        "bot", OWN, "own_bot",
    )
    assert OWN not in world.telegram.webhooks
    assert await world.sql("SELECT * FROM own_bots") == []
    # Neither the bot with another person nor its owner with another bot
    other = await world.sign_in(OTHER)
    assert await other.refused("POST", "bots", {"token": TOKEN}) == (
        400, "blocked",
    )
    body = {"token": make_token(700000)}
    assert await owner.refused("POST", "bots", body) == (400, "blocked")
    await browser.call("DELETE", f"overview/blocks/bot/{OWN}")
    await owner.call("POST", "bots", {"token": TOKEN})
    # A bot can be blocked before somebody connects it
    await browser.call("POST", "overview/blocks", {"target": "700000"})
    assert await other.refused("POST", "bots", body) == (400, "blocked")


# ---- encryption


async def test_new_key(world, monkeypatch):
    browser = await world.connect()
    old = await get_row(world)
    key = base64.b64encode(b"n" * 32).decode()
    monkeypatch.setenv("doorty_multi_bots__token_key", key)
    world.house._read.clear()
    # Without the old key nobody can read the token
    status, _ = await browser.refused("GET", f"bots/{OWN}")
    assert status == 500
    monkeypatch.setenv(
        "doorty_multi_bots__token_key_old",
        SETTINGS["doorty_multi_bots__token_key"],
    )
    world.house._read.clear()
    door = await world.house.find_door(OWN)
    assert door.bot.token == TOKEN
    new = await get_row(world)
    assert new["token"] != old["token"]
    # Now the old key is not needed
    monkeypatch.delenv("doorty_multi_bots__token_key_old")
    world.house._read.clear()
    assert (await world.house.find_door(OWN)).bot.token == TOKEN
    assert await get_row(world) == new


async def test_token_works_only_in_its_row(world):
    """With access to the database nobody can move a bot to themselves."""
    await world.connect()
    await world.sql("UPDATE own_bots SET owner_id = ?", OTHER.id)
    with pytest.raises(ValueError, match="does not fit"):
        await world.house.find_door(OWN)
    key = SecretStr(SETTINGS["doorty_multi_bots__token_key"])
    first, second = [
        await encrypt_token(world.web, key, TOKEN, 1, 2) for _ in range(2)
    ]
    assert first != second
    assert await decrypt_token(world.web, [key], first, 1, 2) == (TOKEN, True)
    head, _, tail = first.rpartition(".")
    broken = f"{head}.{'B' if tail[0] == 'A' else 'A'}{tail[1:]}"
    with pytest.raises(ValueError, match="does not fit"):
        await decrypt_token(world.web, [key], broken, 1, 2)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("token_key", "short"),
        ("token_key", base64.b64encode(b"k" * 31).decode()),
        ("token_key", "k" * 43 + "!"),
        ("token_key", "w" * 64),
        ("token_key_old", "short"),
        ("webhook_key", "w" * 31),
    ],
)
def test_wrong_keys(monkeypatch, name, value):
    for key, right in SETTINGS.items():
        monkeypatch.setenv(key, right)
    MultiBotsSettings()
    monkeypatch.setenv(f"doorty_multi_bots__{name}", value)
    with pytest.raises(ValueError, match=name) as error:
        MultiBotsSettings()
    assert value not in str(error.value)


async def test_secrets_of_webhooks(world):
    """A new token of the main bot does not break other bots."""
    get = world.house.get_webhook_secret
    main, own, another = get(MAIN), get(OWN), get(OWN + 1)
    assert len({main, own, another}) == 3
    token = SecretStr(make_token(MAIN, "Z"))
    world.house.settings = Settings()
    world.house.settings.telegram.token = token
    assert get(OWN) == own
    # Nobody can send updates of a bot with the secret of another one
    await world.connect()
    browser = world.browser(USER)
    response = await browser.ask(
        "POST",
        f"/doorty/webhook/{OWN}",
        {},
        **{"x-telegram-bot-api-secret-token": another},
    )
    assert response.status == 401
