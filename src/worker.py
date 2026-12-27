"""Cloudflare starts from this file, see wrangler.jsonc."""

# The first one, it changes how aiogram is imported
import doorty.cloudflare.light_aiogram  # noqa: F401
from doorty.cloudflare.worker import Default, GroupGuard

__all__ = ("Default", "GroupGuard")
