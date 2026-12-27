__all__ = ("D1Database",)

from doorty.database import Database


class D1Database(Database):
    """D1, Cloudflare applies the files from doorty/migrations to it."""

    def __init__(self, binding):
        self.binding = binding

    async def run(self, sql: str, *values) -> list[dict]:
        result = await self.binding.prepare(sql).bind(*values).all()
        return [dict(row) for row in result["results"]]
