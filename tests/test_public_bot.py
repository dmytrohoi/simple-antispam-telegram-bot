"""
The story of the public bot in the real Workers runtime.

    uv run --group cloudflare pytest -m slow

"""

import json
import shutil
import time
from collections import namedtuple

import pytest

from .public import make_launch, make_token
from .public_server import (
    MAIN,
    OWN,
    Visitor,
    start_public_bot,
    stop,
)
from .test_whole_bot import OWNER, TOKEN, wait_for

pytestmark = pytest.mark.slow

User = namedtuple("User", "id first_name")
GROUP = {"id": -1001111111111, "type": "supergroup", "title": "Neighbours"}
NEIGHBOUR = {"id": 2, "is_bot": False, "first_name": "Taras"}
OWN_TOKEN = make_token(OWN)
NEW_TOKEN = make_token(OWN, "C")


@pytest.fixture
def program(tmp_path):
    if not shutil.which("node"):
        pytest.skip("Node.js is not installed")
    program = start_public_bot(tmp_path)
    try:
        yield program
    except BaseException:
        print(program.log.read_text()[-6000:])
        print(program.telegram.calls[-5:])
        raise
    finally:
        stop(program)


def test_story_of_the_public_bot(program):
    telegram = program.telegram
    stranger = Visitor(program)
    webhook = telegram.webhooks[MAIN]
    assert webhook["url"] == f"{program.address}/doorty/webhook"

    # Pages are shown by Cloudflare itself, with their own protection
    for path, kind in (("/", "text/html"), ("/app.js", "javascript")):
        status, headers, text = stranger.open("GET", path)
        assert status == 200 and kind in headers["Content-Type"]
        assert "default-src 'none'" in headers["Content-Security-Policy"]
        assert len(text) > 100
    assert stranger.open("GET", "/no-such-page")[0] == 404
    assert stranger.call("GET", "me") == (401, {"error": "signed_out"})
    status, headers, text = stranger.open("GET", "/api/public")
    assert (status, headers["Access-Control-Allow-Origin"]) == (200, "*")
    assert json.loads(text)["bot"]["username"] == "doorty_bot"

    # The clock works by itself, nobody has called the timer yet
    wait_for(lambda: telegram.of("getWebhookInfo"), 20)
    [button] = telegram.of("setChatMenuButton")
    assert json.loads(button["menu_button"]) == {
        "type": "web_app",
        "text": "Dashboard",
        "web_app": {"url": program.address},
    }

    # The page inside Telegram
    status, answer = stranger.call("POST", "telegram", {
        "launch": make_launch(User(NEIGHBOUR["id"], "Taras"), TOKEN),
    })
    assert status == 200, answer
    assert stranger.cookies == {}
    status, _, text = stranger.open("GET", "/api/me", headers={
        "Authorization": f"Bearer {answer['session']}",
    })
    assert (status, json.loads(text)["id"]) == (200, NEIGHBOUR["id"])
    assert stranger.call("GET", "me")[0] == 401

    # The owner of the service signs in, then a neighbour with their own bot
    owner = Visitor(program).sign_in(1)
    me = owner.get("me")
    assert (me["id"], me["is_owner"]) == (1, True)
    neighbour = Visitor(program).sign_in(2)
    assert neighbour.call("POST", "bots", {"token": "x"}) == (
        400, {"error": "bad_token"},
    )
    status, answer = neighbour.call("POST", "bots", {"token": OWN_TOKEN})
    assert status == 200, answer
    assert answer["bot"]["id"] == OWN
    assert telegram.webhooks[OWN]["url"] == (
        f"{program.address}/doorty/webhook/{OWN}"
    )
    assert (
        telegram.webhooks[OWN]["secret_token"] != webhook["secret_token"]
    )

    # It works, and only for its owner
    program.use(OWN).start(NEIGHBOUR)
    check = neighbour.get(f"bots/{OWN}/check")
    assert (check["token"], check["webhook"]) == (True, "ok")
    assert check["started_at"] and check["last_update_at"]

    # A call to Telegram that gets stuck is sent again
    telegram.stuck.add("answerCallbackQuery")
    started_at = time.time()
    chat = {"id": NEIGHBOUR["id"], "type": "private"}
    program.press(NEIGHBOUR, "trial", chat=chat)
    assert "The door is open" in telegram.of("editMessageText")[-1]["text"]
    assert not telegram.stuck
    assert time.time() - started_at < 11
    program.add_bot(GROUP, by=OWNER)
    assert telegram.of("leaveChat")[-1]["bot_id"] == OWN
    program.add_bot(GROUP, by=NEIGHBOUR, is_on=False)
    [group] = neighbour.get("groups")["groups"]
    assert (group["title"], group["is_ready"]) == ("Neighbours", False)
    program.give_rights(GROUP, by=NEIGHBOUR)
    path = f"groups/{OWN}/{GROUP['id']}"
    assert neighbour.get(path)["is_ready"] is True

    # New rules work for the next person
    assert neighbour.call(
        "PATCH", path, {"remove_user_after": 1, "language": "uk"}
    )[0] == 200
    program.come(GROUP, 50)
    assert "Вітаємо" in telegram.of("sendMessage")[-1]["text"]
    program.click(GROUP, 50)
    program.come(GROUP, 51)
    program.come(GROUP, 52)
    program.go(GROUP, 52)

    # Nobody sees the group of another person
    assert stranger.call("GET", path)[0] == 401
    visitor = Visitor(program).sign_in(3)
    for name in (path, f"bots/{OWN}", "overview"):
        assert visitor.call("GET", name) == (404, {"error": "not_found"})

    # The timer of another bot works too
    [silent] = wait_for(lambda: telegram.of("unbanChatMember"), 90)
    assert (silent["bot_id"], silent["user_id"]) == (OWN, "51")
    time.sleep(1)
    group = neighbour.get(f"{path}?days=7")
    [day] = group["days"]
    assert {k: v for k, v in day.items() if v and k != "day"} == {
        "joined": 3, "confirmed": 1, "left": 1, "removed": 1,
    }
    assert group["events"][0]["name"] == "removed"

    # The group becomes a supergroup, its settings and numbers stay
    old, new = GROUP["id"], {**GROUP, "id": GROUP["id"] - 1}
    program.move(GROUP, new["id"])
    assert neighbour.call("GET", path)[0] == 404
    path = path.replace(str(old), str(new["id"]))
    group = neighbour.get(path)
    assert group["settings"]["language"] == "uk"
    assert group["days"] == [day]

    # The owner of the service sees numbers, but not names
    overview = owner.get("overview")
    assert overview["totals"]["joined"] == 3
    assert [x["id"] for x in overview["bots"]] == [MAIN, OWN]
    assert overview["main_bot"]["webhook"]["is_set"] is True
    assert "Neighbours" not in str(overview)
    assert owner.get("overview/groups")["groups"][0]["chat_id"] == new["id"]

    # The timer of Cloudflare connects the main bot again
    telegram.webhooks.pop(MAIN)
    assert program.tick() == 200
    wait_for(lambda: MAIN in telegram.webhooks, 10)

    # The token is replaced in @BotFather, then the bot is disconnected
    telegram.revoked.add(OWN_TOKEN)
    assert neighbour.get(f"bots/{OWN}/check")["token"] is False
    assert neighbour.get("me")["bots"][0]["is_working"] is False
    assert neighbour.call("POST", "bots", {"token": NEW_TOKEN})[0] == 200
    assert neighbour.get("me")["bots"][0]["is_working"] is True
    program.come(new, 53)
    assert telegram.of("sendMessage")[-1]["chat_id"] == str(new["id"])
    secret = program.get_secret()
    assert neighbour.call("DELETE", f"bots/{OWN}") == (200, {})
    assert OWN not in telegram.webhooks
    assert neighbour.get("me")["bots"] == []
    assert neighbour.call("GET", path)[0] == 404
    count = len(telegram.calls)
    message = {"chat": new, "message_id": 1, "date": 1, "text": "/settings"}
    assert program.request(
        program.webhook, {"update_id": 9999, "message": message}, secret
    )[0] == 200
    assert len(telegram.calls) == count

    # Limits work, and signing out too
    assert neighbour.call("DELETE", "session")[0] == 200
    assert neighbour.call("GET", "me")[0] == 401
    statuses = {stranger.open("GET", "/login")[0] for _ in range(30)}
    assert statuses == {303, 429}

    # Tokens are passwords, they can't be in logs or in the database
    log = program.log.read_text()
    for token in (TOKEN, OWN_TOKEN, NEW_TOKEN):
        assert token.split(":")[1] not in log
    program.stop()
    # The database and groups. Wrangler also has a store with addresses of
    # requests here, on Cloudflare it is turned off in the config
    state = program.log.parent / ".wrangler/state/v3"
    files = [
        x for name in ("d1", "do") for x in (state / name).rglob("*.sqlite*")
    ]
    assert len(files) > 2
    for file in files:
        data = file.read_bytes()
        assert OWN_TOKEN.split(":")[1].encode() not in data, file
        assert NEW_TOKEN.split(":")[1].encode() not in data, file
