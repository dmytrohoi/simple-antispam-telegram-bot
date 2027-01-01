__all__ = ("DefaultSettings",)

from typing import Literal

from pydantic import BaseModel, Field


class DefaultSettings(BaseModel):
    """Settings for groups that did not choose their own."""

    remove_user_after: int = Field(
        default=5,
        description="Time in minutes to remove user after confirmation",
    )
    additional_delay_for_permissions: int = Field(
        default=2,
        description=(
            "Time in minutes to delay for permissions that adds to "
            "remove_user_after time"
        ),
    )
    timeout_action: Literal["remove", "ban"] = Field(
        default="remove",
        description=(
            "What to do with users who did not confirm in time: "
            "remove (they can join again) or ban"
        ),
    )
    language: Literal["en", "uk"] | None = Field(
        default=None,
        description=(
            "Language of the bot, by default it depends on the person "
            "who adds the bot"
        ),
    )
