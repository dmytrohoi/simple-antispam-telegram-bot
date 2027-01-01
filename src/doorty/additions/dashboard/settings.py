__all__ = ("DashboardSettings", "is_owner")

import re
from typing import TYPE_CHECKING, Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from doorty.config import PREFIX

if TYPE_CHECKING:
    from doorty.house import House


class DashboardSettings(BaseSettings):
    """Settings of the dashboard, like doorty_dashboard__address."""

    model_config = SettingsConfigDict(
        env_prefix=f"{PREFIX}dashboard__",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # Do not print the secret in validation errors
        hide_input_in_errors=True,
    )

    address: str = Field(
        description="The main address, sign-in works only there"
    )
    client_secret: SecretStr = Field(
        min_length=1,
        description="Client Secret from Login Widget in @BotFather",
    )
    client_id: str = Field(
        default="",
        description="Client ID, only if it is not the ID of the bot",
    )
    owners: Annotated[list[int], NoDecode] = Field(
        default_factory=list,
        validation_alias=f"{PREFIX}owners",
        description=(
            "IDs of people who see statistics of all bots and get messages "
            "about problems. Nobody does if the list is empty"
        ),
    )
    request_limit: int = Field(
        default=100_000,
        ge=0,
        description=(
            "Requests in a day on the free plan of Cloudflare, 0 on Workers "
            "Paid: it has no daily limit"
        ),
    )
    login_url: str = Field(
        default="https://oauth.telegram.org",
        description="Address of Telegram Login",
    )

    @field_validator("address")
    @classmethod
    def check_address(cls, v: str) -> str:
        """
        Allow only an address without a path, browsers send it like this.
        """
        v = v.strip().rstrip("/").lower()
        is_local = re.fullmatch(r"http://(localhost|127\.0\.0\.1)(:\d+)?", v)
        if not is_local and not re.fullmatch(r"https://[a-z0-9.-]+(:\d+)?", v):
            raise ValueError("it has to be like https://bot.example.com")
        return v

    @field_validator("owners", mode="before")
    @classmethod
    def decode_owners(cls, v: str | list[int]) -> list[int]:
        """
        Read "111,222". There is no way to show statistics to everybody.
        """
        if not isinstance(v, str):
            return v
        return [int(x) for x in v.split(",") if x.strip()]


def is_owner(house: "House", user_id: int) -> bool:
    """
    Check if a person is an owner of the whole service.
    """
    return user_id in house.read(DashboardSettings).owners
