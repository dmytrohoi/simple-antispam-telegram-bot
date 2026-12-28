__all__ = ("EVERYONE", "OLD_PREFIX", "PREFIX", "Settings")

from typing import Annotated, Literal

from pydantic import field_validator, Field
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    EnvSettingsSource,
    NoDecode,
    SettingsConfigDict,
)

from .models.default_settings import DefaultSettings
from .models.groups import GroupsConfig
from .models.scheduler import SchedulerConfig
from .models.telegram import TelegramConfig
from .models.templates import TemplatesSettings


PREFIX = "doorty_"
# The project had another name before, its settings still work
OLD_PREFIX = "sastb_"
# In place of IDs of administrators
EVERYONE = "*"


class Settings(BaseSettings):
    """
    Application settings for Doorty.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        env_prefix=PREFIX,
        case_sensitive=True,
        extra="ignore",
        # Do not print the token in validation errors
        hide_input_in_errors=True,
    )

    administrators: Annotated[list[int] | Literal["*"], NoDecode] = Field(
        default_factory=list,
        description=(
            "IDs of people who can add the bot to groups, or * if everyone "
            "can. Nobody can do it if the list is empty"
        ),
    )

    telegram: TelegramConfig
    scheduler: SchedulerConfig = SchedulerConfig()
    groups: GroupsConfig = GroupsConfig()
    default_settings: DefaultSettings = DefaultSettings()
    text_templates: TemplatesSettings = TemplatesSettings()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        """
        Read settings with the old prefix too, the new one is more important.
        """
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            EnvSettingsSource(settings_cls, env_prefix=OLD_PREFIX),
            DotEnvSettingsSource(
                settings_cls,
                env_file=dotenv_settings.env_file,
                env_prefix=OLD_PREFIX,
            ),
            file_secret_settings,
        )

    @field_validator('administrators', mode='before')
    @classmethod
    def decode_administrators(cls, v: str | list[int]) -> list[int] | str:
        if not isinstance(v, str):
            # The default value
            return v
        names = [x.strip() for x in v.split(',') if x.strip()]
        return EVERYONE if EVERYONE in names else [int(x) for x in names]
