"""Statistics, messages to the owner of the service, and blocking."""

import random
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from aiogram import types as t
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError

from doorty.additions import NEWCOMER_EVENTS, GroupEvent, NewcomerEvent
from doorty.additions.dashboard import Dashboard, alerts, stats
from doorty.additions.dashboard.settings import DashboardSettings

from .conftest import ADMIN, CHAT, OTHER, USER, make_message
from .public import MAIN, OWNER, SETTINGS, make_token

GROUP = f"groups/{MAIN}/{CHAT.id}"
OWN = 555000
SECOND = CHAT.model_copy(update={"id": -100222, "title": "Second"})
SUNDAY = datetime(2026, 12, 27, 9, tzinfo=UTC)
MONDAY = SUNDAY + timedelta(days=1)


@pytest.fixture
def set_time(monkeypatch):
    """Change the time of the bot, the database still has the real one."""

    def set_time(now):
        monkeypatch.setattr(alerts.time, "time", now.timestamp)

    return set_time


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

    await world.timer("dashboard.cleaning")
    for table, count in (("group_stats", 6), ("stats", 7)):
        rows = await world.sql(f"SELECT * FROM {table} WHERE day != ''")
        assert len(rows) == count


async def test_old_things_are_deleted(world, set_time):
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
    await world.sql(
        "INSERT INTO alerts VALUES ('old', unixepoch() - 31 * 86400), "
        "('new', unixepoch() - 29 * 86400)"
    )
    # Only one job does it
    set_time(SUNDAY)
    await world.timer(
        "dashboard.connection", "dashboard.groups", "dashboard.week"
    )
    assert len(await world.sql("SELECT * FROM events")) == 2
    assert len(await world.sql("SELECT * FROM alerts")) == 2
    await world.timer("dashboard.cleaning")
    assert len(await world.sql("SELECT * FROM events")) == 1
    assert len(await world.sql("SELECT * FROM users")) == 1
    [alert] = await world.sql("SELECT * FROM alerts")
    assert alert["name"] == "new"


async def test_requests_are_an_estimate(world, monkeypatch):
    await world.add_bot()
    monkeypatch.setattr(stats.random, "random", lambda: 0)
    await world.send(message=make_message(text="Usual message"))
    monkeypatch.setattr(stats.random, "random", lambda: 1)
    await world.send(message=make_message(text="Usual message"))
    browser = await world.sign_in(ADMIN)
    overview = await browser.get("overview")
    assert overview["requests"] == {
        "today": 50, "month": 50, "limit": 100_000,
    }
    [group] = (await browser.get("overview/groups"))["groups"]
    assert group["month"]["requests"] == 50


async def test_requests_on_workers_paid(world, monkeypatch):
    """Only the month counts there, and nobody is warned about a stop."""
    monkeypatch.setenv("doorty_dashboard__request_limit", "0")
    world.house._read.clear()
    browser = await world.sign_in(ADMIN)

    async def get_requests():
        return (await browser.get("overview"))["requests"]

    assert await get_requests() == {"today": 0, "month": 0, "limit": None}
    await add_problems(world, 0, 200_000)
    await world.sql(
        "INSERT INTO stats (day, bot_id, requests) VALUES "
        "(date('now', '-29 days'), 5, 1000), "
        # Too old, and the sum of all time
        "(date('now', '-30 days'), 5, 7), ('', 0, 900000)"
    )
    assert await get_requests() == {
        "today": 200_000, "month": 201_000, "limit": None,
    }
    # Not with the timer, it would only write an error to the log
    await alerts.check_limit(world.house)
    assert world.get_messages(ADMIN.id) == []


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


# ---- events of a minute are saved together


NOON = int(datetime(2026, 12, 28, 12, tzinfo=UTC).timestamp())
DAYS = ("2026-12-28", "2026-12-29")
MIDNIGHT = NOON + 12 * 3600


def joins(count, since=NOON, step=1, chat=CHAT, bot_id=MAIN):
    return [
        NewcomerEvent(since + i * step, bot_id, chat.id, "joined")
        for i in range(count)
    ]


async def tell(world, events):
    """The clock gives events to the dashboard."""
    await world.house.additions[0].on_events(world.house, events)


async def add_groups(world, *groups):
    for bot_id, chat in groups:
        await world.sql(
            "INSERT INTO groups (bot_id, chat_id) VALUES (?, ?)",
            bot_id, chat.id,
        )


async def get_numbers(world, table, *keys):
    """Read a table with numbers, without zeros."""
    return {
        tuple(row.pop(x) for x in keys): {k: v for k, v in row.items() if v}
        for row in await world.sql(f"SELECT * FROM {table}")
    }


async def test_several_bots_groups_and_days(world):
    await world.connect()
    await add_groups(world, (MAIN, CHAT), (OWN, CHAT), (OWN, SECOND))
    events = [
        NewcomerEvent(MIDNIGHT + seconds, bot_id, chat.id, name)
        for seconds, bot_id, chat, name in (
            (-2, MAIN, CHAT, "joined"),
            (-1, OWN, CHAT, "joined"),
            (-1, OWN, CHAT, "joined"),
            (0, OWN, CHAT, "confirmed"),
            (0, OWN, SECOND, "joined"),
            (1, OWN, SECOND, "failed"),
            (1, MAIN, CHAT, "left"),
            (2, MAIN, CHAT, "banned"),
            (2, MAIN, CHAT, "removed"),
        )
    ]
    await tell(world, events)
    first, second = DAYS
    # The day is the one of the event, now it is another one
    assert await get_numbers(world, "stats", "day", "bot_id") == {
        ("", 0): {
            "joined": 4, "confirmed": 1, "left": 1, "removed": 1,
            "banned": 1, "failed": 1,
        },
        (first, MAIN): {"joined": 1},
        (first, OWN): {"joined": 2},
        (second, MAIN): {"left": 1, "removed": 1, "banned": 1},
        (second, OWN): {"joined": 1, "confirmed": 1, "failed": 1},
    }
    assert await get_numbers(
        world, "group_stats", "bot_id", "chat_id", "day"
    ) == {
        (MAIN, CHAT.id, first): {"joined": 1},
        (MAIN, CHAT.id, second): {"left": 1, "removed": 1, "banned": 1},
        (OWN, CHAT.id, first): {"joined": 2},
        (OWN, CHAT.id, second): {"confirmed": 1},
        (OWN, SECOND.id, second): {"joined": 1, "failed": 1},
    }
    rows = await world.sql("SELECT * FROM events ORDER BY id")
    assert [
        (x["time"], x["bot_id"], x["chat_id"], x["name"]) for x in rows
    ] == events
    # The next batch is added to the same rows
    await tell(world, events)
    numbers = await get_numbers(world, "stats", "day", "bot_id")
    assert numbers["", 0]["joined"] == 8
    assert numbers[first, OWN] == {"joined": 4}


async def test_batch_is_the_same_as_single_events(world):
    await world.connect()
    groups = [(x, chat) for x in (MAIN, OWN) for chat in (CHAT, SECOND)]
    # The bot does not know the last one
    await add_groups(world, *groups[:3])
    known = [(bot_id, chat.id) for bot_id, chat in groups[:3]]
    chance = random.Random(5)
    events = []
    for i in range(300):
        bot_id, chat = chance.choice(groups)
        name = chance.choice(NEWCOMER_EVENTS)
        events.append(NewcomerEvent(NOON + i * 200, bot_id, chat.id, name))

    async def save(batches):
        for table in ("stats", "group_stats", "events"):
            await world.sql(f"DELETE FROM {table}")
        for batch in batches:
            await tell(world, batch)
        return [
            await world.sql(f"SELECT * FROM {table} ORDER BY 1, 2, 3")
            for table in ("stats", "group_stats", "events")
        ]

    together = await save([events])
    assert together == await save([[x] for x in events])
    expected, in_groups = Counter(), Counter()
    for time, bot_id, chat_id, name in events:
        day = str(datetime.fromtimestamp(time, UTC).date())
        expected.update([(day, bot_id, name), ("", 0, name)])
        if (bot_id, chat_id) in known:
            in_groups[day, bot_id, chat_id, name] += 1
    assert expected == {
        (x["day"], x["bot_id"], name): x[name]
        for x in together[0]
        for name in NEWCOMER_EVENTS
        if x[name]
    }
    assert in_groups == {
        (x["day"], x["bot_id"], x["chat_id"], name): x[name]
        for x in together[1]
        for name in NEWCOMER_EVENTS
        if x[name]
    }
    assert len(together[2]) == in_groups.total()


async def test_one_event_without_a_batch(world):
    await add_groups(world, (MAIN, CHAT))
    for name in NEWCOMER_EVENTS:
        event = GroupEvent(name, CHAT.id)
        await world.house.additions[0].on_event(world.house.main, event)
    browser = await world.sign_in(ADMIN)
    assert (await browser.get("overview"))["totals"] == {
        "joined": 1, "confirmed": 1, "left": 1, "removed": 2,
    }
    [today] = await world.sql(
        "SELECT * FROM group_stats WHERE day = date('now')"
    )
    assert all(today[x] == 1 for x in NEWCOMER_EVENTS)
    [row] = await world.sql(
        "SELECT COUNT(*) AS count FROM events WHERE time > unixepoch() - 5"
    )
    assert row["count"] == 6


async def test_group_is_removed_before_its_events_are_saved(world):
    await world.add_bot()
    await world.remove_bot()
    world.telegram.log.clear()
    await tell(world, joins(30))
    numbers = await get_numbers(world, "stats", "day", "bot_id")
    assert numbers[DAYS[0], MAIN] == {"joined": 30}
    assert numbers["", 0]["joined"] == 30
    # Nothing about the group comes back
    for table in ("group_stats", "group_state", "group_admins"):
        assert await world.sql(f"SELECT * FROM {table}") == [], table
    rows = await world.sql("SELECT name FROM events")
    assert [x["name"] for x in rows] == ["group_removed"]
    assert world.telegram.log == []


async def test_bot_is_disconnected_before_its_events_are_saved(world):
    """Its numbers stay only in the sums, like the older ones."""
    browser = await world.connect()
    await world.add_bot(OWN, CHAT, OWNER)
    await world.add_bot()
    await browser.call("DELETE", f"bots/{OWN}")
    await tell(world, joins(30, bot_id=OWN) + joins(1))
    for table in ("stats", "group_stats", "group_state", "events"):
        rows = await world.sql(f"SELECT * FROM {table} WHERE bot_id = ?", OWN)
        assert rows == [], table
    numbers = await get_numbers(world, "stats", "day", "bot_id")
    assert numbers["", 0]["joined"] == 31
    assert numbers[DAYS[0], 0] == {"joined": 30}
    assert numbers[DAYS[0], MAIN] == {"joined": 1}


async def test_number_of_requests_and_rows(world, monkeypatch):
    """Cloudflare limits both, and written rows are the tightest limit."""
    chats = [CHAT.model_copy(update={"id": -1000 - i}) for i in range(10)]
    await add_groups(world, (MAIN, CHAT), *((MAIN, x) for x in chats))
    database = world.house.database
    batch, run, requests = database.batch, database.run, []

    async def count(*statements):
        requests.append(len(statements))
        return await batch(*statements)

    async def ask(sql, *values):
        requests.append(sql.split()[0])
        return await run(sql, *values)

    monkeypatch.setattr(database, "batch", count)
    monkeypatch.setattr(database, "run", ask)
    # Without rows of indexes: a new event has one more of them, and also the
    # first row of a day
    connection = database.binding.connection
    for events, rows, asked in (
        # Bot, all bots, group, event
        (joins(1), 4, ["SELECT", 5]),
        ([NewcomerEvent(NOON, MAIN, CHAT.id, "confirmed")], 4, [5]),
        (joins(2), 3 + 2, ["SELECT", 5]),
        (
            [x for chat in chats for x in joins(1, chat=chat)],
            2 + 10 + 10,
            ["SELECT", 5],
        ),
        (joins(300, step=60), 3 + 300, ["SELECT", 5]),
        # A raid: one more event, group_state, and the message to the owner
        (
            joins(20, chat=chats[0], since=NOON + 900),
            3 + 20 + 3,
            ["SELECT", 5, "INSERT"],
        ),
    ):
        changes = connection.total_changes
        requests.clear()
        await tell(world, events)
        assert connection.total_changes - changes == rows, len(events)
        assert requests == asked


async def test_question_about_last_joins_reads_only_a_few_rows(world):
    """A free database can read 5 million rows a day."""
    await add_groups(world, (MAIN, CHAT), (MAIN, SECOND))
    await tell(world, joins(500, NOON - 90_000, step=60))
    connection = world.house.database.binding.connection
    plan = [x["detail"] for x in connection.execute(
        f"EXPLAIN QUERY PLAN {stats.LAST_JOINS}", ("[]",)
    )]
    # The index gives the last ones first, so nothing is sorted
    assert any("USING INDEX events_group" in x for x in plan)
    assert not [x for x in plan if "TEMP B-TREE" in x or "SCAN events" in x]


async def test_all_or_nothing_is_saved(world):
    """After an error the clock gives the same events again."""
    await add_groups(world, (MAIN, CHAT))
    # The last statement of all changes this table
    await world.sql(
        "CREATE TRIGGER broken BEFORE INSERT ON group_state "
        "BEGIN SELECT RAISE(ABORT, 'simulated'); END"
    )
    with pytest.raises(Exception, match="simulated"):
        await tell(world, joins(30))
    for table in ("stats", "group_stats", "events", "group_state", "alerts"):
        assert await world.sql(f"SELECT * FROM {table}") == [], table
    assert world.get_messages(ADMIN.id) == []
    await world.sql("DROP TRIGGER broken")
    await tell(world, joins(30))
    numbers = await get_numbers(world, "stats", "day", "bot_id")
    assert numbers["", 0] == {"joined": 30}
    assert len(world.get_messages(ADMIN.id)) == 1


# ---- raids


async def come_together(world, people):
    """They come in one minute, so the clock tells about all of them once."""
    clock = world.web.clock
    tell_additions = clock.tell_additions

    async def wait():
        pass

    clock.tell_additions = wait
    for user in people:
        await world.join(user)
    clock.tell_additions = tell_additions
    await tell_additions()


async def test_raid(world):
    await world.add_bot()
    world.telegram.log.clear()
    for minute in range(5):
        people = [person(minute * 9 + i) for i in range(9)]
        await come_together(world, people)
    [message] = world.get_messages(ADMIN.id)
    assert "Raid" in message
    assert CHAT.title not in message and str(CHAT.id) not in message
    browser = await world.sign_in(ADMIN)
    names = [x["name"] for x in (await browser.get("feed"))["events"]]
    assert names.count("raid") == 1
    assert names.count("joined") == 45
    # Slow newcomers are not a raid
    for change in (
        "UPDATE events SET time = time - 400",
        "UPDATE group_state SET raid_since = raid_since - 400",
        "DELETE FROM alerts",
    ):
        await world.sql(change)
    await come_together(world, [person(98), person(99)])
    assert len(world.get_messages(ADMIN.id)) == 1


@pytest.mark.parametrize(
    ("batches", "raids"),
    [
        ([joins(19)], []),
        ([joins(20)], [19]),
        # The time is the one of the person who is too many
        ([joins(45)], [19]),
        ([joins(5), joins(40, NOON + 60)], [74]),
        ([joins(12), joins(12, NOON + 60)], [67]),
        ([joins(12), joins(7, NOON + 60)], []),
        # It is noticed once
        ([joins(20), joins(20, NOON + 60), joins(20, NOON + 120)], [19]),
        # The last one comes in the last second of the 5 minutes, or later
        ([joins(10), joins(10, NOON + 290)], [299]),
        ([joins(10), joins(10, NOON + 291)], []),
        ([joins(10) + joins(10, NOON + 290)], [299]),
        ([joins(10) + joins(10, NOON + 291)], []),
        # The next 5 minutes begin with the next people
        ([joins(20), joins(19, NOON + 319)], [19]),
        ([joins(20), joins(20, NOON + 300)], [19, 319]),
        ([joins(5), joins(12, NOON + 400), joins(12, NOON + 460)], [467]),
        ([joins(5, NOON + x) for x in range(0, 1200, 200)], []),
        # After an error events of a long time come together
        ([joins(300, step=16)], []),
        ([joins(9, step=600) + joins(25, NOON + 6000) + joins(9, NOON + 9000)],
         [6019]),
        # The order does not matter if the clock was changed
        ([joins(10, NOON + 10) + joins(10)], [19]),
        # Each raid of such a long time is an event of its own
        ([joins(20) + joins(20, NOON + 1800)], [19, 1819]),
        ([joins(20) + joins(20, NOON + 60) + joins(20, NOON + 300)],
         [19, 319]),
        # Only people who join are counted
        ([joins(19) + [NewcomerEvent(NOON, MAIN, CHAT.id, "confirmed")] * 9],
         []),
        ([joins(9) + [NewcomerEvent(NOON, MAIN, CHAT.id, "left")] * 9,
          joins(10, NOON + 60)], []),
        # Many people before have nothing to do with it
        ([joins(40, step=600), joins(10, NOON + 30000),
          joins(10, NOON + 30060)], [30069]),
        # They come in any way, one by one too
        ([joins(1), joins(19, NOON + 60)], [78]),
        ([joins(19), joins(1, NOON + 60)], [60]),
        ([joins(7), joins(1, NOON + 60), joins(6, NOON + 120),
          joins(6, NOON + 180)], [185]),
        ([joins(1, NOON + x) for x in range(0, 60, 3)], [57]),
        # The middle of a batch is still in the 5 minutes, its end is not
        ([joins(19, step=0), joins(10, NOON + 297)], [297]),
    ],
)
async def test_what_is_a_raid(world, batches, raids):
    await add_groups(world, (MAIN, CHAT))
    for events in batches:
        await tell(world, events)
    rows = await world.sql("SELECT time FROM events WHERE name = 'raid'")
    assert [x["time"] - NOON for x in rows] == raids
    # The owner gets only one message in an hour
    messages = world.get_messages(ADMIN.id)
    assert len(messages) == bool(raids)
    assert all("Raid in one group" in x for x in messages)


@pytest.mark.parametrize(("count", "raids"), [(3, [19]), (19, [19]), (20, [])])
async def test_raid_right_after_an_update_of_the_bot(world, count, raids):
    """The first versions counted all people of the last 5 minutes there."""
    await add_groups(world, (MAIN, CHAT))
    await world.sql(
        "INSERT INTO group_state (bot_id, chat_id, raid_since, raid_joins) "
        f"VALUES ({MAIN}, {CHAT.id}, {NOON - 60}, {count})"
    )
    await tell(world, joins(45))
    rows = await world.sql("SELECT time FROM events WHERE name = 'raid'")
    assert [x["time"] - NOON for x in rows] == raids


async def test_raids_in_several_groups(world):
    await world.connect()
    await add_groups(world, (MAIN, CHAT), (MAIN, SECOND), (OWN, CHAT))
    # Together they would be a raid, but these are different groups
    await tell(world, joins(15) + joins(15, bot_id=OWN))
    assert world.get_messages(ADMIN.id) == []
    await tell(world, [
        *joins(5, NOON + 60), *joins(4, NOON + 60, bot_id=OWN),
        *joins(30, NOON + 60, chat=SECOND),
    ])
    rows = await world.sql("SELECT * FROM events WHERE name = 'raid'")
    assert {(x["bot_id"], x["chat_id"]) for x in rows} == {
        (MAIN, CHAT.id), (MAIN, SECOND.id),
    }
    assert len(rows) == 2
    [message] = world.get_messages(ADMIN.id)
    assert "Raid in 2 groups" in message


async def test_many_raids_are_one_message(world):
    """
    Somebody can make them in their own groups to hide another one. A run of
    the clock can send only a few messages.
    """
    chats = [CHAT.model_copy(update={"id": -1000 - i}) for i in range(61)]
    await add_groups(world, *((MAIN, x) for x in chats))
    await tell(world, joins(20, chat=chats[0]))
    await tell(world, [
        x for chat in chats for x in joins(20, NOON + 400, chat=chat)
    ])
    first, second = world.get_messages(ADMIN.id)
    assert "Raid in one group" in first
    # The owner knows about the first group already
    assert "Raid in 60 groups" in second
    rows = await world.sql("SELECT * FROM events WHERE name = 'raid'")
    assert len(rows) == 62
    assert len(await world.sql("SELECT * FROM alerts")) == 61


async def test_raid_is_told_again_if_telegram_did_not_answer(world):
    await add_groups(world, (MAIN, CHAT), (MAIN, SECOND))
    world.telegram.errors["SendMessage"] = TelegramNetworkError
    await tell(world, joins(20) + joins(20, chat=SECOND))
    assert await world.sql("SELECT * FROM alerts") == []
    world.telegram.errors.clear()
    world.telegram.log.clear()
    await tell(world, joins(20, NOON + 400))
    assert len(world.get_messages(ADMIN.id)) == 1


async def test_list_of_events_is_in_the_order_of_their_time(world):
    """The clock saves newcomers later than others save their events."""
    await world.add_bot()
    now = int(datetime.now(UTC).timestamp())
    await tell(world, [
        NewcomerEvent(now - 50, MAIN, CHAT.id, "joined"),
        NewcomerEvent(now + 50, MAIN, CHAT.id, "confirmed"),
    ])
    browser = await world.sign_in(ADMIN)
    for path in (GROUP, "feed"):
        names = [x["name"] for x in (await browser.get(path))["events"]]
        assert names == ["confirmed", "rights_on", "group_added", "joined"]


async def test_raid_does_not_hide_a_newer_event(world):
    """The clock saves the raid later, and the list has only 50 events."""
    await world.add_bot()
    now = int(datetime.now(UTC).timestamp())
    await world.sql(f"UPDATE events SET time = {now}")
    await tell(world, joins(60, now - 60))
    browser = await world.sign_in(ADMIN)
    for path in (GROUP, "feed", f"bots/{MAIN}"):
        events = (await browser.get(path))["events"]
        assert len(events) == 50, path
        names = [x["name"] for x in events[:3]]
        assert names == ["rights_on", "group_added", "joined"], path
        times = [x["time"] for x in events]
        assert times == sorted(times, reverse=True), path


@pytest.mark.parametrize("place", ["Telegram", "database"])
async def test_raid_that_can_not_be_told(world, monkeypatch, place):
    """The events are saved already, so they must not come again."""
    await add_groups(world, (MAIN, CHAT))
    if place == "Telegram":
        world.telegram.errors["SendMessage"] = TelegramNetworkError
    else:
        run = world.house.database.run

        async def fail(sql, *values):
            if "alerts" in sql:
                raise RuntimeError("D1")
            return await run(sql, *values)

        monkeypatch.setattr(world.house.database, "run", fail)
    await tell(world, joins(20))
    numbers = await get_numbers(world, "stats", "day", "bot_id")
    assert numbers["", 0] == {"joined": 20}
    rows = await world.sql("SELECT * FROM events WHERE name = 'raid'")
    assert len(rows) == 1


async def test_raid_without_owners_is_only_an_event(world, monkeypatch):
    """Nobody would read the message, so not one row is written for it."""
    monkeypatch.delenv("doorty_owners")
    world.house._read.clear()
    await add_groups(world, (MAIN, CHAT))
    questions = []
    run = world.house.database.run

    async def listen(sql, *values):
        questions.append(sql)
        return await run(sql, *values)

    monkeypatch.setattr(world.house.database, "run", listen)
    await tell(world, joins(20))
    assert not [x for x in questions if "alerts" in x]
    [raid] = await run("SELECT * FROM events WHERE name = 'raid'")
    assert raid["time"] == NOON + 19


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


async def test_nobody_is_an_owner_by_default(world, monkeypatch, set_time):
    monkeypatch.delenv("doorty_owners")
    world.house._read.clear()
    assert world.house.read(DashboardSettings).owners == []
    browser = await world.sign_in(ADMIN)
    assert (await browser.get("me"))["is_owner"] is False
    assert await browser.refused("GET", "overview") == (404, "not_found")
    # And nobody gets messages
    await world.add_bot()
    await add_problems(world)
    world.telegram.log.clear()
    set_time(MONDAY)
    await world.timer("dashboard.week")
    await tell(world, joins(20))
    assert world.telegram.log == []
    await world.timer("dashboard.connection")
    assert {name for _, name, _ in world.telegram.log} == {"GetWebhookInfo"}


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


async def add_problems(world, waiting=21, requests=85_000):
    """Updates are waiting, and most requests of the day are used."""
    world.telegram.webhooks[MAIN] = world.telegram.webhooks[MAIN].model_copy(
        update={"pending_update_count": waiting}
    )
    await world.sql(
        "INSERT INTO stats (day, bot_id, requests) VALUES (date('now'), 0, ?) "
        "ON CONFLICT DO UPDATE SET requests = excluded.requests",
        requests,
    )


async def test_connection_and_limit(world):
    await add_problems(world, 20, 79_999)
    await world.timer("dashboard.connection")
    assert world.get_messages(ADMIN.id) == []
    await add_problems(world, 21, 79_999)
    await world.timer("dashboard.connection")
    [message] = world.get_messages(ADMIN.id)
    assert "can't deliver" in message and "21 updates" in message
    await add_problems(world, 21, 85_000)
    await world.timer("dashboard.connection")
    await world.timer("dashboard.connection")
    assert len(world.get_messages(ADMIN.id)) == 2
    message = world.get_messages(ADMIN.id)[-1]
    assert "85% of the free" in message and "request_limit=0" in message
    # Telegram is asked only once each time
    assert len(world.telegram.of("GetWebhookInfo")) == 4


async def test_frequent_job_does_not_read_groups(world, monkeypatch):
    """With many groups it would use most rows that can be read in a day."""
    await world.add_bot()
    await add_problems(world)
    database, statements = world.house.database.binding, []
    prepare = database.prepare

    def remember(sql):
        statements.append(sql)
        return prepare(sql)

    monkeypatch.setattr(database, "prepare", remember)
    await world.timer("dashboard.connection")
    assert len(world.get_messages(ADMIN.id)) == 2
    assert statements and not [x for x in statements if "group" in x]


@pytest.mark.parametrize("problem", ["webhook", "connection", "database"])
async def test_parts_of_the_frequent_job_are_separate(world, problem):
    """A failure in one of them does not stop the others."""
    await world.sign_in(ADMIN)
    await world.sql("UPDATE sessions SET expires_at = unixepoch()")
    await add_problems(world)
    lost = {"url": "https://other.example"}
    world.telegram.webhooks[MAIN] = world.telegram.webhooks[MAIN].model_copy(
        update=lost
    )
    world.telegram.log.clear()
    if problem == "webhook":
        world.telegram.errors["GetWebhookInfo"] = TelegramNetworkError
    if problem == "connection":
        world.telegram.errors["SetWebhook"] = TelegramNetworkError
    if problem == "database":
        await world.sql("ALTER TABLE sessions RENAME TO other")
    await world.timer("dashboard.connection")
    if problem == "database":
        await world.sql("ALTER TABLE other RENAME TO sessions")
    sessions = await world.sql("SELECT * FROM sessions")
    messages = str(world.get_messages(ADMIN.id))
    is_connected = "other" not in world.telegram.webhooks[MAIN].url
    assert (
        sessions == [], is_connected, "can't deliver" in messages,
        "85%" in messages,
    ) == {
        "webhook": (True, False, False, True),
        "connection": (True, False, True, True),
        "database": (False, True, True, True),
    }[problem]


async def test_summary_of_the_week(world, set_time):
    set_time(MONDAY)
    await world.timer("dashboard.week")
    # Nothing to tell without groups
    assert world.get_messages(ADMIN.id) == []
    await world.add_bot()
    await world.add_bot(chat=SECOND, can_ban=False)
    await world.sql(
        "INSERT INTO stats (day, bot_id, joined, removed, banned) VALUES "
        "(date('now', '-1 day'), 5, 1200, 30, 4), "
        "(date('now', '-8 days'), 5, 9000, 9, 9)"
    )
    # A new job starts at once, on any day
    for now in (
        SUNDAY,
        SUNDAY + timedelta(hours=16),
        MONDAY.replace(hour=6, minute=59),
        MONDAY + timedelta(days=1),
    ):
        set_time(now)
        assert await world.timer("dashboard.week") == []
        assert world.get_messages(ADMIN.id) == [], now
    for now in (
        MONDAY.replace(hour=7), MONDAY, MONDAY.replace(hour=23, minute=59),
    ):
        set_time(now)
        assert await world.timer("dashboard.week") == []
        [message] = world.get_messages(ADMIN.id)
    assert "1,200 knocked, 34 were shown out" in message
    assert "0 new groups, 0 left" in message
    assert "Groups without the right to ban: 1." in message
    set_time(MONDAY + timedelta(days=7))
    await world.timer("dashboard.week")
    assert len(world.get_messages(ADMIN.id)) == 2


@pytest.mark.parametrize(
    ("error", "count"), [(TelegramNetworkError, 2), (TelegramForbiddenError, 1)]
)
async def test_message_is_repeated_only_later(world, error, count):
    await add_problems(world, 21, 0)
    world.telegram.errors["SendMessage"] = error
    await world.timer("dashboard.connection")
    await world.timer("dashboard.connection")
    assert len(world.get_messages(ADMIN.id)) == count


async def test_summary_is_repeated_soon(world, set_time):
    await world.add_bot()
    set_time(MONDAY)
    world.telegram.errors["SendMessage"] = TelegramNetworkError
    # The clock starts it again in 10 minutes, and not in a week
    for count in (1, 2):
        assert await world.timer("dashboard.week") == ["dashboard.week"]
        assert len(world.get_messages(ADMIN.id)) == count
    world.telegram.errors.clear()
    for _ in range(2):
        assert await world.timer("dashboard.week") == []
        assert len(world.get_messages(ADMIN.id)) == 3
    # The owner has not pressed Start: there is no sense to try again
    await world.sql("DELETE FROM alerts")
    world.telegram.errors["SendMessage"] = TelegramForbiddenError
    assert await world.timer("dashboard.week") == []


@pytest.mark.parametrize(
    ("name", "now", "expected"),
    [
        # 2026-12-30 is Wednesday
        ("connection", "2026-12-30 12:03:20", "2026-12-30 12:10:00"),
        ("connection", "2026-12-30 12:10:00", "2026-12-30 12:20:00"),
        ("groups", "2026-12-30 12:03:20", "2026-12-30 13:00:00"),
        ("cleaning", "2026-12-30 02:59:59", "2026-12-30 03:00:00"),
        ("cleaning", "2026-12-30 03:00:00", "2026-12-31 03:00:00"),
        ("week", "2026-12-30 12:03:20", "2027-01-04 07:01:00"),
        ("week", "2026-12-27 23:00:00", "2026-12-28 07:01:00"),
        ("week", "2026-12-28 07:00:59", "2026-12-28 07:01:00"),
        ("week", "2026-12-28 07:01:00", "2027-01-04 07:01:00"),
    ],
)
def test_times_of_jobs(name, now, expected):
    jobs = {x.name: x for x in Dashboard().get_jobs()}
    assert len(jobs) == 4
    now, expected = (
        datetime.fromisoformat(f"{x}+00:00").timestamp()
        for x in (now, expected)
    )
    assert jobs[f"dashboard.{name}"].get_next(now) == expected


async def test_all_jobs_together(world, set_time):
    """After a deploy on Monday all of them start at the same time."""
    await world.add_bot()
    await add_problems(world)
    set_time(MONDAY)
    assert await world.timer() == []
    texts = world.get_messages(ADMIN.id)
    assert len(texts) == 3 and "Your week" in texts[-1]


async def test_test_message(world):
    browser = await world.sign_in(ADMIN)
    await browser.call("POST", "overview/test")
    message = world.get_messages(ADMIN.id)[-1]
    # Workers Paid has no daily limit, so the bot does not promise to watch it
    assert "Messages work" in message and "limit" not in message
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

