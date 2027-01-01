"""Cloudflare starts the public bot from this file, see public.jsonc."""

# The first one, it changes how aiogram is imported
from doorty.cloudflare.light_aiogram import prepare  # isort: skip

from aiogram import methods

import doorty.public  # noqa: F401
from doorty.cloudflare.worker import Clock, Default, GroupGuard

__all__ = ("Clock", "Default", "GroupGuard")

# The base bot does not use them, additions do
prepare(
    methods.DeleteWebhook,
    methods.GetChatAdministrators,
    methods.GetWebhookInfo,
    methods.SendChatAction,
)
