"""
Loads aiogram with half of the memory. Import it before aiogram.

aiogram prepares validators of all Telegram types when it is imported, it
takes 85 MB. A Worker has only 128 MB, so Cloudflare does not accept it. With
this module pydantic prepares a type when it is used for the first time.
"""

__all__ = ("prepare",)

import inspect
import re
import sys
from typing import Literal, Optional, Union

from pydantic import BaseModel

rebuild = BaseModel.__dict__["model_rebuild"]
BaseModel.model_rebuild = classmethod(lambda cls, **kwargs: None)
try:
    from aiogram import methods, types
    from aiogram.client.default import Default
    from aiogram.methods.base import Response
finally:
    BaseModel.model_rebuild = rebuild

# Types mention each other by name, but their modules do not have these names.
# aiogram gives them to pydantic only during the import, so keep them there
NAMES = {
    "List": list,
    "Optional": Optional,
    "Union": Union,
    "Literal": Literal,
    "Default": Default,
    **{name: getattr(types, name) for name in types.__all__},
}
for model in NAMES.values():
    if isinstance(model, type) and issubclass(model, BaseModel):
        module = vars(sys.modules[model.__module__])
        # Fields can come from a parent in another module
        for parent in model.__mro__:
            for annotation in inspect.get_annotations(parent).values():
                for name in re.findall(r"\w+", str(annotation)):
                    if name in NAMES:
                        module.setdefault(name, NAMES[name])

# Preparing a type takes up to half a second. These ones are used by the bot,
# so they are ready before the first update: Cloudflare saves the memory of the
# Worker after the import. The others are prepared when they are used
USED_TYPES = (
    types.Update,
    types.BotCommand,
    types.BotCommandScopeAllChatAdministrators,
    types.ChatAdministratorRights,
    types.ChatPermissions,
    types.InlineKeyboardButton,
    types.InlineKeyboardMarkup,
)
USED_METHODS = (
    methods.AnswerCallbackQuery,
    methods.BanChatMember,
    methods.DeleteMessage,
    methods.EditMessageText,
    methods.GetChatMember,
    methods.GetMe,
    methods.LeaveChat,
    methods.RestrictChatMember,
    methods.SendMessage,
    methods.SetWebhook,
    methods.UnbanChatMember,
)


def prepare(*used: type[BaseModel]):
    """
    Prepare types and methods before the first update.
    """
    for model in used:
        model.model_rebuild()
        if issubclass(model, methods.TelegramMethod):
            Response[model.__returning__].model_rebuild()


prepare(*USED_TYPES, *USED_METHODS)
