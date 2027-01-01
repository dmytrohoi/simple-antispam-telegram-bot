import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from aiogram import types as t
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramServerError,
)

from doorty.modules.groups import GroupSettingsUpdate
from doorty.modules.newcomers import Newcomer

from .conftest import (
    ADMIN,
    CHAT,
    OTHER,
    USER,
    admin,
    left,
    member,
    restricted,
)

CONFIRM = f"verify_user:confirm:{USER.id}"
FOREVER = datetime.fromtimestamp(0, UTC)


async def join(env, chat=CHAT):
    await env.change_member(left(), member(), chat=chat)


async def test_join_and_confirm(env):
    await join(env)
    assert env.telegram.names == ["RestrictChatMember", "SendMessage"]
    assert (await env.waiting()).message_id == 77

    await env.click(CONFIRM)
    until = env.telegram.last("RestrictChatMember").until_date
    # Telegram makes limits shorter than 30 seconds permanent
    assert 55 < (until - datetime.now(UTC)).total_seconds() < 61
    assert env.telegram.names[-1] == "EditMessageText"
    assert not await env.waiting()


async def test_failed_answer_still_restores_rights(env):
    await join(env)
    env.telegram.errors["AnswerCallbackQuery"] = TelegramBadRequest
    await env.click(CONFIRM)
    assert "RestrictChatMember" in env.telegram.names


async def test_wrong_user_cannot_confirm(env):
    await join(env)
    await env.click(CONFIRM, user=OTHER)
    assert env.telegram.names == ["AnswerCallbackQuery"]
    assert await env.waiting()


async def test_fake_click_does_not_touch_another_message(env):
    await join(env)
    fake = f"verify_user:confirm:{OTHER.id}"
    await env.click(fake, user=OTHER, button=CONFIRM)
    assert env.telegram.names == ["AnswerCallbackQuery"]
    assert await env.waiting()


async def test_rejoining_does_not_lift_a_mute_of_an_admin(env):
    await env.change_member(restricted(False, until_date=FOREVER), restricted())
    assert env.telegram.names == []
    assert not await env.waiting()


async def test_added_by_somebody_is_not_banned(env):
    await env.groups.change(CHAT.id, GroupSettingsUpdate(timeout_action="ban"))
    await env.change_member(left(), member(), by=OTHER)
    await env.timeout()
    assert "UnbanChatMember" in env.telegram.names
    assert "BanChatMember" not in env.telegram.names


async def test_limit_before_joining_is_not_made_shorter(env):
    # Telegram counts whole seconds
    end = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=30)
    await env.change_member(restricted(False, until_date=end), restricted())
    assert env.telegram.last("RestrictChatMember").until_date >= end
    assert await env.waiting()


async def test_short_limit_before_joining_is_not_lifted(env):
    end = datetime.now(UTC) + timedelta(minutes=3)
    await env.change_member(restricted(False, until_date=end), restricted())
    assert env.telegram.names == ["RestrictChatMember", "SendMessage"]
    await env.click(CONFIRM)
    assert "RestrictChatMember" not in env.telegram.names
    assert "will be granted" in env.telegram.last("EditMessageText").text


async def test_wrong_words_about_the_limit_do_not_stop_a_member(env):
    env.settings.text_templates.additional_text_for_permissions = "{when}"
    end = datetime.now(UTC) + timedelta(minutes=3)
    await env.change_member(restricted(False, until_date=end), restricted())
    await env.click(CONFIRM)
    assert "will be granted" in env.telegram.last("EditMessageText").text
    assert not await env.waiting()


async def test_wrong_words_in_other_texts_lose_no_message(env):
    texts, telegram = env.settings.text_templates, env.telegram
    for name in (
        "invited_by_admin_text",
        "invited_not_by_admin_text",
        "settings_text",
        "confirmed_member_text",
        "kicked_user_text",
        "kick_user_error_text",
        "user_left_text",
    ):
        setattr(texts, name, "{when}")
    me = {"me": True, "by": ADMIN}

    await env.change_member(left(env.me), admin(env.me), **me)
    assert "I will start" in telegram.last("SendMessage").text
    await env.write("/settings")
    assert "Settings of this group" in telegram.last("SendMessage").text

    await join(env)
    await env.click(CONFIRM)
    assert "You are now a member" in telegram.last("EditMessageText").text

    await join(env)
    await env.timeout()
    assert "has been kicked" in telegram.last("EditMessageText").text

    await join(env)
    telegram.errors["UnbanChatMember"] = TelegramBadRequest
    await env.timeout()
    assert "Failed to kick" in telegram.last("SendMessage").text
    telegram.errors.clear()

    await join(env)
    telegram.errors["DeleteMessage"] = TelegramBadRequest
    await env.change_member(member(), left())
    assert "has left" in telegram.last("EditMessageText").text

    env.settings.administrators = [42]
    await env.change_member(
        left(env.me), admin(env.me), me=True, by=ADMIN
    )
    assert "I can't start" in telegram.last("SendMessage").text


async def test_expired_limit_does_not_matter(env):
    end = datetime.now(UTC) - timedelta(minutes=3)
    await env.change_member(restricted(False, until_date=end), member())
    await env.click(CONFIRM)
    assert "RestrictChatMember" in env.telegram.names


@pytest.mark.parametrize(
    "until_date",
    [FOREVER, datetime.now(UTC) + timedelta(days=2)],
)
async def test_mute_of_an_admin_while_waiting(env, until_date):
    await join(env)
    env.telegram.members[USER.id] = restricted(until_date=until_date)
    # A removal would delete the mute too
    await env.timeout()
    assert env.telegram.names == ["GetChatMember", "DeleteMessage"]
    assert not await env.waiting()

    await join(env)
    env.telegram.members[USER.id] = restricted(until_date=until_date)
    await env.click(CONFIRM)
    assert "RestrictChatMember" not in env.telegram.names
    assert "will be granted" not in env.telegram.last("EditMessageText").text


async def test_old_button_does_not_lift_a_mute(env):
    env.telegram.members[USER.id] = restricted(until_date=FOREVER)
    await env.click(CONFIRM)
    assert "RestrictChatMember" not in env.telegram.names


async def test_mute_stays_if_rights_are_not_known(env):
    await join(env)
    env.telegram.errors["GetChatMember"] = TelegramServerError
    await env.click(CONFIRM)
    assert "RestrictChatMember" not in env.telegram.names
    assert "will be granted" in env.telegram.last("EditMessageText").text


async def test_rejected_welcome_keeps_the_check(env):
    env.telegram.errors["SendMessage"] = TelegramBadRequest
    await join(env)
    assert env.telegram.names.count("SendMessage") == 1
    assert (await env.waiting()).message_id is None


async def test_welcome_is_retried(env):
    env.telegram.errors["SendMessage"] = TelegramNetworkError
    await join(env)
    assert env.telegram.names.count("SendMessage") == 3
    assert await env.waiting()

    env.telegram.errors.clear()
    await env.change_member(restricted(), restricted(False))
    assert env.telegram.names == []
    assert not await env.waiting()


async def test_leaving_deletes_the_message(env):
    await join(env)
    await env.change_member(restricted(), restricted(False))
    assert env.telegram.names == ["DeleteMessage"]
    assert not await env.waiting()


async def test_own_removal_is_ignored(env):
    await join(env)
    await env.change_member(restricted(), left(), by=env.me)
    assert env.telegram.names == []
    assert await env.waiting()


@pytest.mark.parametrize(
    ("action", "message_id", "method"),
    [
        ("remove", 77, "UnbanChatMember"),
        ("ban", 77, "BanChatMember"),
        # The button was never sent, so it is not their fault
        ("ban", None, "UnbanChatMember"),
    ],
)
async def test_timeout(env, action, message_id, method):
    await env.groups.change(CHAT.id, GroupSettingsUpdate(timeout_action=action))
    await join(env)
    env.telegram.members[USER.id] = restricted()
    await env.timeout(message_id=message_id)
    assert env.telegram.names[:2] == ["GetChatMember", method]
    assert not await env.waiting()


async def test_timeout_in_basic_group(env):
    chat = t.Chat(id=-100200300, type="group", title="Basic")
    await join(env, chat)
    env.telegram.members[USER.id] = member()
    await env.timeout(chat)
    # Telegram does not have unbanChatMember in basic groups
    assert "BanChatMember" in env.telegram.names
    assert not await env.waiting(chat)


async def test_refused_removal_is_reported_once(env):
    await join(env)
    env.telegram.members[USER.id] = restricted()
    env.telegram.errors["UnbanChatMember"] = TelegramBadRequest
    await env.timeout()
    assert env.telegram.names[-1] == "SendMessage"
    assert not await env.waiting()


@pytest.mark.parametrize("method", ["GetChatMember", "UnbanChatMember"])
async def test_temporary_error_is_retried(env, method):
    await join(env)
    env.telegram.members[USER.id] = restricted()
    env.telegram.errors[method] = TelegramServerError
    await env.timeout()
    assert "SendMessage" not in env.telegram.names
    assert await env.waiting()


def during(env, monkeypatch, name, action):
    """Something happens before the bot has the answer of Telegram."""
    make_request = env.telegram.make_request

    async def request(bot, method, timeout=None):
        if type(method).__name__ == name:
            await action()
        return await make_request(bot, method, timeout)

    monkeypatch.setattr(env.telegram, "make_request", request)


@pytest.mark.parametrize(
    ("method", "is_refused", "result"),
    [
        ("GetChatMember", True, "failed"),
        ("UnbanChatMember", False, "removed"),
        ("UnbanChatMember", True, "failed"),
    ],
)
async def test_who_comes_again_during_the_removal_waits_again(
    env, monkeypatch, method, is_refused, result
):
    await join(env)
    env.telegram.members[USER.id] = restricted()
    if is_refused:
        env.telegram.errors[method] = TelegramBadRequest
    again = Newcomer(CHAT.id, USER.id, joined_at=5)
    during(
        env, monkeypatch, method, lambda: env.newcomers.start(again, 5)
    )
    await env.timeout()
    assert method in env.telegram.names
    assert await env.waiting() == again
    assert env.events.names[-1] == result


async def test_button_for_somebody_who_has_left_is_deleted(env, monkeypatch):
    during(
        env, monkeypatch, "SendMessage",
        lambda: env.newcomers.take(CHAT.id, USER.id),
    )
    await join(env)
    assert env.telegram.names[-1] == "DeleteMessage"
    assert not await env.waiting()


async def test_already_gone(env):
    await join(env)
    env.telegram.members[USER.id] = restricted(False)
    await env.timeout()
    assert env.telegram.names == ["GetChatMember", "DeleteMessage"]
    assert not await env.waiting()


async def test_repeated_update_does_not_send_a_second_button(env):
    date = datetime.now(UTC)
    await env.change_member(left(), member(), date=date)
    await env.change_member(left(), member(), date=date)
    assert env.telegram.names == []
    # The person left and came again
    await env.change_member(
        left(), member(), date=date + timedelta(seconds=9)
    )
    assert env.telegram.names == ["RestrictChatMember", "SendMessage"]


async def test_late_update_does_not_mute_forever(env):
    # Telegram makes a limit that ends in the past permanent
    late = datetime.now(UTC) - timedelta(hours=2)
    await env.change_member(left(), member(), date=late)
    until = env.telegram.last("RestrictChatMember").until_date
    assert until > datetime.now(UTC) + timedelta(minutes=6)
    await env.click(CONFIRM)
    assert "RestrictChatMember" in env.telegram.names


async def test_press_during_the_removal(env):
    await join(env)
    env.telegram.members[USER.id] = restricted()
    newcomer = await env.waiting()
    get_chat_member = env.telegram.make_request

    async def slow(bot, method, timeout=None):
        answer = await get_chat_member(bot, method, timeout)
        if type(method).__name__ == "GetChatMember":
            await env.newcomers.forget(CHAT.id, USER.id)
        return answer

    env.telegram.make_request = slow
    await env.remove(newcomer)
    assert "UnbanChatMember" not in env.telegram.names
    assert "BanChatMember" not in env.telegram.names


async def test_additions_know_what_happened(env):
    await join(env)
    assert env.events.names == ["joined"]
    await env.click(CONFIRM)
    assert env.events.names == ["confirmed"]
    # The button is already pressed
    await env.click(CONFIRM)
    assert env.events.names == []

    await join(env)
    await env.change_member(restricted(), restricted(False))
    assert env.events.names == ["left"]

    env.telegram.members[USER.id] = restricted()
    for action, name in (("remove", "removed"), ("ban", "banned")):
        await env.groups.change(
            CHAT.id, GroupSettingsUpdate(timeout_action=action)
        )
        await join(env)
        await env.timeout()
        assert env.events.names == [name]

    await join(env)
    env.telegram.errors["BanChatMember"] = TelegramBadRequest
    await env.timeout()
    assert env.events.names == ["failed"]


async def test_join_that_stopped_before_the_button(env):
    # The bot was stopped after it had saved the person
    date = datetime.now(UTC)
    newcomer = Newcomer(CHAT.id, USER.id, joined_at=int(date.timestamp()))
    await env.newcomers.save(newcomer, 5)
    await env.change_member(left(), member(), date=date)
    assert env.telegram.names == ["RestrictChatMember", "SendMessage"]
    assert (await env.waiting()).message_id


async def test_repeated_update_while_the_button_is_sent(env):
    date = datetime.now(UTC)
    request = env.telegram.make_request

    async def slow(bot, method, timeout=None):
        await asyncio.sleep(0.05)
        return await request(bot, method, timeout)

    env.telegram.make_request = slow
    await asyncio.gather(
        *(env.change_member(left(), member(), date=date) for _ in range(3))
    )
    assert env.telegram.names.count("SendMessage") == 1


async def test_new_administrator_is_not_removed(env):
    await join(env)
    env.telegram.members[USER.id] = admin(USER)
    await env.timeout()
    assert env.telegram.names == ["GetChatMember", "DeleteMessage"]
    assert not await env.waiting()
    # They have not left
    assert env.events.names == []


async def test_time_that_started_again_during_the_removal(env):
    # The button was sent late, when the first time was already over
    await env.newcomers.save(Newcomer(CHAT.id, USER.id), 0)
    env.telegram.members[USER.id] = restricted()
    request = env.telegram.make_request

    async def slow(bot, method, timeout=None):
        await env.newcomers.save(Newcomer(CHAT.id, USER.id, 77), 5)
        return await request(bot, method, timeout)

    env.telegram.make_request = slow
    await env.remove(Newcomer(CHAT.id, USER.id))
    assert env.telegram.names == ["GetChatMember"]
    assert (await env.waiting()).message_id == 77


async def test_additions_hear_everything_once_and_in_order(env):
    env.telegram.errors["SendMessage"] = TelegramServerError
    await join(env)
    assert env.events.names == ["joined"]
    joined_at = (await env.waiting()).joined_at
    # The button was not sent, and Telegram repeats the update
    env.telegram.errors.clear()
    await env.change_member(
        left(), member(), date=datetime.fromtimestamp(joined_at, UTC)
    )
    assert env.telegram.names == ["RestrictChatMember", "SendMessage"]
    assert env.events.names == []
