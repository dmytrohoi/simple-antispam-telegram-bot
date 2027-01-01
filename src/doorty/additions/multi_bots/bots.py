"""Bots of people: find, connect and disconnect."""

__all__ = (
    "MAX_BOTS",
    "connect_bot",
    "disconnect_bot",
    "find_own_door",
    "get_own_bots",
)

import re
from typing import TYPE_CHECKING

from aiogram.exceptions import TelegramNotFound, TelegramUnauthorizedError
from aiogram.methods import GetMe
from aiogram.types import BotFullInfo
from loguru import logger

from doorty.additions.dashboard.alerts import get_webhook_url
from doorty.additions.dashboard.errors import ApiError
from doorty.additions.dashboard.groups import forget_bot
from doorty.additions.dashboard.settings import DashboardSettings
from doorty.door import Door
from doorty.modules.bot.setup import set_up
from doorty.utils.telegram_errors import TEMPORARY_ERRORS

from .settings import MultiBotsSettings
from .tokens import decrypt_token, encrypt_token

if TYPE_CHECKING:
    from aiogram import Bot

    from doorty.house import House

MAX_BOTS = 3
TOKEN = re.compile(r"([1-9]\d{4,14}):[\w-]{30,60}", re.ASCII)
# Telegram answers like this if the token was replaced in @BotFather
WRONG_TOKEN = (TelegramUnauthorizedError, TelegramNotFound)


async def encrypt(
    house: "House", token: str, bot_id: int, owner_id: int
) -> str:
    """
    Encrypt a token with the current key.
    """
    key = house.read(MultiBotsSettings).token_key
    return await encrypt_token(house.web, key, token, bot_id, owner_id)


async def find_own_door(house: "House", bot_id: int) -> Door | None:
    """
    Find a connected bot. Only here its token is decrypted.
    """
    rows = await house.database.run(
        "SELECT * FROM own_bots WHERE bot_id = ?", bot_id
    )
    if not rows:
        return None
    [row] = rows
    owner_id = row["owner_id"]
    settings = house.read(MultiBotsSettings)
    keys = [x for x in (settings.token_key, settings.token_key_old) if x]
    token, is_new_key = await decrypt_token(
        house.web, keys, row["token"], bot_id, owner_id
    )
    if not is_new_key:
        # The old value is checked: a person can replace the token meanwhile
        await house.database.run(
            "UPDATE own_bots SET token = ? WHERE bot_id = ? AND token = ?",
            await encrypt(house, token, bot_id, owner_id), bot_id, row["token"],
        )
    bot = house.make_bot(token)
    # aiogram asks Telegram for the name once for every copy of a bot, and
    # here it is a new copy for every update
    bot._me = BotFullInfo.model_construct(
        id=bot_id,
        is_bot=True,
        first_name=row["name"],
        username=row["username"],
        active_usernames=[row["username"]],
    )
    watch(house, bot, row)
    return Door(house, bot, owner_id=owner_id)


def watch(house: "House", bot: "Bot", row: dict):
    """
    Notice when Telegram refuses the token, and when the bot has a new name.
    """

    @bot.session.middleware
    async def look(make_request, bot, method):
        try:
            result = await make_request(bot, method)
        except TelegramUnauthorizedError:
            await house.database.run(
                "UPDATE own_bots SET is_working = 0 "
                "WHERE bot_id = ? AND token = ? AND is_working = 1",
                row["bot_id"], row["token"],
            )
            raise
        if isinstance(method, GetMe) and (
            (result.username, result.first_name, 1)
            != (row["username"], row["name"], row["is_working"])
        ):
            await house.database.run(
                "UPDATE own_bots SET username = ?, name = ?, is_working = 1 "
                "WHERE bot_id = ? AND token = ?",
                result.username, result.first_name,
                row["bot_id"], row["token"],
            )
        return result


async def get_own_bots(house: "House", owner_id: int) -> list[dict]:
    """
    Get bots of a person, without tokens.
    """
    rows = await house.database.run(
        "SELECT bot_id AS id, username, name, is_working FROM own_bots "
        "WHERE owner_id = ? ORDER BY created_at, bot_id",
        owner_id,
    )
    return [{**x, "is_working": bool(x["is_working"])} for x in rows]


async def connect_bot(
    house: "House", owner_id: int, token: str, can_replace: bool
) -> dict:
    """
    Connect a bot of a person, or replace the token of a connected one.

    Args:
        house (House): The place where the bot will live.
        owner_id (int): Who connects it.
        token (str): The token from @BotFather.
        can_replace (bool): Can we take the bot from another program?

    """
    match = TOKEN.fullmatch(token)
    if not match:
        raise ApiError(400, "bad_token")
    bot_id = int(match[1])
    if bot_id == house.main.bot.id:
        raise ApiError(400, "main_bot")
    bot = house.make_bot(token)
    try:
        me = await bot.get_me()
        webhook = await bot.get_webhook_info()
    except TEMPORARY_ERRORS:
        raise
    except Exception as e:
        logger.warning(f"The token is not accepted: {type(e).__name__}")
        raise ApiError(400, "bad_token") from None

    blocks = await house.database.run(
        "SELECT 1 FROM blocks WHERE kind = 'bot' AND (id = ? OR owner_id = ?)",
        bot_id, owner_id,
    )
    if blocks:
        raise ApiError(400, "blocked")
    rows = await house.database.run(
        "SELECT owner_id FROM own_bots WHERE bot_id = ?", bot_id
    )
    is_new = not rows
    is_mine = bool(rows) and rows[0]["owner_id"] == owner_id
    if not (is_new or is_mine) and await is_token_alive(house, bot_id):
        raise ApiError(400, "taken")
    if (
        webhook.url
        and webhook.url != get_webhook_url(house, bot_id)
        and not can_replace
    ):
        raise ApiError(409, "used_elsewhere")

    encrypted = await encrypt(house, token, bot_id, owner_id)
    saved = await house.database.run(
        "INSERT INTO own_bots "
        "(bot_id, owner_id, username, name, token, created_at) "
        "SELECT ?, ?, ?, ?, ?, unixepoch() WHERE ("
        "SELECT COUNT(*) FROM own_bots WHERE owner_id = ? AND bot_id != ?"
        ") < ? ON CONFLICT DO UPDATE SET owner_id = excluded.owner_id, "
        "username = excluded.username, name = excluded.name, "
        "token = excluded.token, is_working = 1 RETURNING bot_id",
        bot_id, owner_id, me.username, me.first_name, encrypted,
        owner_id, bot_id, MAX_BOTS,
    )
    if not saved:
        raise ApiError(400, "too_many")
    try:
        address = house.read(DashboardSettings).address
        await set_up(Door(house, bot, owner_id=owner_id), address)
    except Exception:
        if is_new:
            # Do not keep a token of a bot that is not connected
            await house.database.run(
                "DELETE FROM own_bots WHERE bot_id = ? AND token = ?",
                bot_id, encrypted,
            )
        raise
    return {
        "id": bot_id,
        "username": me.username,
        "name": me.first_name,
        "is_working": True,
    }


async def is_token_alive(house: "House", bot_id: int) -> bool:
    """
    Check the saved token of a bot.

    If it was revoked, the person with the new token is the real owner, for
    example after somebody has stolen the old one.
    """
    try:
        door = await find_own_door(house, bot_id)
        await door.bot.get_me()
    except WRONG_TOKEN:
        return False
    except Exception as e:
        logger.warning(f"The old token is not checked: {type(e).__name__}")
    return True


async def disconnect_bot(house: "House", bot_id: int, is_forced: bool = False):
    """
    Forget a bot, its token, and everything about its groups.

    Without the token nobody can stop Telegram from sending updates here, so
    after an error that can pass by itself the person has to try again.
    """
    try:
        if door := await find_own_door(house, bot_id):
            await door.bot.delete_webhook()
    except Exception as e:
        if isinstance(e, TEMPORARY_ERRORS) and not is_forced:
            raise
        # The token can be revoked already. Updates of an unknown bot are not
        # used anyway
        logger.warning(f"The webhook is not deleted: {type(e).__name__}")
    [groups] = await house.database.run(
        "SELECT COUNT(*) AS count FROM groups WHERE bot_id = ?", bot_id
    )
    await house.database.batch(
        ("DELETE FROM own_bots WHERE bot_id = ?", bot_id),
        ("DELETE FROM groups WHERE bot_id = ?", bot_id),
        *forget_bot(bot_id, groups["count"]),
    )
