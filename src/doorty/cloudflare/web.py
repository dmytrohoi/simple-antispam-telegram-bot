__all__ = ("WorkerWeb",)

import asyncio
from typing import ClassVar
from urllib.parse import urlencode

from js import Object, crypto
from pyodide.ffi import JsException, to_js
from workers import fetch, import_from_javascript

from doorty.web import Web

from .clock import get_clock

# The names in the Web Crypto API
ALGORITHMS = {
    "RS256": {"name": "RSASSA-PKCS1-v1_5", "hash": "SHA-256"},
    "ES256": {"name": "ECDSA", "namedCurve": "P-256", "hash": "SHA-256"},
}


def to_object(values: dict):
    """
    Make an object for JavaScript.
    """
    return to_js(values, dict_converter=Object.fromEntries)


class WorkerWeb(Web):
    """What pages need, with the tools of Cloudflare."""

    # Names of limits in the config of Wrangler
    LIMITS: ClassVar[dict[str, str]] = {
        "VISIT": "VISIT_LIMIT",
        "API": "API_LIMIT",
        "FRESH": "FRESH_LIMIT",
    }

    def __init__(self, env):
        self.env = env

    async def send_to_group(self, bot_id: int, chat_id: int, update: str):
        guard = self.env.GUARD.getByName(f"{bot_id}:{chat_id}")
        await guard.handle(bot_id, update)

    async def start_timer(self):
        await get_clock(self.env).wake()

    async def is_too_often(self, limit: str, key: str) -> bool:
        binding = getattr(self.env, self.LIMITS[limit])
        return not (await binding.limit({"key": key}))["success"]

    async def finish(self, work):
        task = asyncio.create_task(work)
        # Else Cloudflare stops everything as soon as the visitor has left
        import_from_javascript("cloudflare:workers").waitUntil(task)
        return await task

    async def ask(
        self, url: str, form: dict | None = None, headers: dict | None = None
    ) -> tuple[int, str]:
        options = {}
        if form is not None:
            options = {"method": "POST", "body": urlencode(form)}
            headers = {
                **(headers or {}),
                "Content-Type": "application/x-www-form-urlencoded",
            }
        # Nobody may send the secret from a header to another address
        response = await fetch(
            url, headers=headers or {}, redirect="manual", **options
        )
        return response.status, await response.text()

    async def encrypt(
        self, key: bytes, iv: bytes, text: bytes, bound_to: bytes
    ) -> bytes:
        name, options = await self._get_key(key, iv, bound_to)
        data = await crypto.subtle.encrypt(options, name, to_js(text))
        return data.to_bytes()

    async def decrypt(
        self, key: bytes, iv: bytes, data: bytes, bound_to: bytes
    ) -> bytes:
        name, options = await self._get_key(key, iv, bound_to)
        try:
            text = await crypto.subtle.decrypt(options, name, to_js(data))
        except JsException:
            raise ValueError("The key does not fit") from None
        return text.to_bytes()

    @staticmethod
    async def _get_key(key: bytes, iv: bytes, bound_to: bytes) -> tuple:
        imported = await crypto.subtle.importKey(
            "raw", to_js(key), "AES-GCM", False, to_js(["encrypt", "decrypt"])
        )
        options = {"name": "AES-GCM", "iv": iv, "additionalData": bound_to}
        return imported, to_object(options)

    async def is_signed(
        self, key: dict, algorithm: str, data: bytes, signature: bytes
    ) -> bool:
        options = to_object(ALGORITHMS[algorithm])
        # Only the numbers of the key, its other fields are not needed
        names = ("kty", "n", "e", "crv", "x", "y")
        imported = await crypto.subtle.importKey(
            "jwk",
            to_object({x: key[x] for x in names if x in key}),
            options,
            False,
            to_js(["verify"]),
        )
        return bool(
            await crypto.subtle.verify(
                options, imported, to_js(signature), to_js(data)
            )
        )
