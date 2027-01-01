"""
Tokens of bots are saved only like "key ID.IV.encrypted token".

A token is encrypted with AES-256-GCM and works only in the row it was made
for: the IDs of the bot and of its owner are a part of the lock. The key is a
secret of the Worker, so a copy of the database is not enough to read tokens.
"""

__all__ = ("decrypt_token", "encrypt_token", "read_key")

import base64
import binascii
import hashlib
import secrets
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydantic import SecretStr

    from doorty.web import Web

KEY_SIZE = 32
IV_SIZE = 12


def read_key(secret: "SecretStr") -> bytes:
    """
    Get the bytes of a key.
    """
    text = secret.get_secret_value().strip()
    try:
        key = base64.b64decode(text, validate=True)
    except binascii.Error:
        key = b""
    if len(key) != KEY_SIZE:
        raise ValueError("it has to be 32 bytes in base64")
    return key


def get_key_id(key: bytes) -> str:
    """
    Get a name of a key, it does not tell the key.
    """
    return hashlib.sha256(b"key:" + key).hexdigest()[:8]


def get_lock(bot_id: int, owner_id: int) -> bytes:
    """
    Get what a token is bound to.
    """
    return f"bot:{bot_id}:owner:{owner_id}".encode()


async def encrypt_token(
    web: "Web", key: "SecretStr", token: str, bot_id: int, owner_id: int
) -> str:
    """
    Make a text that can be saved in the database.
    """
    raw = read_key(key)
    iv = secrets.token_bytes(IV_SIZE)
    data = await web.encrypt(
        raw, iv, token.encode(), get_lock(bot_id, owner_id)
    )
    return ".".join((
        get_key_id(raw),
        base64.urlsafe_b64encode(iv).decode(),
        base64.urlsafe_b64encode(data).decode(),
    ))


async def decrypt_token(
    web: "Web",
    keys: "list[SecretStr]",
    text: str,
    bot_id: int,
    owner_id: int,
) -> tuple[str, bool]:
    """
    Read a saved token.

    Returns:
        tuple[str, bool]: The token, and is it encrypted with the first key.

    """
    key_id, iv, data = text.split(".")
    for i, key in enumerate(keys):
        raw = read_key(key)
        if get_key_id(raw) == key_id:
            token = await web.decrypt(
                raw,
                base64.urlsafe_b64decode(iv),
                base64.urlsafe_b64decode(data),
                get_lock(bot_id, owner_id),
            )
            return token.decode(), i == 0
    raise ValueError("There is no key for the token")
