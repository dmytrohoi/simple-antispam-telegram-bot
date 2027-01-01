"""
Bots of other people: a person connects their own bot by its token.

They do it on the dashboard, so apply it together with this addition:

    doorty.use(Dashboard(), MultiBots())

"""

__all__ = ("MultiBots",)

import hashlib
import hmac
import json
import re
from typing import TYPE_CHECKING

from doorty.additions import Addition
from doorty.additions.dashboard import DashboardPart
from doorty.additions.dashboard.errors import (
    ApiError,
    hidden,
    read_body,
    read_id,
)
from doorty.additions.dashboard.login import require_fresh
from doorty.additions.dashboard.overview import save_block
from doorty.web import Response

from .bots import (
    MAX_BOTS,
    connect_bot,
    disconnect_bot,
    find_own_door,
    get_own_bots,
)
from .settings import MultiBotsSettings

if TYPE_CHECKING:
    from doorty.additions.dashboard.login import Session
    from doorty.door import Door
    from doorty.house import House
    from doorty.web import Request


class MultiBots(Addition, DashboardPart):
    """An owner of a bot is the only one who can add it to groups."""

    settings_type = MultiBotsSettings
    needs_web = True

    async def find_door(self, house: "House", bot_id: int) -> "Door | None":
        return await find_own_door(house, bot_id)

    def get_webhook_secret(self, house: "House", bot_id: int) -> str:
        # The token would be a better source, but then every message in every
        # group would need the database
        key = house.read(MultiBotsSettings).webhook_key.get_secret_value()
        return hmac.new(
            key.encode(), f"webhook:{bot_id}".encode(), hashlib.sha256
        ).hexdigest()

    # ---- the dashboard

    async def get_me(self, house: "House", session: "Session") -> dict:
        bots = await get_own_bots(house, session.user_id)
        # The same people who can add the main bot. Others can still see and
        # disconnect bots that they have connected before
        if not bots and not house.main.can_add(session.user_id):
            return {}
        return {
            "bots": bots,
            "max_bots": MAX_BOTS,
            "can_change_bots": session.is_fresh,
        }

    async def answer_api(
        self,
        house: "House",
        request: "Request",
        session: "Session",
        route: tuple[str, ...],
    ) -> Response | None:
        match route:
            case ("POST", "bots"):
                return await self.connect(house, request, session)
            case ("DELETE", "bots", bot):
                bot_id = read_id(bot)
                if bot_id not in await self.get_bot_ids(
                    house, session.user_id
                ):
                    raise hidden()
                await require_fresh(house, session)
                await disconnect_bot(house, bot_id)
                return Response.json({})
        return None

    @staticmethod
    async def connect(
        house: "House", request: "Request", session: "Session"
    ) -> Response:
        """
        Take a token from the page.
        """
        if not house.main.can_add(session.user_id):
            raise hidden()
        await require_fresh(house, session)
        body = await read_body(request)
        token = body.get("token")
        if type(token) is not str:
            raise ApiError(400, "bad_token")
        bot = await connect_bot(
            house, session.user_id, token.strip(), body.get("replace") is True
        )
        return Response.json({"bot": bot})

    async def get_bot_ids(self, house: "House", user_id: int) -> list[int]:
        return [x["id"] for x in await get_own_bots(house, user_id)]

    async def get_bots(
        self, house: "House", limit: int, offset: int
    ) -> list[dict]:
        rows = await house.database.run(
            "SELECT bot_id AS id, username, is_working FROM own_bots "
            "ORDER BY is_working, created_at DESC, bot_id LIMIT ? OFFSET ?",
            limit, offset,
        )
        return [{**x, "is_working": bool(x["is_working"])} for x in rows]

    async def get_connected(
        self, house: "House", bot_ids: list[int]
    ) -> list[int]:
        rows = await house.database.run(
            "SELECT bot_id FROM own_bots "
            "WHERE bot_id IN (SELECT value FROM json_each(?))",
            json.dumps(bot_ids),
        )
        return [x["bot_id"] for x in rows]

    async def block(self, house: "House", target: str) -> bool:
        is_name = re.fullmatch(r"@\w{3,32}", target, re.ASCII) is not None
        if not is_name and not re.fullmatch(r"[1-9]\d{4,14}", target):
            return False
        main = await house.main.bot.me()
        if target.lower() in (f"@{main.username}".lower(), str(main.id)):
            raise ApiError(400, "main_bot")
        rows = await house.database.run(
            "SELECT bot_id, username, owner_id FROM own_bots WHERE "
            + ("username = ? COLLATE NOCASE" if is_name else "bot_id = ?"),
            target[1:] if is_name else int(target),
        )
        if is_name and not rows:
            return False
        # A bot can be blocked before somebody has connected it
        row = rows[0] if rows else {"bot_id": int(target)}
        await save_block(
            house,
            "bot",
            row["bot_id"],
            row.get("username") or "",
            row.get("owner_id"),
        )
        if rows:
            await disconnect_bot(house, row["bot_id"], is_forced=True)
        return True
