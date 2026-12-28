__all__ = ("MultiBotsSettings",)

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from doorty.config import PREFIX

from .tokens import read_key


class MultiBotsSettings(BaseSettings):
    """Settings of other bots, like doorty_multi_bots__token_key."""

    model_config = SettingsConfigDict(
        env_prefix=f"{PREFIX}multi_bots__",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
        # Do not print the keys in validation errors
        hide_input_in_errors=True,
    )

    token_key: SecretStr = Field(
        description=(
            "Encrypts tokens of bots, 32 random bytes in base64. Make it with: "
            "openssl rand -base64 32"
        ),
    )
    token_key_old: SecretStr | None = Field(
        default=None,
        description="The previous key, while tokens move to the new one",
    )
    webhook_key: SecretStr = Field(
        min_length=32,
        description=(
            "Passwords of webhooks are made from it. Make it with: "
            "openssl rand -hex 32"
        ),
    )

    @field_validator("token_key", "token_key_old")
    @classmethod
    def check_key(cls, v: SecretStr | None) -> SecretStr | None:
        """
        Find a wrong key before the first bot is connected.
        """
        if v is not None:
            read_key(v)
        return v
