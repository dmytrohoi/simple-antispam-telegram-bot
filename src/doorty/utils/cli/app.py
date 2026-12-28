__all__ = ("click_app",)

import asyncio
from functools import wraps
from click import ClickException, Group, echo, option


click_app = Group(
    name="doorty",
    help="Doorty CLI",
    invoke_without_command=True,
    no_args_is_help=True,
    add_help_option=True,
)


def awaitable(f):
    """Allow using async functions in commands."""

    @wraps(f)
    def wrapper(*args, **kwargs):
        """
        Wrap async function run.

        :param args: list of arguments
        :param kwargs: dict of arguments

        """
        # Not at the top: the deploy also has to work on Windows
        try:
            from uvloop import new_event_loop
        except ImportError:
            new_event_loop = None

        with asyncio.Runner(loop_factory=new_event_loop) as runner:
            return runner.run(f(*args, **kwargs))

    return wrapper


@click_app.command(name="start", help="Start the bot")
@awaitable
async def start():
    """
    Start the bot.
    """
    from .setup_logging import setup_logging

    setup_logging()

    from doorty.bot import doorty
    from doorty.config import Settings
    from doorty.server.app import Server, SetupError

    try:
        await Server(doorty, Settings()).start()  # type: ignore
    except SetupError:
        # It is already in the log
        raise SystemExit(1) from None


@click_app.command(
    name="profile",
    help="Fill the profile of the public bot, its token is in .env.public",
)
@option(
    "--avatar",
    is_flag=True,
    help="Send the avatar also if the bot already has one",
)
@awaitable
async def profile(avatar: bool):
    """
    Fill the profile of the public bot.
    """
    from doorty.profile import ProfileError, fill

    try:
        await fill(".env.public", replace_avatar=avatar)
    except ProfileError as e:
        raise ClickException(str(e)) from None


@click_app.command(name="deploy", help="Send the bot to Cloudflare")
@option(
    "--public",
    is_flag=True,
    help="Send the public bot with the dashboard, its settings are in "
    ".env.public",
)
def deploy(public: bool):
    """
    Send the bot to Cloudflare.
    """
    from doorty.cloudflare import deploy as cloudflare

    try:
        address = cloudflare.deploy(
            cloudflare.PUBLIC if public else cloudflare.BASE
        )
    except cloudflare.DeployError as e:
        raise ClickException(str(e)) from None
    if address:
        text = f"Open {address}/connect once"
    else:
        text = "Open the https://….workers.dev address from the text above once"
    echo(f"\n{text}, it connects the bot to Telegram.")
