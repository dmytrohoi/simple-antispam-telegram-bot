import contextlib
import re

import pytest
from aiogram import types as t
from aiogram.exceptions import TelegramBadRequest, TelegramServerError
from pydantic import ValidationError

from doorty.config import Settings
from doorty.config.models.telegram import TelegramConfig
from doorty.modules.bot.setup import set_up
from doorty.modules.groups import GroupSettingsUpdate

from .conftest import (
    ADMIN,
    CHAT,
    OTHER,
    USER,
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
    assert env.telegram.names == ["SendMessage"]
    assert "I will start" in env.telegram.last("SendMessage").text
    assert (await env.groups.get(CHAT.id)).title == "Group"
    assert env.events.names == ["group_added", "rights"]
    assert env.events.events[-1].is_on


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


async def test_private_bot_leaves_strangers(env):
    env.settings.administrators = [42]
    await add_bot(env)
    assert env.telegram.names == ["SendMessage", "LeaveChat"]
    assert not await env.groups.is_known(CHAT.id)
    # It was never there for additions
    await env.change_member(admin(env.me), left(env.me), by=env.me, me=True)
    assert env.events.names == []


@pytest.mark.parametrize(
    ("value", "allowed"),
    [
        (None, []),
        ("", []),
        (" , ", []),
        ("555", [USER]),
        ("1, 555,", [ADMIN, USER]),
        ("*", [ADMIN, USER]),
        ("1,*", [ADMIN, USER]),
    ],
)
async def test_who_can_add_the_bot(env, monkeypatch, value, allowed):
    monkeypatch.delenv("doorty_administrators")
    if value is not None:
        monkeypatch.setenv("doorty_administrators", value)
    env.settings.administrators = Settings().administrators
    for user in (ADMIN, USER):
        await add_bot(env, by=user)
        is_added = await env.groups.is_known(CHAT.id)
        assert is_added is (user in allowed)
        assert ("LeaveChat" in env.telegram.names) is not is_added
        await env.groups.delete(CHAT.id)
        # The button to add the bot is only for them too
        await env.write(
            "/start", chat=t.Chat(id=user.id, type="private"), user=user
        )
        buttons = get_buttons(env.telegram.last("SendMessage"))
        assert ("Add to my group" in buttons) is is_added
    assert not env.door.can_add(None) or value in ("*", "1,*")


async def test_group_stays_if_nobody_can_add_the_bot_now(env):
    await add_bot(env)
    env.settings.administrators = []
    await env.change_member(
        admin(env.me), admin(env.me, False), by=ADMIN, me=True
    )
    assert "LeaveChat" not in env.telegram.names
    await env.write("/settings")
    assert "SendMessage" in env.telegram.names


async def test_bot_leaves_channels(env):
    channel = t.Chat(id=-1009, type="channel", title="News")
    await add_bot(env, chat=channel)
    assert env.telegram.names == ["LeaveChat"]


async def test_removed_bot_forgets_the_group(env):
    await add_bot(env)
    await env.groups.change(CHAT.id, GroupSettingsUpdate(remove_user_after=9))
    await env.change_member(left(), member())
    assert await env.waiting()
    await env.change_member(
        admin(env.me), left(env.me), by=ADMIN, me=True
    )
    assert not await env.waiting()
    assert (await env.groups.get(CHAT.id)).remove_user_after == 5
    assert not await env.groups.is_known(CHAT.id)
    assert env.events.names == ["group_removed"]


async def test_language_of_the_person_who_adds(env):
    await add_bot(env, by=UKRAINIAN)
    assert "Починаю" in env.telegram.last("SendMessage").text

    await env.change_member(
        admin(env.me), left(env.me), by=ADMIN, me=True
    )
    # Own texts of the bot are in one language, do not replace them
    env.settings.text_templates.confirm_button_text = "Hey"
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
    group = await env.groups.get(CHAT.id)
    assert (group.remove_user_after, group.timeout_action) == (10, "ban")

    await env.click("settings:language:uk", user=ADMIN)
    assert "EditMessageText" not in env.telegram.names
    await env.click("settings:close:", user=ADMIN)
    assert env.telegram.names[-1] == "DeleteMessage"


async def test_settings_show_a_change_after_a_late_press(env):
    env.telegram.errors["AnswerCallbackQuery"] = TelegramBadRequest
    await env.click("settings:timeout_action:ban", user=ADMIN)
    assert env.telegram.names[-1] == "EditMessageText"
    await env.click("settings:close:", user=ADMIN)
    assert env.telegram.names[-1] == "DeleteMessage"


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
    before = await env.groups.get(CHAT.id)
    await env.click(data, user=user)
    assert env.telegram.names == ["GetChatMember", "AnswerCallbackQuery"]
    assert await env.groups.get(CHAT.id) == before


async def test_admin_without_ban_right(env):
    env.telegram.members[OTHER.id] = admin(OTHER, can_ban=False)
    await env.click("settings:timeout_action:ban", user=OTHER)
    assert (await env.groups.get(CHAT.id)).timeout_action == "remove"


async def test_time_from_the_link(env):
    await env.write("/start@test_bot m10")
    assert (await env.groups.get(CHAT.id)).remove_user_after == 10
    for text, user in (("m99", ADMIN), ("x", ADMIN), ("m20", OTHER)):
        await env.write(f"/start@test_bot {text}", user=user)
        assert (await env.groups.get(CHAT.id)).remove_user_after == 10


async def test_anonymous_admin_only_sees_settings_from_the_link(env):
    # Nobody knows if they can ban users
    bot_user = t.User(id=1087968824, is_bot=True, first_name="Group")
    await env.write("/start@test_bot m1", user=bot_user, sender_chat=CHAT)
    assert "5 min" in env.telegram.last("SendMessage").text
    assert (await env.groups.get(CHAT.id)).remove_user_after == 5


async def test_group_becomes_supergroup(env):
    old = t.Chat(id=-55, type="group", title="Old")
    await add_bot(env, chat=old)
    await env.groups.change(old.id, GroupSettingsUpdate(remove_user_after=9))
    await env.feed(message=make_message(old, migrate_to_chat_id=CHAT.id))
    assert (await env.groups.get(CHAT.id)).remove_user_after == 9
    assert not await env.groups.is_known(old.id)
    [event] = env.events.events
    assert (event.name, event.chat_id) == ("group_moved", old.id)
    assert event.new_chat_id == CHAT.id


async def test_additions_know_about_new_administrators(env):
    await env.change_member(member(OTHER), admin(OTHER), by=ADMIN)
    [event] = env.events.events
    assert (event.name, event.user_id, event.is_on) == ("admin", OTHER.id, True)
    await env.change_member(admin(OTHER), member(OTHER), by=ADMIN)
    [event] = env.events.events
    assert (event.name, event.user_id, event.is_on) == (
        "admin",
        OTHER.id,
        False,
    )


async def test_settings_in_a_group_that_is_not_saved(env):
    # After an update from the first version, or a move to another platform
    env.settings.administrators = [42]
    await env.write("/settings")
    assert "SendMessage" in env.telegram.names
    assert await env.groups.is_known(CHAT.id)


PRIVATE = t.Chat(id=ADMIN.id, type="private")


def get_buttons(message):
    """Texts of the buttons under a message."""
    rows = message.reply_markup.inline_keyboard if message.reply_markup else []
    return [button.text for row in rows for button in row]


@pytest.mark.parametrize(
    ("language", "texts", "buttons", "done"),
    [
        (
            "uk",
            ("Стук-стук", "Вітаємо, <a", "&lt;b&gt;</a>!"),
            ["Я не бот", "Додати до групи"],
            ("Двері відчинено", "мовчить 5 хв", "/settings"),
        ),
        (
            "de",
            ("Knock, knock", "Welcome, <a", "&lt;b&gt;</a>!"),
            ["I'm not a bot", "Add to my group"],
            ("The door is open", "for 5 min", "/settings"),
        ),
    ],
)
async def test_everybody_can_try_the_door(env, language, texts, buttons, done):
    user = ADMIN.model_copy(
        update={"first_name": "<b>", "language_code": language}
    )
    await env.write("/start", chat=PRIVATE, user=user)
    message = env.telegram.last("SendMessage")
    assert all(x in message.text for x in texts), message.text
    assert get_buttons(message) == buttons
    trial, add = message.reply_markup.inline_keyboard
    assert add[0].url == (
        "https://t.me/test_bot?startgroup&admin=restrict_members"
    )
    assert env.events.names == ["started"]

    await env.click(trial[0].callback_data, user, PRIVATE)
    assert sorted(set(env.telegram.names) - {"GetMe"}) == [
        "AnswerCallbackQuery", "EditMessageText"
    ]
    message = env.telegram.last("EditMessageText")
    assert all(x in message.text for x in done), message.text
    assert get_buttons(message) == buttons[1:]
    assert env.events.names == []


async def test_door_without_the_right_to_add(env):
    env.settings.administrators = [42]
    await env.write("/start", chat=PRIVATE)
    assert get_buttons(env.telegram.last("SendMessage")) == ["I'm not a bot"]
    await env.click("trial", ADMIN, PRIVATE)
    message = env.telegram.last("EditMessageText")
    assert message.reply_markup is None
    assert "The door is open" in message.text
    assert "Add me" not in message.text


@pytest.mark.parametrize(
    ("chat", "button"),
    # The button is pressed twice, or it was never there
    [(PRIVATE, "other"), (CHAT, "other"), (CHAT, "trial")],
)
async def test_forged_trial_changes_nothing(env, chat, button):
    await env.click("trial", USER, chat, button=button)
    assert env.telegram.names == ["AnswerCallbackQuery"]


async def test_own_welcome_with_words_around_it_in_ukrainian(env):
    texts = env.settings.text_templates
    texts.welcome_message_text = "Привіт, {user}!"
    texts.confirm_button_text = "Я сусід"
    user = ADMIN.model_copy(update={"language_code": "uk"})
    await env.write("/start", chat=PRIVATE, user=user)
    message = env.telegram.last("SendMessage")
    assert message.text.startswith("Стук-стук")
    assert "Привіт, <a" in message.text
    assert get_buttons(message) == ["Я сусід", "Додати до групи"]

    texts.private_start_text = "Пишіть мені."
    await env.click("trial", user, PRIVATE)
    text = env.telegram.last("EditMessageText").text
    assert "Двері відчинено" in text
    assert text.endswith("Пишіть мені.")

    # Wrong words are replaced in the same language
    texts.trial_done_text = "{when}"
    await env.click("trial", user, PRIVATE)
    assert "Двері відчинено" in env.telegram.last("EditMessageText").text

    # The language of the settings is for everybody, groups have its texts
    for language, words in (
        ("en", ("Knock, knock", "Привіт, <a")),
        ("uk", ("Стук-стук", "Вітаємо, <a")),
    ):
        env.settings.default_settings.language = language
        await env.write("/start", chat=PRIVATE, user=user)
        text = env.telegram.last("SendMessage").text
        assert all(x in text for x in words), text


@pytest.mark.parametrize(
    "text", ["Hi {name}", "Hi {user[name]}", "Hi {user.name}", "Hi {", "{0}"]
)
async def test_wrong_words_in_own_texts_stop_nothing(env, text):
    env.settings.text_templates.welcome_message_text = text
    env.settings.text_templates.trial_done_text = "Wait {0}"
    await env.write("/start", chat=PRIVATE)
    assert "Welcome, <a" in env.telegram.last("SendMessage").text
    await env.click("trial", ADMIN, PRIVATE)
    assert "for 5 min" in env.telegram.last("EditMessageText").text

    # A group shows the same, or everybody would be removed
    await env.change_member(left(), member())
    message = env.telegram.last("SendMessage")
    assert "Welcome, <a" in message.text
    assert get_buttons(message) == ["I'm not a bot"]


async def test_trial_with_a_message_that_is_too_old(env):
    await env.feed(callback_query=t.CallbackQuery(
        id="1",
        from_user=ADMIN,
        chat_instance="x",
        data="trial",
        message=t.InaccessibleMessage(chat=PRIVATE, message_id=5, date=0),
    ))
    assert env.telegram.names == ["AnswerCallbackQuery"]


async def test_trial_survives_errors_of_telegram(env):
    env.telegram.errors["AnswerCallbackQuery"] = TelegramBadRequest
    await env.click("trial", ADMIN, PRIVATE)
    assert "EditMessageText" in env.telegram.names
    env.telegram.errors["EditMessageText"] = TelegramServerError
    await env.click("trial", ADMIN, PRIVATE)


async def test_ordinary_messages_are_ignored(env):
    await env.feed(message=make_message(text="hello"))
    assert env.telegram.names == []


async def test_broken_addition_does_not_stop_the_bot(env, monkeypatch):
    async def fail(door, event):
        raise RuntimeError("the addition is broken")

    monkeypatch.setattr(env.events, "on_event", fail)
    await add_bot(env)
    assert env.telegram.names == ["SendMessage"]
    await env.change_member(left(), member())
    assert await env.waiting()


def test_empty_welcome_and_button_are_not_used(monkeypatch):
    for name in (
        "welcome_message_text",
        "confirm_button_text",
        "additional_text_for_permissions",
    ):
        monkeypatch.setenv(f"doorty_text_templates__{name}", " ")
    texts = Settings().text_templates
    assert texts.welcome_message_text.startswith("Welcome, {user}")
    assert texts.confirm_button_text == "I'm not a bot"
    # A message can be without this one
    assert texts.additional_text_for_permissions == " "


def test_ukrainian_texts_are_complete():
    from doorty.config.models.templates_uk import UKRAINIAN_TEMPLATES as uk

    english = Settings().text_templates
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
async def test_slash_at_the_end_of_the_address_is_ignored(env, address):
    await set_up(env.door, address)
    webhook = env.telegram.last("SetWebhook")
    assert webhook.url == "https://a.example/doorty/webhook"
    assert webhook.secret_token == "tests-only"


def test_secret_is_made_from_the_token():
    def get_secret(token, secret=""):
        return TelegramConfig(
            token=token, webhook_secret_token=secret
        ).webhook_secret

    assert get_secret("1:a", "my-own") == "my-own"
    made = get_secret("1:a")
    assert re.fullmatch(r"[0-9a-f]{64}", made)
    assert made == get_secret("1:a") != get_secret("1:b")
    with pytest.raises(ValidationError):
        get_secret("1:a", "test")


async def test_repeated_update_adds_the_group_once(env):
    env.telegram.errors["SendMessage"] = TelegramServerError
    with contextlib.suppress(TelegramServerError):
        await add_bot(env)
    assert env.events.names == ["group_added", "rights"]
    env.telegram.errors.clear()
    await add_bot(env)
    assert env.events.names == ["rights"]
    assert env.telegram.names == ["SendMessage"]
