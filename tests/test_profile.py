"""The profile of the public bot, see profile.py. Telegram is a fake."""

import signal
from dataclasses import replace

import pytest
from aiogram import Bot
from aiogram import types as t
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramEntityTooLarge,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.methods import GetMe, SetMyProfilePhoto
from click.testing import CliRunner

from doorty import profile
from doorty.additions import Addition
from doorty.bot import doorty
from doorty.modules.bot.setup import set_up
from doorty.utils.cli.app import click_app

from .conftest import FakeTelegram

TOKEN = "777:" + "B" * 35
PARTS = {
    "MyName": "name",
    "MyShortDescription": "short_description",
    "MyDescription": "description",
}


class ProfileTelegram(FakeTelegram):
    """Remembers the profile like the real one."""

    def __init__(self):
        super().__init__()
        self.texts, self.commands, self.photos = {}, {}, []
        self.deaf, self.film_error = False, None

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        kind, code = name[3:], getattr(method, "language_code", None)
        if name == "SetMyProfilePhoto":
            if self.film_error and method.photo.type == "animated":
                raise self.film_error(method=method, message="no films")
            answer = await super().make_request(bot, method)
            if not self.deaf:
                self.photos.append(method.photo)
            return answer
        answer = await super().make_request(bot, method)
        if name == "GetUserProfilePhotos":
            count = len(self.photos)
            photo = t.PhotoSize(
                file_id="x", file_unique_id=str(count), width=640, height=640
            )
            return t.UserProfilePhotos(
                total_count=count, photos=[[photo]] if count else []
            )
        if kind == "MyCommands":
            key = method.scope.type, code
            if name.startswith("Set") and not self.deaf:
                self.commands[key] = method.commands
                return True
            return self.commands.get(key, [])
        if key := PARTS.get(kind):
            if name.startswith("Set") and not self.deaf:
                self.texts[kind, code] = getattr(method, key)
            # Telegram gives the common text if there is no other
            text = self.texts.get((kind, code)) or self.texts.get(
                (kind, None), ""
            )
            return getattr(t, f"Bot{kind[2:]}")(**{key: text})
        return answer

    @property
    def sent(self):
        return [x for x in self.names if x.startswith("Set")]


@pytest.fixture
def telegram():
    return ProfileTelegram()


@pytest.fixture
def run(telegram, tmp_path, monkeypatch):
    """Run "doorty profile" in a folder with settings of two bots."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("doorty_telegram__token=1:private")
    (tmp_path / ".env.public").write_text(f"doorty_telegram__token={TOKEN}")
    tokens = []

    def make_bot(token, session):
        tokens.append(token)
        telegram.api = session.api
        return Bot(token, session=telegram)

    monkeypatch.setattr(profile, "Bot", make_bot)

    def run(answer="y\n", *args, code=0):
        telegram.calls.clear()
        result = CliRunner().invoke(
            click_app, ["profile", *args], input=answer
        )
        assert result.exit_code == code, result.output
        assert "BBB" not in result.output
        # The token from .env is never used
        assert not any("private" in x for x in tokens)
        return result.output

    return run


def test_everything_is_sent_once(run, telegram):
    telegram.texts["MyName", None] = "Doorty"
    telegram.texts["MyShortDescription", None] = "My old text"
    output = run()
    assert "@test_bot" in output
    assert "before: My old text" in output
    # The name for everybody is already right
    assert len(telegram.sent) == 8
    assert telegram.texts["MyName", "uk"] == "Дорті (Doorty)"
    assert "спробуйте" in telegram.texts["MyShortDescription", "uk"]
    assert telegram.commands["all_private_chats", None][0].command == "start"
    assert [x.type for x in telegram.photos] == ["animated"]

    assert "already there" in run(answer="")
    assert telegram.sent == []
    run("y\n", "--avatar")
    assert telegram.sent == ["SetMyProfilePhoto"]


@pytest.mark.parametrize(("answer", "code"), [("n\n", 0), ("\n", 0), ("", 1)])
def test_nothing_is_sent_without_a_yes(run, telegram, answer, code):
    run(answer, code=code)
    assert telegram.sent == []


def test_first_ctrl_c_stops_the_question(run, telegram, monkeypatch):
    def press(question):
        signal.raise_signal(signal.SIGINT)
        return True

    monkeypatch.setattr(profile, "confirm", press)
    run(code=1)
    assert telegram.sent == []

    # After the question the event loop gets Ctrl+C again
    monkeypatch.setattr(profile, "confirm", lambda question: True)
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        assert profile.ask("?")
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGINT, before)


def test_one_error_does_not_stop_the_others(run, telegram):
    class Wait(TelegramRetryAfter):
        def __init__(self, method, message):
            super().__init__(method, message, retry_after=77)

    telegram.errors["SetMyName"] = Wait
    output = run(code=1)
    assert "wait 77 s" in output
    assert "Not done: Name (everybody), Name (uk)" in output
    assert len(telegram.sent) == 9
    telegram.errors.clear()
    run()
    assert telegram.sent == ["SetMyName"] * 2


@pytest.mark.parametrize(
    "error", [TelegramBadRequest, TelegramEntityTooLarge]
)
def test_still_avatar_if_the_film_is_refused(run, telegram, error):
    telegram.film_error = error
    assert "no films" in run()
    assert [x.type for x in telegram.photos] == ["static"]


def test_avatar_fails(run, telegram):
    telegram.errors["SetMyProfilePhoto"] = TelegramBadRequest
    assert "Not done: Avatar. Run it again, " in run(code=1)
    telegram.errors.clear()
    run()
    # Without --avatar the old one would stay
    telegram.errors["SetMyProfilePhoto"] = TelegramBadRequest
    output = run("y\n", "--avatar", code=1)
    assert "Not done: Avatar. Run it again with --avatar" in output


def test_yes_of_telegram_is_checked(run, telegram):
    telegram.deaf = True
    output = run(code=1)
    assert "still shows another text" in output
    assert "✅" not in output
    assert "Avatar: Telegram still shows the old one" in output


def test_wrong_tokens(run, telegram, tmp_path):
    telegram.errors["GetMe"] = TelegramUnauthorizedError
    assert "is not read" in run(code=1)
    for text in ("", "doorty_telegram__token=", "doorty_telegram__token=x"):
        (tmp_path / ".env.public").write_text(text)
        assert "no right doorty_telegram__token" in run(code=1)
    (tmp_path / ".env.public").write_bytes(b"BBB\xff")
    assert "can't be read: UnicodeDecodeError" in run(code=1)
    (tmp_path / ".env.public").unlink()
    assert "no right doorty_telegram__token" in run(code=1)


def test_settings_that_deploy_knows_too(run, telegram, tmp_path):
    assert "Not Telegram" not in run("n\n")
    assert telegram.api.base.startswith("https://api.telegram.org/")
    (tmp_path / ".env.public").write_text(
        f"sastb_telegram__token={TOKEN}\n"
        "doorty_telegram__api_url=http://me:secret@bot-api.example"
    )
    output = run("n\n")
    assert "gets it, but bot-api.example\n" in output
    assert "secret" not in output


def test_page_with_an_error_is_short():
    session = profile.ProfileSession()
    with pytest.raises(TelegramServerError, match="HTTP 502$"):
        session.check_response(Bot(TOKEN), GetMe(), 502, "<html>" * 99)


@pytest.mark.parametrize(
    "answer",
    [
        "Cannot POST /bot%s/getMe",
        '{"ok": false, "description": "no /bot%s/getMe"}',
        '{"ok": true, "result": "/bot%s/getMe"}',
    ],
)
@pytest.mark.parametrize("status", [200, 404, 502])
def test_answer_that_repeats_the_token(answer, status):
    session = profile.ProfileSession()
    with pytest.raises(Exception) as error:
        session.check_response(Bot(TOKEN), GetMe(), status, answer % TOKEN)
    assert "BBB" not in f"{error.value} {error.value!r}"
    assert len(str(error.value)) < 150


def test_texts_fit_and_pictures_are_there():
    for texts, limit in (
        (profile.NAMES, 64),
        (profile.ABOUT, 120),
        (profile.DESCRIPTIONS, 512),
        (profile.COMMANDS, 256),
    ):
        assert texts.keys() == {None, "uk"}
        assert all(0 < len(x) <= limit for x in texts.values())
    picture = (profile.PICTURES / "description.png").read_bytes()
    assert picture[:4] == b"\x89PNG"
    size = [int.from_bytes(picture[x : x + 4]) for x in (16, 20)]
    assert size == [640, 360]


def test_token_in_answers_and_errors_is_not_printed(run, telegram):
    class Repeats(TelegramBadRequest):
        def __init__(self, method, message):
            super().__init__(method, f"wrong header: /bot{TOKEN}/")

    # "run" checks that the output is without the token
    telegram.texts["MyName", None] = f"Bot {TOKEN}"
    telegram.film_error = Repeats
    telegram.errors["SetMyDescription"] = Repeats
    output = run(code=1)
    assert "before: Bot 777:***" in output
    assert "❌ Description (uk): Telegram server says - wrong header" in output
    assert "avatar that moves: wrong header: /bot777:***/" in output
    telegram.errors["GetMe"] = Repeats
    assert "is not read: Telegram server says" in run(code=1)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9",
        "http://me:secret@127.0.0.1:9",
        "me:secret@127.0.0.1:9",
        "http://me:secret@127.0.0.1:port",
    ],
)
def test_real_connection_shows_no_secrets(tmp_path, monkeypatch, url):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env.public").write_text(
        f"doorty_telegram__token={TOKEN}\n"
        f"doorty_telegram__api_url={url}"
    )
    result = CliRunner().invoke(click_app, ["profile"])
    assert result.exit_code == 1
    assert "The profile is not read" in result.output
    assert "BBB" not in result.output
    assert "secret" not in result.output


async def test_avatar_is_sent_as_a_file():
    telegram, session = ProfileTelegram(), AiohttpSession()
    bot = Bot(TOKEN, session=telegram)
    await profile.send_avatar(bot)
    method = telegram.last("SetMyProfilePhoto")
    assert isinstance(method, SetMyProfilePhoto)
    files = {}
    value = session.prepare_value(method.photo, bot=bot, files=files)
    [(key, file)] = files.items()
    assert f"attach://{key}" in value
    content = b"".join([x async for x in file.read(bot)])
    assert content[4:8] == b"ftyp"
    assert (profile.PICTURES / "avatar.jpg").read_bytes()[:2] == b"\xff\xd8"


async def test_connecting_keeps_the_profile(env, monkeypatch):
    class Profile(Addition):
        has_profile = True

    await set_up(env.door, "https://a.example")
    assert "SetMyDescription" in env.telegram.names
    # Owners of connected bots write their texts themselves
    env.telegram.calls.clear()
    await set_up(replace(env.door, owner_id=5), "https://a.example")
    assert "SetMyDescription" not in env.telegram.names
    env.telegram.calls.clear()
    env.telegram.commands.clear()
    doorty.use(Profile())
    await set_up(env.door, "https://a.example")
    assert not {"SetMyDescription", "SetMyShortDescription"} & set(
        env.telegram.names
    )
    # Commands of groups are not in the profile, they are always set
    assert {
        key: [x.command for x in value]
        for key, value in env.telegram.commands.items()
    } == {
        ("all_chat_administrators", None): ["settings"],
        ("all_chat_administrators", "uk"): ["settings"],
    }


def test_public_bot_has_its_own_profile():
    import subprocess
    import sys

    code = (
        "from doorty.public import doorty\n"
        "assert any(x.has_profile for x in doorty.additions)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
