"""Statistics, messages to the owner of the service, and blocking."""

from datetime import UTC, datetime, timedelta

import pytest
from aiogram import types as t
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError

from doorty.additions.dashboard import stats
from doorty.additions.dashboard.alerts import send_alerts
from doorty.additions.dashboard.settings import DashboardSettings

from .conftest import ADMIN, CHAT, OTHER, USER, make_message
from .public import MAIN, OWNER, SETTINGS, make_token

GROUP = f"groups/{MAIN}/{CHAT.id}"
OWN = 555000
SECOND = CHAT.model_copy(update={"id": -100222, "title": "Second"})


def person(number):
    return t.User(id=1000 + number, is_bot=False, first_name="Name")


async def get_day(browser, path=GROUP):
    [day] = (await browser.get(path))["days"]
    return {k: v for k, v in day.items() if v and k != "day"}


# ---- counting


async def test_everything_is_counted_once(world):
    await world.add_bot()
    browser = await world.sign_in(ADMIN)
    for number in range(4):
        await world.join(person(number))
    await world.press(person(0))
    await world.leave(person(1))
    await world.timeout(person(2))
    await browser.call("PATCH", GROUP, {"timeout_action": "ban"})
    await world.timeout(person(3))
    numbers = {
        "joined": 4, "confirmed": 1, "left": 1, "removed": 1, "banned": 1,
    }
    assert await get_day(browser) == numbers
    names = [x["name"] for x in (await browser.get(GROUP))["events"]]
    assert names == [
        "banned", "removed", "left", "confirmed", *["joined"] * 4,
        "rights_on", "group_added",
    ]
    # In short a ban is a removal too
    [group] = (await browser.get("groups"))["groups"]
    short = {"joined": 4, "confirmed": 1, "left": 1, "removed": 2}
    assert group["today"] == group["month"] == short
    overview = await browser.get("overview")
    assert overview["totals"] == short
    [day] = overview["days"]
    assert day["group_added"] == 1
    assert {k: day[k] for k in numbers} == numbers


async def test_updates_that_telegram_repeats(world):
    await world.add_bot()
    await world.join()
    await world.change(t.ChatMemberLeft(user=USER), t.ChatMemberMember(user=USER))
    await world.press()
    await world.press()
    browser = await world.sign_in(ADMIN)
    assert await get_day(browser) == {"joined": 1, "confirmed": 1}


async def test_the_guard_works_without_statistics(world):
    await world.add_bot()
    for table in ("stats", "group_stats", "events", "blocks", "bot_state"):
        await world.sql(f"DROP TABLE {table}")
    await world.join()
    assert "RestrictChatMember" in world.telegram.names
    await world.press()
    text = world.telegram.of("EditMessageText")[-1].text
    assert "You are now a member" in text


async def test_nothing_about_people_is_saved(world):
    await world.add_bot()
    await world.join(person(5))
    await world.press(person(5))
    for table in ("stats", "group_stats", "events", "group_state", "alerts"):
        text = str(await world.sql(f"SELECT * FROM {table}"))
        assert "1005" not in text and "Name" not in text, table


async def test_days(world):
    await world.add_bot()
    for days in (0, 6, 7, 29, 30, 89, 90, 400):
        for table, extra in (("group_stats", "chat_id, "), ("stats", "")):
            await world.sql(
                f"INSERT INTO {table} (bot_id, {extra}day, joined) VALUES "
                f"(?, {'?, ' if extra else ''}date('now', ?), 1) "
                "ON CONFLICT DO UPDATE SET joined = 1",
                MAIN, *([CHAT.id] if extra else []), f"-{days} days",
            )
    browser = await world.sign_in(ADMIN)
    for days, count in ((7, 2), (30, 4), (90, 6)):
        for path in (GROUP, "overview", f"bots/{MAIN}"):
            answer = await browser.get(f"{path}?days={days}")
            names = [x["day"] for x in answer["days"]]
            assert len(names) == count and names == sorted(names)
            assert answer["today"] == names[-1]

    await stats.delete_old(world.house)
    for table, count in (("group_stats", 6), ("stats", 7)):
        rows = await world.sql(f"SELECT * FROM {table} WHERE day != ''")
        assert len(rows) == count


async def test_old_things_are_deleted(world):
    await world.sign_in(ADMIN)
    await world.sign_in(OTHER)
    await world.add_bot()
    await world.sql("UPDATE events SET time = time - 8 * 86400 WHERE id = 1")
    await world.sql(
        "UPDATE users SET last_login_at = 5, created_at = 5 WHERE user_id = 2"
    )
    browser = await world.sign_in(ADMIN)
    users = (await browser.get("overview"))["users"]
    assert users == {"total": 2, "new": 1, "active": 1}
    await stats.delete_old(world.house)
    assert len(await world.sql("SELECT * FROM events")) == 1
    assert len(await world.sql("SELECT * FROM users")) == 1


async def test_requests_are_an_estimate(world, monkeypatch):
    await world.add_bot()
    monkeypatch.setattr(stats.random, "random", lambda: 0)
    await world.send(message=make_message(text="Usual message"))
    monkeypatch.setattr(stats.random, "random", lambda: 1)
    await world.send(message=make_message(text="Usual message"))
    browser = await world.sign_in(ADMIN)
    overview = await browser.get("overview")
    assert overview["requests"] == {"today": 50, "limit": 100_000}
    [group] = (await browser.get("overview/groups"))["groups"]
    assert group["month"]["requests"] == 50


async def test_time_of_the_last_update(world):
    await world.connect()
    browser = await world.sign_in(OWNER)

    async def get_time():
        check = await browser.get(f"bots/{OWN}/check")
        return check["last_update_at"]

    assert await get_time() is None
    await world.send(OWN, message=make_message(text="Usual message"))
    first = await get_time()
    assert abs(first - datetime.now(UTC).timestamp()) < 5
    # It is not written for every message
    await world.sql("UPDATE bot_state SET last_update_at = 5")
    await world.send(OWN, message=make_message(text="Usual message"))
    assert await get_time() == 5
    stats.saved_at[OWN] -= stats.UPDATE_TIME
    await world.send(OWN, message=make_message(text="Usual message"))
    assert await get_time() >= first


# ---- who is an owner of the service


ACTIONS = [
    ("GET", "overview"),
    ("GET", "overview/groups"),
    ("GET", "overview/bots"),
    ("POST", "overview/test"),
    ("POST", "overview/remind"),
    ("POST", "overview/blocks"),
    ("DELETE", "overview/blocks/group/-5"),
    ("GET", f"bots/{MAIN}"),
    ("GET", f"bots/{MAIN}/check"),
    ("POST", f"bots/{MAIN}/connect"),
]


@pytest.mark.parametrize(("method", "path"), ACTIONS)
async def test_overview_does_not_exist_for_others(world, method, path):
    browser = await world.sign_in(OTHER)
    assert (await browser.get("me"))["is_owner"] is False
    body = None if method == "GET" else {"target": "-5"}
    assert await browser.refused(method, path, body) == (404, "not_found")


async def test_nobody_is_an_owner_by_default(world, monkeypatch):
    monkeypatch.delenv("doorty_owners")
    world.house._read.clear()
    assert world.house.read(DashboardSettings).owners == []
    browser = await world.sign_in(ADMIN)
    assert (await browser.get("me"))["is_owner"] is False
    assert await browser.refused("GET", "overview") == (404, "not_found")
    # And nobody gets messages
    world.telegram.log.clear()
    await send_alerts(world.house, datetime(2026, 12, 28, 9, tzinfo=UTC))
    assert world.telegram.log == []


async def test_overview_has_no_names(world):
    await world.connect(token=make_token())
    await world.add_bot(by=ADMIN)
    await world.add_bot(OWN, SECOND, OWNER)
    await world.join()
    browser = await world.browser(ADMIN).sign_in_long_ago()
    overview = await browser.get("overview")
    assert overview["groups"] == {
        "total": 2, "with_ban": 0, "in_ukrainian": 0,
    }
    assert overview["unguarded"] == {"total": 0, "can_remind": 0}
    assert overview["main_bot"]["username"] == "test_bot"
    assert overview["main_bot"]["webhook"]["is_set"] is True
    assert (overview["can_write"], overview["can_block"]) == (True, False)
    main, own = overview["bots"]
    assert (main["id"], main["is_main"], main["groups"]) == (MAIN, True, 1)
    assert (own["id"], own["is_main"], own["groups"]) == (OWN, False, 1)
    assert (main["month"]["joined"], own["month"]["joined"]) == (1, 0)

    groups = await browser.get("overview/groups")
    assert [x["chat_id"] for x in groups["groups"]] == [CHAT.id, SECOND.id]
    for path in (
        "overview", "overview/groups", "overview/bots", f"bots/{OWN}",
        f"bots/{MAIN}",
    ):
        text = str(await browser.get(path))
        for private in (
            CHAT.title, SECOND.title, OWNER.first_name, make_token(),
        ):
            assert f"'{private}'" not in text, path
    bot = await browser.get(f"bots/{OWN}")
    assert bot["groups"] is None and len(bot["events"]) == 2
    # The group of another person stays closed
    path = f"groups/{OWN}/{SECOND.id}"
    assert await browser.refused("GET", path) == (404, "not_found")


async def test_lists_of_the_overview_have_parts(world):
    for i in range(51):
        await world.sql(
            "INSERT INTO groups (bot_id, chat_id, title) VALUES (?, ?, 'x')",
            MAIN, -5000 - i,
        )
        await world.sql(
            "INSERT INTO own_bots VALUES (?, 3, 'x', 'x', 'x', 1, ?)",
            700000 + i, i,
        )
    browser = await world.sign_in(ADMIN)
    for name in ("groups", "bots"):
        first = await browser.get(f"overview/{name}")
        assert first["next"] == 50
        second = await browser.get(f"overview/{name}?from=50")
        assert second["next"] is None
        ids = [
            x.get("chat_id") or x["id"] for x in first[name] + second[name]
        ]
        # The main bot is there too
        assert len(set(ids)) == len(ids) == (52 if name == "bots" else 51)


# ---- messages to the owner


async def test_reminders(world):
    await world.add_bot(can_ban=False)
    await world.add_bot(chat=SECOND)
    browser = await world.sign_in(ADMIN)

    async def remind():
        world.telegram.log.clear()
        sent = (await browser.call("POST", "overview/remind"))["sent"]
        assert len(world.telegram.of("SendMessage")) == sent
        return sent

    # The group has just got the message from the bot itself
    assert await remind() == 0
    await world.sql(
        "UPDATE group_state SET reminded_at = reminded_at - 4 * 86400"
    )
    unguarded = (await browser.get("overview"))["unguarded"]
    assert unguarded == {"total": 1, "can_remind": 1}
    assert await remind() == 1
    assert world.telegram.of("SendMessage")[-1].chat_id == CHAT.id
    assert await remind() == 0


async def test_raid(world):
    await world.add_bot()
    world.telegram.log.clear()
    for number in range(45):
        await world.join(person(number))
    [message] = world.get_messages(ADMIN.id)
    assert "Raid" in message
    assert CHAT.title not in message and str(CHAT.id) not in message
    browser = await world.sign_in(ADMIN)
    names = [x["name"] for x in (await browser.get("feed"))["events"]]
    assert names.count("raid") == 1
    # Slow newcomers are not a raid
    await world.sql(
        "UPDATE group_state SET raid_joins = 19, raid_since = raid_since - 400"
    )
    await world.sql("DELETE FROM alerts")
    await world.join(person(99))
    assert len(world.get_messages(ADMIN.id)) == 1


SUNDAY = datetime(2026, 12, 27, 9, tzinfo=UTC)


async def test_connection_and_limit(world):
    world.telegram.webhooks[MAIN] = world.telegram.webhooks[MAIN].model_copy(
        update={"pending_update_count": 21}
    )
    await world.sql(
        "INSERT INTO stats (day, bot_id, requests) "
        "VALUES (date('now'), 0, 79999)"
    )
    await send_alerts(world.house, SUNDAY)
    [message] = world.get_messages(ADMIN.id)
    assert "can't deliver" in message
    await world.sql("UPDATE stats SET requests = 85000")
    await send_alerts(world.house, SUNDAY)
    await send_alerts(world.house, SUNDAY)
    assert len(world.get_messages(ADMIN.id)) == 2
    assert "85% of the free" in world.get_messages(ADMIN.id)[-1]


async def test_summary_of_the_week(world):
    await send_alerts(world.house, SUNDAY + timedelta(days=1))
    # Nothing to tell without groups
    assert world.get_messages(ADMIN.id) == []
    await world.add_bot()
    await world.sql(
        "INSERT INTO stats (day, bot_id, joined, removed, banned) VALUES "
        "(date('now', '-1 day'), 5, 1200, 30, 4), "
        "(date('now', '-8 days'), 5, 9000, 9, 9)"
    )
    for now in (
        SUNDAY,
        SUNDAY + timedelta(hours=16),
        SUNDAY + timedelta(days=1),
        SUNDAY + timedelta(days=1, hours=1),
    ):
        await send_alerts(world.house, now)
    [message] = world.get_messages(ADMIN.id)
    assert "1,200 knocked, 34 were shown out" in message


@pytest.mark.parametrize(
    ("error", "count"), [(TelegramNetworkError, 2), (TelegramForbiddenError, 1)]
)
async def test_message_is_repeated_only_later(world, error, count):
    world.telegram.webhooks[MAIN] = world.telegram.webhooks[MAIN].model_copy(
        update={"pending_update_count": 21}
    )
    world.telegram.errors["SendMessage"] = error
    await send_alerts(world.house, SUNDAY)
    await send_alerts(world.house, SUNDAY)
    assert len(world.get_messages(ADMIN.id)) == count


async def test_test_message(world):
    browser = await world.sign_in(ADMIN)
    await browser.call("POST", "overview/test")
    assert "Messages work" in world.get_messages(ADMIN.id)[-1]
    for name in ("SendMessage", "SendChatAction"):
        world.telegram.errors[name] = TelegramForbiddenError
    assert await browser.refused("POST", "overview/test") == (
        409, "press_start",
    )
    assert (await browser.get("overview"))["can_write"] is False


# ---- blocking


async def test_blocked_group(world):
    await world.connect()
    await world.add_bot()
    await world.add_bot(OWN, CHAT, OWNER)
    await world.join()
    world.telegram.log.clear()
    old = await world.browser(ADMIN).sign_in_long_ago()
    body = {"target": f" {CHAT.id} "}
    assert await old.refused("POST", "overview/blocks", body) == (
        403, "sign_in_again",
    )
    browser = await world.sign_in(ADMIN)
    blocks = (await browser.call("POST", "overview/blocks", body))["blocks"]
    assert [(x["kind"], x["id"]) for x in blocks] == [("group", CHAT.id)]
    # Both bots have left
    assert len(world.telegram.of("LeaveChat", MAIN)) == 1
    assert len(world.telegram.of("LeaveChat", OWN)) == 1
    for table in ("groups", "group_state", "group_stats", "group_admins"):
        assert await world.sql(f"SELECT * FROM {table}") == [], table

    # It can't come back, and does not work there
    await world.add_bot()
    assert len(world.telegram.of("LeaveChat", MAIN)) == 2
    assert await world.sql("SELECT * FROM groups") == []
    world.telegram.log.clear()
    await world.join(person(7))
    assert not world.telegram.of("RestrictChatMember")

    # The block moves with the group
    new = CHAT.model_copy(update={"id": -100777})
    await world.send(message=make_message(migrate_to_chat_id=new.id))
    await world.add_bot(chat=new)
    assert await world.sql("SELECT * FROM groups") == []

    answer = await browser.call(
        "DELETE", f"overview/blocks/group/{new.id}"
    )
    assert answer == {"blocks": []}
    await world.add_bot(chat=new)
    assert len(await world.sql("SELECT * FROM groups")) == 1


async def test_wrong_targets(world):
    browser = await world.sign_in(ADMIN)
    for target in ("", "x", "@nobody_here", "-", "5 or 1", None, 5):
        assert await browser.refused(
            "POST", "overview/blocks", {"target": target}
        ) == (400, "unknown_target")
    for target in ("@Test_Bot", str(MAIN)):
        assert await browser.refused(
            "POST", "overview/blocks", {"target": target}
        ) == (400, "main_bot")
    assert await world.sql("SELECT * FROM blocks") == []
    assert await browser.refused(
        "DELETE", "overview/blocks/group/1 or 1"
    ) == (404, "not_found")


# ---- numbers for the site


async def test_public_numbers(world):
    async def ask(is_later=True):
        if is_later:
            world.house.additions[0].public_until = 0
        response = await world.browser().ask("GET", "/api/public")
        headers = dict(response.headers)
        assert headers["Access-Control-Allow-Origin"] == "*"
        return response.status, response.body

    empty = (
        '{"can_anyone_add":true,'
        '"bot":{"username":"test_bot","name":"Bot"},'
        '"groups":null,"today":null,"total":null}'
    )
    for i in range(4):
        await world.add_bot(chat=CHAT.model_copy(update={"id": -1000 - i}))
    await world.join(chat=CHAT.model_copy(update={"id": -1000}))
    # With a few groups the numbers would tell about one of them
    assert await ask() == (200, empty)
    await world.add_bot(chat=SECOND)
    # A stranger can't make the database work again and again
    assert await ask(is_later=False) == (200, empty)
    _, body = await ask()
    assert '"groups":{"total":5,"busy":1}' in body
    numbers = '{"joined":1,"confirmed":0,"left":0,"removed":0}'
    assert f'"today":{numbers},"total":{numbers}' in body


async def test_private_bot_tells_nothing(world, monkeypatch):
    world.house.settings.administrators = [ADMIN.id]
    for i in range(6):
        await world.add_bot(chat=CHAT.model_copy(update={"id": -1000 - i}))
    response = await world.browser().ask("GET", "/api/public")
    assert response.body == (
        '{"can_anyone_add":false,"bot":null,"groups":null,"today":null,'
        '"total":null}'
    )
    # Only people who can add the bot can also connect their own ones
    for user, can_add in ((ADMIN, True), (OTHER, False)):
        me = await (await world.sign_in(user)).get("me")
        assert me["bot"]["can_add"] is can_add
        assert (me["bots"] is not None) is can_add


def test_settings_have_no_secrets_in_errors(monkeypatch):
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    for address in (
        "bot.example.com", "http://bot.example.com", "https://a.b/c",
        "https://a.b?x", "https://user@a.b", "",
    ):
        monkeypatch.setenv("doorty_dashboard__address", address)
        with pytest.raises(ValueError, match="it has to be like"):
            DashboardSettings()
    monkeypatch.setenv("doorty_dashboard__address", " https://Bot.A.b/ ")
    assert DashboardSettings().address == "https://bot.a.b"
    monkeypatch.setenv("doorty_owners", "@me")
    with pytest.raises(ValueError, match="doorty_owners") as error:
        DashboardSettings()
    assert SETTINGS["doorty_dashboard__client_secret"] not in str(error.value)

