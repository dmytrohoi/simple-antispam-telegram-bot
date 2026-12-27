__all__ = ("deploy",)

import json
import os
import subprocess
import tempfile
from pathlib import Path

from aiogram.utils.token import TokenValidationError, validate_token
from dotenv import dotenv_values
from loguru import logger
from pydantic import ValidationError

from doorty.config import OLD_PREFIX, PREFIX, Settings

from . import NAMES

DATABASE = "doorty"
REQUIRED = {
    "telegram__token": "Get it from @BotFather",
    "administrators": (
        "Write there your Telegram ID, or * to let everybody add the bot to "
        "groups"
    ),
}


class DeployError(Exception):
    """The settings are not ready or Cloudflare did not accept the bot."""


def run(*args: str) -> int:
    """
    Run a command of Wrangler, it asks to sign in to Cloudflare if needed.
    """
    uv = os.environ.get("UV", "uv")
    return subprocess.run(
        [uv, "run", "--group", "cloudflare", "pywrangler", *args], check=False
    ).returncode


def get_secrets() -> dict[str, str]:
    """
    Get settings of the bot from .env, other values stay on this computer.
    """
    secrets = {
        name: value
        for name, value in dotenv_values(".env").items()
        if value is not None and name.startswith((PREFIX, OLD_PREFIX))
    }
    for name, advice in REQUIRED.items():
        if not secrets.keys() & {PREFIX + name, OLD_PREFIX + name}:
            raise DeployError(f"There is no {PREFIX}{name} in .env. {advice}")
    # Wrong values have to be found here and not after the deploy
    try:
        settings = Settings()  # type: ignore
        validate_token(settings.telegram.token.get_secret_value())
    except (ValidationError, TokenValidationError) as e:
        raise DeployError(f"Wrong settings in .env. {e}") from None
    if not settings.administrators:
        logger.warning(
            "Nobody can add the bot to groups, doorty_administrators is empty"
        )
    return {**secrets, NAMES: ",".join(secrets)}


def deploy():
    """
    Send the bot, its settings and tables of the database to Cloudflare.
    """
    secrets = get_secrets()
    if run("d1", "info", DATABASE) and run(
        "d1", "create", DATABASE, "--update-config=false"
    ):
        raise DeployError("The database is not created")
    if run("d1", "migrations", "apply", "DB", "--remote"):
        raise DeployError("The database is not updated")

    # Only this user can read the folder, it is deleted after the deploy
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "secrets.json"
        file.write_text(json.dumps(secrets))
        if run("deploy", "--secrets-file", str(file)):
            raise DeployError("The bot is not deployed")
