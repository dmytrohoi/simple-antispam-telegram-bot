__all__ = ("click_app",)

import asyncio
from functools import wraps
from click import ClickException, Group, echo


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


@click_app.command(name="deploy", help="Send the bot to Cloudflare")
def deploy():
    """
    Send the bot to Cloudflare.
    """
    from doorty.cloudflare import deploy as cloudflare

    try:
        cloudflare.deploy()
    except cloudflare.DeployError as e:
        raise ClickException(str(e)) from None
    echo(
        "\nOpen the https://….workers.dev address from the text above once, "
        "it connects the bot to Telegram."
    )
