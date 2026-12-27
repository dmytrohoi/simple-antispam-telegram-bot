__all__ = ("TelegramConfig",)

import hashlib
import hmac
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
    webhook_secret_token: SecretStr | None = Field(
        None,
        description=(
            "Webhook secret token for the bot, it is made from the bot token "
            "if it is not set"
        ),
    )
    webhook_base_url: str = Field(
        "",
        description=(
            "Webhook base URL for the bot, only for your own server. "
            "Cloudflare uses the address that you open"
        ),
    )
    api_url: str = Field(
        "https://api.telegram.org",
        description="Address of Telegram Bot API",
    )
    info: BotInfo = BotInfo()

    @field_validator("webhook_secret_token")
    @classmethod
    def check_webhook_secret_token(
        cls, v: SecretStr | None
    ) -> SecretStr | None:
        """
        Reject webhook secrets that are public or not allowed by Telegram.
        """
        secret = v.get_secret_value() if v else ""
        if not secret:
            return None
        if secret in PUBLIC_WEBHOOK_SECRETS:
            raise ValueError("this value is public, use your own random one")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret):
            raise ValueError("use 1-256 characters: A-Z, a-z, 0-9, _ and -")
        return v

    @property
    def webhook_secret(self) -> str:
        """
        Get the secret that Telegram has to send with every update.
        """
        if self.webhook_secret_token:
            return self.webhook_secret_token.get_secret_value()
        return hmac.new(
            self.token.get_secret_value().encode(),
            b"doorty webhook",
            hashlib.sha256,
        ).hexdigest()

    @property
    def webhook_url(self) -> str:
        """
        Generate the webhook URL for the bot.
        """
        return f"{self.webhook_base_url.rstrip('/')}{self.webhook_path}"
