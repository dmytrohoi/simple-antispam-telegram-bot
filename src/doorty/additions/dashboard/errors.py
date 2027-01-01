__all__ = ("ApiError", "hidden", "read_body", "read_id")

import json
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from doorty.web import Request

MAX_BODY_SIZE = 4096


class ApiError(Exception):
    """A reason for the page, it explains it to the person."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def hidden() -> ApiError:
    """
    Answer in the same way about unknown things and about ones of others.
    """
    return ApiError(404, "not_found")


def read_id(text: str) -> int:
    """
    Read an ID from the address.
    """
    if not re.fullmatch(r"-?[1-9]\d{0,14}", text):
        raise hidden()
    return int(text)


async def read_body(request: "Request") -> dict:
    """
    Read a small JSON object.
    """
    # Browsers always send the size. A big body is not read at all, it could
    # take all the memory
    size = request.headers.get("content-length") or ""
    if not size.isdecimal() or int(size) > MAX_BODY_SIZE:
        raise ApiError(413, "too_big")
    try:
        body = json.loads(await request.read())
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ApiError(400, "wrong_request")
    return body
