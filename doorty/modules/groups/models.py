__all__ = (
    "LANGUAGES",
    "MAX_MINUTES",
    "TIMEOUT_ACTIONS",
    "GroupSettings",
    "GroupSettingsUpdate",
)

from dataclasses import dataclass
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from doorty.config import ApplicationSettings
from doorty.config.models.templates import TemplatesSettings
from doorty.config.models.templates_uk import UKRAINIAN_TEMPLATES

Language = Literal["en", "uk"]
TimeoutAction = Literal["remove", "ban"]

LANGUAGES = get_args(Language)
TIMEOUT_ACTIONS = get_args(TimeoutAction)
MAX_MINUTES = 60


@dataclass(frozen=True)
class GroupSettings:
    """Settings that work in a group."""

    chat_id: int
    title: str
    remove_user_after: int
    timeout_action: TimeoutAction
    language: Language

    @property
    def restore_permissions_time(self) -> int:
        """
        Calculate the time in minutes to restore permissions.
        """
        settings = ApplicationSettings()  # type: ignore
        return (
            self.remove_user_after
            + settings.default_settings.additional_delay_for_permissions
        )

    @property
    def longest_mute_time(self) -> int:
        """
        Calculate the longest time in minutes the bot can mute for.

        A longer limit was set by an administrator. The time of the group
        is not enough here, because it could be longer a moment ago.
        """
        return self.restore_permissions_time + max(
            MAX_MINUTES - self.remove_user_after, 0
        )

    @property
    def texts(self) -> TemplatesSettings:
        """
        Texts in the language of the group.
        """
        if self.language == "uk":
            return UKRAINIAN_TEMPLATES
        return ApplicationSettings().text_templates  # type: ignore


class GroupSettingsUpdate(BaseModel):
    """New values from an administrator, only what has to be changed."""

    model_config = ConfigDict(extra="forbid")

    remove_user_after: int = Field(default=0, ge=1, le=MAX_MINUTES)
    timeout_action: TimeoutAction = "remove"
    language: Language = "en"
