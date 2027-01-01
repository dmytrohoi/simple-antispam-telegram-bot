__all__ = ("BASE", "PUBLIC", "DeployError", "Target", "deploy")

import json
import os
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from aiogram.utils.token import TokenValidationError, validate_token
from dotenv import dotenv_values
from loguru import logger
from pydantic import ValidationError

from doorty.config import OLD_PREFIX, PREFIX, Settings

from . import NAMES

if TYPE_CHECKING:
    from collections.abc import Sequence

    from doorty.additions import Addition

REQUIRED = {
    "telegram__token": "Get it from @BotFather",
    "administrators": (
        "Write there your Telegram ID, or * to let everybody add the bot to "
        "groups"
    ),
}


def get_public_additions() -> "Sequence[Addition]":
    """
    Get additions of the public bot, the base bot does not load them.
    """
    from doorty.public import doorty

    return doorty.additions


@dataclass(frozen=True)
class Target:
    """
    What is deployed.

    Attributes:
        env_file: The file with the settings.
        config: The file with the config of Wrangler.
        database: The name of the database.
        required: Settings that have to be there, and how to get them.
        get_additions: Gets additions, their settings are checked too.

    """

    env_file: str
    config: str
    database: str
    required: dict[str, str] = field(default_factory=lambda: REQUIRED)
    get_additions: "Callable[[], Sequence[Addition]]" = tuple


BASE = Target(".env", "wrangler.jsonc", "doorty")
PUBLIC = Target(
    ".env.public",
    "public.jsonc",
    "doorty-public",
    REQUIRED
    | {
        "dashboard__address": (
            "It is the main address of the bot, like https://bot.example.com"
        ),
        "dashboard__client_secret": (
            "Get it from @BotFather: Bot Settings, Login Widget"
        ),
        "multi_bots__token_key": "Make it with: openssl rand -base64 32",
        "multi_bots__webhook_key": "Make it with: openssl rand -hex 32",
    },
    get_public_additions,
)


class DeployError(Exception):
    """The settings are not ready or Cloudflare did not accept the bot."""


def run(target: Target, *args: str) -> int:
    """
    Run a command of Wrangler, it asks to sign in to Cloudflare if needed.
    """
    uv = os.environ.get("UV", "uv")
    command = [uv, "run", "--group", "cloudflare", "pywrangler", *args]
    if target != BASE:
        command += ["--config", target.config]
    return subprocess.run(command, check=False).returncode


def get_secrets(target: Target) -> tuple[dict[str, str], str | None]:
    """
    Get settings of the bot, other values stay on this computer.

    Returns:
        tuple[dict[str, str], str | None]: Settings with their names, and the
            main address if an addition has it.

    """
    file = target.env_file
    secrets = {
        name: value
        for name, value in dotenv_values(file).items()
        if value is not None and name.startswith((PREFIX, OLD_PREFIX))
    }
    for name, advice in target.required.items():
        if not secrets.keys() & {PREFIX + name, OLD_PREFIX + name}:
            raise DeployError(
                f"There is no {PREFIX}{name} in {file}. {advice}"
            )
    # Wrong values have to be found here and not after the deploy
    address = None
    try:
        settings = Settings(_env_file=file)  # type: ignore
        validate_token(settings.telegram.token.get_secret_value())
        for addition in target.get_additions():
            if addition.settings_type:
                values = addition.settings_type(_env_file=file)  # type: ignore
                address = getattr(values, "address", address)
    except (ValidationError, TokenValidationError) as e:
        raise DeployError(f"Wrong settings in {file}. {e}") from None
    if not settings.administrators:
        logger.warning(
            "Nobody can add the bot to groups, doorty_administrators is empty"
        )
    return {**secrets, NAMES: ",".join(secrets)}, address


def deploy(target: Target = BASE) -> str | None:
    """
    Send the bot, its settings and tables of the database to Cloudflare.

    Returns:
        str | None: The main address, None if only Cloudflare knows it.

    """
    secrets, address = get_secrets(target)
    if run(target, "d1", "info", target.database) and run(
        target, "d1", "create", target.database, "--update-config=false"
    ):
        raise DeployError("The database is not created")
    if run(target, "d1", "migrations", "apply", "DB", "--remote"):
        raise DeployError("The database is not updated")

    host = urlsplit(address or "").netloc
    # Cloudflare gives these addresses itself
    is_own_domain = host and not host.endswith(".workers.dev")
    domain = ["--domain", host] if is_own_domain else []
    # Only this user can read the folder, it is deleted after the deploy
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "secrets.json"
        file.write_text(json.dumps(secrets))
        if run(target, "deploy", *domain, "--secrets-file", str(file)):
            raise DeployError("The bot is not deployed")
    return address
