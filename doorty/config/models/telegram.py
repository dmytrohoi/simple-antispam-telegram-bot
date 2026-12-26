__all__ = ("TelegramConfig",)

import re

from pydantic import BaseModel, Field, SecretStr, field_validator

# Values that were published in this repository
PUBLIC_WEBHOOK_SECRETS = ("so-secret-token", "test")


class BotInfo(BaseModel):
    """Bot information."""

    description: str = Field(
        default=(
            "Doorty checks new Telegram group members. Source code: "
            "https://github.com/dmytrohoi/simple-antispam-telegram-bot\n\n"
            "For advanced moderation, see "
            "@advancedguardbot."
        ),
        max_length=200,
        description="Description of the bot",
    )
    short_description: str = Field(
        default=(
            "Doorty source code - "
            "https://github.com/dmytrohoi/simple-antispam-telegram-bot\n\n"
            "Also check - @advancedguardbot."
        ),
        max_length=120,
        description="Short description of the bot",
    )


class TelegramConfig(BaseModel):
    """Telegram bot settings."""

    token: SecretStr = Field(..., description="Telegram bot token")

    # Server settings
    host: str = Field("0.0.0.0", description="Host for the bot")
    port: int = Field(8080, description="Port for the bot")
    webhook_path: str = Field(
        "/doorty/webhook",
        description="Webhook path for the bot",
    )
    webhook_secret_token: SecretStr = Field(
        ...,
        description="Webhook secret token for the bot",
    )
    webhook_base_url: str = Field(
        ...,
        description="Webhook base URL for the bot",
    )
    info: BotInfo = BotInfo()

    @field_validator("webhook_secret_token")
    @classmethod
    def check_webhook_secret_token(cls, v: SecretStr) -> SecretStr:
        """
        Reject webhook secrets that are public or not allowed by Telegram.
        """
        secret = v.get_secret_value()
        if secret in PUBLIC_WEBHOOK_SECRETS:
            raise ValueError("this value is public, use your own random one")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret):
            raise ValueError("use 1-256 characters: A-Z, a-z, 0-9, _ and -")
        return v

    @property
    def webhook_url(self) -> str:
        """
        Generate the webhook URL for the bot.
        """
        return f"{self.webhook_base_url.rstrip('/')}{self.webhook_path}"
