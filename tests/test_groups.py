from datetime import timedelta

import pytest
from aiogram import types as t

from doorty.config import ApplicationSettings
from doorty.config.models.telegram import TelegramConfig
from doorty.modules.groups.models import GroupSettingsUpdate

from .conftest import (
    ADMIN,
    CHAT,
    OTHER,
    admin,
    left,
    make_message,
    member,
)

UKRAINIAN = ADMIN.model_copy(update={"language_code": "uk"})


async def add_bot(env, by=ADMIN, can_ban=True, chat=CHAT):
    await env.change_member(
        left(env.me), admin(env.me, can_ban), by=by, chat=chat, me=True
    )


async def test_added_with_rights(env):
    await add_bot(env)
    assert env.telegram.names == ["GetChatAdministrators", "SendMessage"]
    assert "I will start" in env.telegram.last("SendMessage").text
    assert env.groups.find_by_admin(ADMIN.id, 10) == [CHAT.id]
    assert env.groups.get(CHAT.id).title == "Group"


async def test_added_without_rights_then_promoted(env):
    await env.change_member(
        left(env.me), member(env.me), by=ADMIN, me=True
    )
    assert "Ban users" in env.telegram.last("SendMessage").text
    await env.change_member(
        member(env.me), admin(env.me), by=ADMIN, me=True
    )
    assert "I will start" in env.telegram.last("SendMessage").text
    await env.change_member(
        admin(env.me), admin(env.me), by=ADMIN, me=True
    )
    assert "SendMessage" not in env.telegram.names
    await env.change_member(
        admin(env.me), admin(env.me, False), by=ADMIN, me=True
    )
    assert "Ban users" in env.telegram.last("SendMessage").text


async def test_private_bot_leaves_strangers(env, monkeypatch):
    monkeypatch.setenv("doorty_administrators", "42")
    await add_bot(env)
    assert env.telegram.names == ["SendMessage", "LeaveChat"]
    assert env.groups.find_by_admin(ADMIN.id, 10) == []


async def test_bot_leaves_channels(env):
    channel = t.Chat(id=-1009, type="channel", title="News")
    await add_bot(env, chat=channel)
    assert env.telegram.names == ["LeaveChat"]


async def test_removed_bot_forgets_the_group(env):
    await add_bot(env)
    env.groups.change(CHAT.id, GroupSettingsUpdate(remove_user_after=9))
    await env.change_member(left(), member())
    assert env.job()
    await env.change_member(
        admin(env.me), left(env.me), by=ADMIN, me=True
    )
    assert not env.job()
    assert env.groups.get(CHAT.id).remove_user_after == 5
    assert env.groups.find_by_admin(ADMIN.id, 10) == []


async def test_language_of_the_person_who_adds(env, monkeypatch):
    await add_bot(env, by=UKRAINIAN)
    assert "Починаю" in env.telegram.last("SendMessage").text

    await env.change_member(
        admin(env.me), left(env.me), by=ADMIN, me=True
    )
    # Own texts of the bot are in one language, do not replace them
    monkeypatch.setenv("doorty_text_templates__confirm_button_text", "Hey")
    await add_bot(env, by=UKRAINIAN)
    assert "I will start" in env.telegram.last("SendMessage").text


async def test_settings_command(env):
    await env.write("/settings", user=OTHER)
    assert env.telegram.names == ["GetChatMember"]

    await env.write("/settings")
    message = env.telegram.last("SendMessage")
    assert "5 min" in message.text
    buttons = [y for x in message.reply_markup.inline_keyboard for y in x]
    assert all(len(x.callback_data.encode()) <= 64 for x in buttons)
    assert [x.text for x in buttons if "✅" in x.text] == [
        "✅ 5",
        "✅ Remove, can rejoin",
        "✅ English",
    ]


async def test_anonymous_admin_and_channel(env):
    bot_user = t.User(id=1087968824, is_bot=True, first_name="Group")
    await env.write("/settings", user=bot_user, sender_chat=CHAT)
    assert env.telegram.names == ["SendMessage"]
    channel = t.Chat(id=-1009, type="channel", title="News")
    await env.write("/settings", user=bot_user, sender_chat=channel)
    assert env.telegram.names == []


async def test_settings_buttons(env):
    await env.click("settings:remove_user_after:10", user=ADMIN)
    await env.click("settings:timeout_action:ban", user=ADMIN)
    await env.click("settings:language:uk", user=ADMIN)
    assert "Заблокувати" in env.telegram.last("EditMessageText").text
    group = env.groups.get(CHAT.id)
    assert (group.remove_user_after, group.timeout_action) == (10, "ban")

    await env.click("settings:language:uk", user=ADMIN)
    assert "EditMessageText" not in env.telegram.names
    await env.click("settings:close:", user=ADMIN)
    assert env.telegram.names[-1] == "DeleteMessage"


async def test_group_time_is_used(env):
    env.groups.change(CHAT.id, GroupSettingsUpdate(remove_user_after=10))
    await env.change_member(left(), member())
    assert env.job().trigger.interval == timedelta(minutes=10)


@pytest.mark.parametrize(
    ("data", "user"),
    [
        ("settings:remove_user_after:10", OTHER),
        ("settings:remove_user_after:0", ADMIN),
        ("settings:remove_user_after:99999", ADMIN),
        ("settings:timeout_action:x", ADMIN),
        ("settings:chat_id:5", ADMIN),
    ],
)
async def test_wrong_settings_buttons(env, data, user):
    before = env.groups.get(CHAT.id)
    await env.click(data, user=user)
    assert env.telegram.names == ["GetChatMember", "AnswerCallbackQuery"]
    assert env.groups.get(CHAT.id) == before


async def test_admin_without_ban_right(env):
    env.telegram.members[OTHER.id] = admin(OTHER, can_ban=False)
    await env.click("settings:timeout_action:ban", user=OTHER)
    assert env.groups.get(CHAT.id).timeout_action == "remove"


async def test_time_from_the_link(env):
    await env.write("/start@test_bot m10")
    assert env.groups.get(CHAT.id).remove_user_after == 10
    for text, user in (("m99", ADMIN), ("x", ADMIN), ("m20", OTHER)):
        await env.write(f"/start@test_bot {text}", user=user)
        assert env.groups.get(CHAT.id).remove_user_after == 10


async def test_anonymous_admin_only_sees_settings_from_the_link(env):
    # Nobody knows if they can ban users
    bot_user = t.User(id=1087968824, is_bot=True, first_name="Group")
    await env.write("/start@test_bot m1", user=bot_user, sender_chat=CHAT)
    assert "5 min" in env.telegram.last("SendMessage").text
    assert env.groups.get(CHAT.id).remove_user_after == 5


async def test_group_becomes_supergroup(env):
    old = t.Chat(id=-55, type="group", title="Old")
    await add_bot(env, chat=old)
    env.groups.change(old.id, GroupSettingsUpdate(remove_user_after=9))
    await env.feed(message=make_message(old, migrate_to_chat_id=CHAT.id))
    assert env.groups.get(CHAT.id).remove_user_after == 9
    assert env.groups.find_by_admin(ADMIN.id, 10) == [CHAT.id]
    assert env.groups.get(old.id).title == ""


async def test_new_administrator_is_remembered(env):
    await add_bot(env)
    await env.change_member(member(OTHER), admin(OTHER), by=ADMIN)
    assert env.groups.find_by_admin(OTHER.id, 10) == [CHAT.id]
    await env.change_member(admin(OTHER), member(OTHER), by=ADMIN)
    assert env.groups.find_by_admin(OTHER.id, 10) == []


async def test_private_start(env, monkeypatch):
    chat = t.Chat(id=ADMIN.id, type="private")
    await env.write("/start", chat=chat, user=UKRAINIAN)
    message = env.telegram.last("SendMessage")
    assert "Вітаю" in message.text
    url = message.reply_markup.inline_keyboard[0][0].url
    assert url == (
        "https://t.me/test_bot?startgroup&admin=restrict_members"
    )
    monkeypatch.setenv("doorty_administrators", "42")
    await env.write("/start", chat=chat)
    assert env.telegram.last("SendMessage").reply_markup is None


async def test_ordinary_messages_are_ignored(env):
    await env.feed(message=make_message(text="hello"))
    assert env.telegram.names == []


def test_ukrainian_texts_are_complete():
    from doorty.config.models.templates_uk import UKRAINIAN_TEMPLATES as uk

    english = ApplicationSettings().text_templates
    assert uk.model_fields_set == set(type(english).model_fields)
    values = {k: k for k in ("user", "access_dt", "minutes", "action")}
    for name in type(english).model_fields:
        getattr(uk, name).format(**values)
        for key in values:
            in_uk = f"{{{key}}}" in getattr(uk, name)
            in_english = f"{{{key}}}" in getattr(english, name)
            # These two do not have to name a person in the translation
            assert in_uk == in_english


@pytest.mark.parametrize("address", ["https://a.example", "https://a.example/"])
def test_slash_at_the_end_of_the_address_is_ignored(address):
    config = TelegramConfig(
        token="1:a", webhook_secret_token="secret", webhook_base_url=address
    )
    assert config.webhook_url == "https://a.example/doorty/webhook"
