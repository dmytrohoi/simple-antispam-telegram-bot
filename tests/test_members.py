from datetime import UTC, datetime, timedelta

import pytest
from aiogram import types as t
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramServerError,
)

from doorty.modules.groups.models import GroupSettingsUpdate

from .conftest import CHAT, OTHER, USER, left, member, restricted

CONFIRM = f"verify_user:confirm:{USER.id}"
FOREVER = datetime.fromtimestamp(0, UTC)


async def join(env, chat=CHAT):
    await env.change_member(left(), member(), chat=chat)


async def test_join_and_confirm(env):
    await join(env)
    assert env.telegram.names == ["RestrictChatMember", "SendMessage"]
    assert env.job().kwargs["message_id"] == 77

    await env.click(CONFIRM)
    until = env.telegram.last("RestrictChatMember").until_date
    # Telegram makes limits shorter than 30 seconds permanent
    assert 55 < (until - datetime.now(UTC)).total_seconds() < 61
    assert env.telegram.names[-1] == "EditMessageText"
    assert not env.job()


async def test_failed_answer_still_restores_rights(env):
    await join(env)
    env.telegram.errors["AnswerCallbackQuery"] = TelegramBadRequest
    await env.click(CONFIRM)
    assert "RestrictChatMember" in env.telegram.names


async def test_wrong_user_cannot_confirm(env):
    await join(env)
    await env.click(CONFIRM, user=OTHER)
    assert env.telegram.names == ["AnswerCallbackQuery"]
    assert env.job()


async def test_fake_click_does_not_touch_another_message(env):
    await join(env)
    fake = f"verify_user:confirm:{OTHER.id}"
    await env.click(fake, user=OTHER, button=CONFIRM)
    assert env.telegram.names == ["AnswerCallbackQuery"]
    assert env.job()


async def test_rejoining_does_not_lift_a_mute_of_an_admin(env):
    await env.change_member(restricted(False, until_date=FOREVER), restricted())
    assert env.telegram.names == []
    assert not env.job()


async def test_added_by_somebody_is_not_banned(env):
    env.groups.change(CHAT.id, GroupSettingsUpdate(timeout_action="ban"))
    await env.change_member(left(), member(), by=OTHER)
    await env.timeout(**env.job().kwargs)
    assert "UnbanChatMember" in env.telegram.names
    assert "BanChatMember" not in env.telegram.names


async def test_limit_before_joining_is_not_made_shorter(env):
    # Telegram counts whole seconds
    end = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=30)
    await env.change_member(restricted(False, until_date=end), restricted())
    assert env.telegram.last("RestrictChatMember").until_date >= end
    assert env.job()


async def test_short_limit_before_joining_is_not_lifted(env):
    end = datetime.now(UTC) + timedelta(minutes=3)
    await env.change_member(restricted(False, until_date=end), restricted())
    assert env.telegram.names == ["RestrictChatMember", "SendMessage"]
    await env.click(CONFIRM)
    assert "RestrictChatMember" not in env.telegram.names
    assert "will be granted" in env.telegram.last("EditMessageText").text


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
    assert not env.job()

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
    assert env.job().kwargs["message_id"] is None


async def test_welcome_is_retried(env):
    env.telegram.errors["SendMessage"] = TelegramNetworkError
    await join(env)
    assert env.telegram.names.count("SendMessage") == 3
    assert env.job()

    env.telegram.errors.clear()
    await env.change_member(restricted(), restricted(False))
    assert env.telegram.names == []
    assert not env.job()


async def test_leaving_deletes_the_message(env):
    await join(env)
    await env.change_member(restricted(), restricted(False))
    assert env.telegram.names == ["DeleteMessage"]
    assert not env.job()


async def test_own_removal_is_ignored(env):
    await join(env)
    await env.change_member(restricted(), left(), by=env.me)
    assert env.telegram.names == []
    assert env.job()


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
    env.groups.change(CHAT.id, GroupSettingsUpdate(timeout_action=action))
    await join(env)
    env.telegram.members[USER.id] = restricted()
    await env.timeout(message_id=message_id)
    assert env.telegram.names[:2] == ["GetChatMember", method]
    assert not env.job()


async def test_timeout_in_basic_group(env):
    chat = t.Chat(id=-100200300, type="group", title="Basic")
    await join(env, chat)
    env.telegram.members[USER.id] = member()
    await env.timeout(chat)
    # Telegram does not have unbanChatMember in basic groups
    assert "BanChatMember" in env.telegram.names
    assert not env.job(chat)


async def test_refused_removal_is_reported_once(env):
    await join(env)
    env.telegram.members[USER.id] = restricted()
    env.telegram.errors["UnbanChatMember"] = TelegramBadRequest
    await env.timeout()
    assert env.telegram.names[-1] == "SendMessage"
    assert not env.job()


@pytest.mark.parametrize("method", ["GetChatMember", "UnbanChatMember"])
async def test_temporary_error_is_retried(env, method):
    await join(env)
    env.telegram.members[USER.id] = restricted()
    env.telegram.errors[method] = TelegramServerError
    await env.timeout()
    assert "SendMessage" not in env.telegram.names
    assert env.job()


async def test_already_gone(env):
    await join(env)
    env.telegram.members[USER.id] = restricted(False)
    await env.timeout()
    assert env.telegram.names == ["GetChatMember", "DeleteMessage"]
    assert not env.job()
