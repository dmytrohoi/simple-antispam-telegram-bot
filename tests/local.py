"""
Try the public bot on this computer, without Telegram and Cloudflare accounts:

    uv run --group cloudflare python -m tests.local

The Worker and the pages are real, Telegram is fake: you choose who signs in,
and press its buttons on the second address. Changed files in "src" are not
used until the next start.
"""

import json
import random
import signal
import sys
import tempfile
import time
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .public import make_token
from .public_server import (
    CONFIG,
    MAIN,
    OWN,
    PEOPLE,
    start_public_bot,
    stop,
)
from .test_whole_bot import run_wrangler

PORT = 8788
GROUPS = {
    -1001: ("Neighbours of Lypova 5", [1, 2]),
    -1002: ("Board games on Fridays", [1]),
    -1003: ("Cats and their people", [2]),
}
HELP = """What the fake Telegram can do. Open the address or use curl:

/control/start?bot=ID&user=1            a person presses Start in the bot
/control/add?bot=ID&chat=-1009&user=1   a person adds the bot to a group
                     &rights=0          ... without the right to ban
/control/rights?bot=ID&chat=-1009       give the right to ban
                     &on=0              ... or take it
/control/join?bot=ID&chat=-1009&guest=50     a new member comes
                     &count=20               ... 20 of them
/control/press?bot=ID&chat=-1009&guest=50    they press the button
/control/leave?bot=ID&chat=-1009&guest=50    they leave
/control/move?bot=ID&chat=-1009&to=-1010     the group becomes a supergroup
/control/remove?bot=ID&chat=-1009       the bot is removed from the group
/control/revoke?bot=ID                  the token is replaced in @BotFather
/control/fail?method=getMe&code=502     Telegram answers with an error
/control/tick                           the timer, every 10 minutes for real
/control/calls?method=sendMessage       the last requests of the bots
"""


def make_control(program):
    """Get a function that plays Telegram."""
    telegram = program.telegram

    def control(name, query):
        name = name.strip("/")
        if not name:
            return HELP + get_state(program)
        bot_id = int(query.get("bot", MAIN))
        chat_id = int(query.get("chat", -1009))
        user = {
            "id": int(query.get("user", 1)),
            "is_bot": False,
            "first_name": "?",
        }
        guest = int(query.get("guest", random.randrange(1000, 9999)))
        title = GROUPS.get(chat_id, (query.get("title", "New group"),))[0]
        chat = {"id": chat_id, "type": "supergroup", "title": title}
        if bot_id not in telegram.webhooks and name not in ("calls", "fail"):
            raise ValueError(f"The bot {bot_id} is not connected")
        program.use(bot_id)
        match name:
            case "start":
                program.start(user)
            case "add":
                program.add_bot(chat, user, query.get("rights", "1") != "0")
            case "rights":
                program.give_rights(chat, user, query.get("on", "1") != "0")
            case "join":
                for i in range(int(query.get("count", 1))):
                    program.come(chat, guest + i)
            case "press":
                program.click(chat, guest)
            case "leave":
                program.go(chat, guest)
            case "move":
                program.move(chat, int(query.get("to", chat_id - 1)))
            case "remove":
                program.remove_bot(chat, user)
            case "revoke":
                telegram.revoked.add(query.get("token", make_token(bot_id)))
            case "fail":
                telegram.errors[query["method"]] = int(query.get("code", 0))
            case "tick":
                program.tick()
            case "calls":
                calls = [
                    x
                    for x in telegram.calls
                    if query.get("method", x[0]) == x[0]
                ]
                return "".join(
                    f"{json.dumps(x, ensure_ascii=False)}\n"
                    for x in calls[-20:]
                )
            case _:
                raise ValueError(f"There is no {name}, see /control")
        return f"Done, guest {guest}\n" if name == "join" else "Done\n"

    return control


def get_state(program):
    """Show bots and groups that the fake Telegram knows."""
    lines = ["", "Tokens for “Connect your own bot”:"]
    lines += [f"  {make_token(x)}" for x in (OWN, OWN + 1, OWN + 2, OWN + 3)]
    lines += ["", "Bots that are connected now:"]
    lines += [f"  {x}" for x in program.telegram.webhooks]
    lines += ["", "Administrators of groups:"]
    lines += [
        f"  {user} in {chat}, can ban: {x['can_restrict_members']}"
        for (chat, user), x in program.telegram.people.items()
        if x["status"] == "administrator"
    ]
    return "\n".join(lines) + "\n"


def add_history(folder):
    """Make 90 days of numbers, as if the bot has worked for a long time."""
    lines, now = [], datetime.now(UTC)
    for number, (chat_id, (title, _)) in enumerate(GROUPS.items()):
        lines.append(
            "INSERT INTO groups (bot_id, chat_id, title) "
            f"VALUES ({MAIN}, {chat_id}, '{title}');"
        )
        for days in range(1, 90):
            day = (now - timedelta(days=days)).date()
            joined = random.randrange(3, 30 // (number + 1))
            confirmed = round(joined * random.uniform(0.4, 0.8))
            left = random.randrange(joined - confirmed + 1)
            values = (joined, confirmed, left, joined - confirmed - left)
            for table, names, keys in (
                ("group_stats", "bot_id, chat_id, day", (MAIN, chat_id)),
                ("stats", "bot_id, day", (MAIN,)),
            ):
                counters = 'joined, confirmed, "left", removed'
                sums = ", ".join(
                    f"{x} = {x} + excluded.{x}" for x in counters.split(", ")
                )
                lines.append(
                    f"INSERT INTO {table} ({names}, {counters}) VALUES "
                    f"({', '.join(map(str, keys))}, '{day}', "
                    f"{', '.join(map(str, values))}) "
                    f"ON CONFLICT DO UPDATE SET {sums};"
                )
    lines.append(
        "INSERT INTO stats (day, bot_id, joined, confirmed, \"left\", removed) "
        "SELECT '', 0, SUM(joined), SUM(confirmed), SUM(\"left\"), "
        "SUM(removed) FROM stats;"
    )
    file = folder / "history.sql"
    file.write_text("\n".join(lines))
    run_wrangler(
        folder, "d1", "execute", "DB", "--local", "--file", str(file), *CONFIG
    )


def add_groups(program):
    """Let the bot learn about groups from the history."""
    for chat_id, (_, people) in GROUPS.items():
        for user_id in people:
            program.telegram.allow(chat_id, user_id)
        program.telegram.allow(chat_id, MAIN, is_on=chat_id != -1003)
    program.tick()


def main():
    # Without it the Worker would stay after a usual "kill"
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    print("Starting, it takes about a minute...", flush=True)
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name).resolve()
        program = start_public_bot(folder, port, add_history)
        try:
            add_groups(program)
            program.telegram.control = make_control(program)
            print(
                f"\nThe dashboard:     {program.address}"
                f"\nThe fake Telegram: {program.telegram.url}/control"
                f"\nPeople who can sign in: {', '.join(PEOPLE.values())}"
                f"\nThe log of the Worker: {program.log}"
                "\nPress Ctrl+C to stop.",
                flush=True,
            )
            while program.process.poll() is None:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        except Exception:
            traceback.print_exc()
        finally:
            stop(program)


if __name__ == "__main__":
    main()
