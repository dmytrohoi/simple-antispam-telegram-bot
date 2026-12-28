"""
The profile of the public bot: what people see before they press Start.

"doorty profile" sends it with the token of the bot. Only the picture above
the description has to be set in @BotFather, see PUBLIC.md.
"""

__all__ = ("ProfileError", "fill")

from pathlib import Path
from signal import SIGINT, default_int_handler, signal
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import urlsplit

from aiogram import Bot, methods
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import PRODUCTION, TelegramAPIServer
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramBadRequest,
    TelegramEntityTooLarge,
    TelegramRetryAfter,
)
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    FSInputFile,
    InputProfilePhotoAnimated,
    InputProfilePhotoStatic,
)
from aiogram.utils.token import TokenValidationError
from click import confirm, echo
from dotenv import dotenv_values

from doorty.config import OLD_PREFIX, PREFIX
from doorty.utils.telegram_errors import SafeSession

if TYPE_CHECKING:
    from aiogram.methods import TelegramMethod

PICTURES = Path(__file__).parents[2] / "assets/profile"
SITE = "do.orty.md"

# Everybody sees the texts of None, except people with one of the languages
NAMES = {None: "Doorty", "uk": "Дорті (Doorty)"}
ABOUT = {
    None: (
        "New members of your group knock first. Press Start and try the door "
        f"yourself. {SITE}"
    ),
    "uk": (
        "Нові учасники групи спершу стукають. Натисніть «Розпочати» і "
        f"спробуйте самі. {SITE}"
    ),
}
DESCRIPTIONS = {
    None: (
        "New members of your group knock first: one button, a few minutes to "
        "press it. Those who stay silent are shown out.\n\n"
        "Press Start and try the door yourself."
    ),
    "uk": (
        "Нові учасники вашої групи спершу стукають: одна кнопка і кілька "
        "хвилин, щоб її натиснути. Тих, хто мовчить, я випроваджую.\n\n"
        "Натисніть «Розпочати» і спробуйте двері самі."
    ),
}
COMMANDS = {None: "Try the door", "uk": "Спробувати двері"}


class ProfileError(Exception):
    """The profile is not filled, or not all of it."""


class ProfileSession(SafeSession, AiohttpSession):
    """The connection to Telegram, its errors are short and without a token."""

    def check_response(self, bot, method, status_code, content):
        # Servers like to repeat the address, and the token is a part of it
        content = content.replace(bot.token.split(":", 1)[1], "***")
        try:
            return super().check_response(bot, method, status_code, content)
        except ClientDecodeError:
            raise ProfileError(
                f"HTTP {status_code}, the answer is not understood"
            ) from None


class Field(NamedTuple):
    """
    One text of the profile in one language.

    Attributes:
        name: What to show to the person who runs the command.
        text: What it has to be.
        get: Asks Telegram for the present text.
        key: Where the text is in the answer, None for commands.
        set: Changes it.

    """

    name: str
    text: str
    get: "TelegramMethod"
    key: str | None
    set: "TelegramMethod"

    async def read(self, bot: Bot) -> str:
        """
        Get the present text.
        """
        answer = await bot(self.get)
        if self.key:
            return getattr(answer, self.key)
        return "\n".join(f"/{x.command} {x.description}" for x in answer)


def hide_token(bot: Bot, text: object) -> str:
    """
    Make a text from outside safe to print.

    An error can have the token in it, or a password from the address.
    """
    text = str(text).replace(bot.token.split(":", 1)[1], "***")
    login = bot.session.api.base.rpartition("@")[0].rpartition("//")[2]
    return text.replace(login, "***") if login else text


def get_fields() -> list[Field]:
    """
    Get all texts of the profile.
    """
    fields = []
    for language, name in NAMES.items():
        code = {"language_code": language}
        about, description = ABOUT[language], DESCRIPTIONS[language]
        command = BotCommand(command="start", description=COMMANDS[language])
        private = code | {"scope": BotCommandScopeAllPrivateChats()}
        suffix = f" ({language or 'everybody'})"
        fields += [
            Field(
                f"Name{suffix}",
                name,
                methods.GetMyName(**code),
                "name",
                methods.SetMyName(name=name, **code),
            ),
            Field(
                f"About{suffix}",
                about,
                methods.GetMyShortDescription(**code),
                "short_description",
                methods.SetMyShortDescription(short_description=about, **code),
            ),
            Field(
                f"Description{suffix}",
                description,
                methods.GetMyDescription(**code),
                "description",
                methods.SetMyDescription(description=description, **code),
            ),
            Field(
                f"Commands in private{suffix}",
                f"/start {command.description}",
                methods.GetMyCommands(**private),
                None,
                methods.SetMyCommands(commands=[command], **private),
            ),
        ]
    return fields


async def get_avatar(bot: Bot) -> str | None:
    """
    Get the ID of the present avatar.
    """
    photos = (await bot.get_user_profile_photos(bot.id, limit=1)).photos
    return photos[0][0].file_unique_id if photos else None


async def send_avatar(bot: Bot) -> str:
    """
    Send the door that moves, or the still one if Telegram does not take it.

    Returns:
        str: Which one it is now.

    """
    try:
        await bot.set_my_profile_photo(
            InputProfilePhotoAnimated(
                animation=FSInputFile(PICTURES / "avatar.mp4"),
                main_frame_timestamp=0,
            )
        )
        return "it moves"
    except (TelegramBadRequest, TelegramEntityTooLarge) as e:
        reason = hide_token(bot, e.message)
        echo(f"Telegram does not take the avatar that moves: {reason}")
        await bot.set_my_profile_photo(
            InputProfilePhotoStatic(photo=FSInputFile(PICTURES / "avatar.jpg"))
        )
        return "a still picture"


async def fill(env_file: str, replace_avatar: bool = False):
    """
    Show what is different in the profile, ask, and send it.

    Args:
        env_file (str): The file with the token of the public bot. The usual
            settings are not read, they can belong to another bot.
        replace_avatar (bool): Send the avatar also if there is one.

    """
    try:
        values = dotenv_values(env_file)
    except (OSError, UnicodeDecodeError) as e:
        # The error of the decoder has the whole file in it
        raise ProfileError(
            f"{env_file} can't be read: {type(e).__name__}"
        ) from None

    def get(name: str) -> str:
        value = values.get(PREFIX + name) or values.get(OLD_PREFIX + name)
        return (value or "").strip()

    url = get("telegram__api_url")
    api = TelegramAPIServer.from_base(url) if url else PRODUCTION
    try:
        bot = Bot(get("telegram__token"), session=ProfileSession(api=api))
    except TokenValidationError:
        raise ProfileError(
            f"There is no right {PREFIX}telegram__token in {env_file}"
        ) from None
    async with bot:
        await fill_bot(bot, replace_avatar)


async def fill_bot(bot: Bot, replace_avatar: bool):
    """
    Show what is different in the profile of this bot, ask, and send it.
    """
    try:
        me = await bot.get_me()
        changes = [
            (field, before)
            for field in get_fields()
            if (before := await field.read(bot)) != field.text
        ]
        avatar = await get_avatar(bot)
    except Exception as e:
        raise ProfileError(
            f"The profile is not read: {hide_token(bot, e)}"
        ) from None
    needs_avatar = replace_avatar or not avatar

    echo(f"The bot is @{hide_token(bot, me.username)}, ID {me.id}\n")
    if bot.session.api != PRODUCTION:
        # Without a password that can be in the address
        host = urlsplit(bot.session.api.base).netloc.rpartition("@")[2]
        echo(f"Not Telegram gets it, but {host}\n")
    for field, before in changes:
        before = hide_token(bot, before or "-")
        echo(f"{field.name}\n  before: {before}\n  after:  {field.text}")
    if needs_avatar:
        echo(f"Avatar\n  before: {'a picture' if avatar else '-'}\n"
             "  after:  the door that opens")
    if not changes and not needs_avatar:
        echo("Everything is already there")
        return
    if not ask("\nSend it to Telegram?"):
        echo("Nothing is sent")
        return

    failed = []
    for field, _ in changes:
        try:
            await bot(field.set)
            # Telegram can say yes and keep the old text
            if await field.read(bot) != field.text:
                raise ProfileError("Telegram still shows another text")
            echo(f"✅ {field.name}")
        except Exception as e:
            failed.append(report(bot, field.name, e))
    if needs_avatar:
        try:
            kind = await send_avatar(bot)
            if await get_avatar(bot) in (None, avatar):
                raise ProfileError("Telegram still shows the old one")
            echo(f"✅ Avatar, {kind}")
        except Exception as e:
            failed.append(report(bot, "Avatar", e))
    if failed:
        again = " with --avatar" if avatar and "Avatar" in failed else ""
        raise ProfileError(
            f"Not done: {', '.join(failed)}. Run it again{again}, it sends "
            "only what is missing"
        )


def ask(question: str) -> bool:
    """
    Ask for a yes, so that the first Ctrl+C stops the command.

    The event loop only remembers Ctrl+C, and the question would stay.
    """
    handler = signal(SIGINT, default_int_handler)
    try:
        return confirm(question)
    finally:
        signal(SIGINT, handler)


def report(bot: Bot, name: str, error: Exception) -> str:
    """
    Tell why a part of the profile is not sent.
    """
    if isinstance(error, TelegramRetryAfter):
        error = f"Telegram asks to wait {error.retry_after} s"
    echo(f"❌ {name}: {hide_token(bot, error)}")
    return name
