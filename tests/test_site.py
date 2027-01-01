"""The site writes settings for the bot. They have to arrive as typed."""

import json
import re
import shutil
import subprocess
from html import unescape
from pathlib import Path

import pytest
from dotenv import dotenv_values

PAGE = Path(__file__).parent.parent / "website/index.html"
TEXTS = [
    "Welcome, {user}!\nWe <3 you & your \"friends\"",
    "Read <rules> first, it's fine",
    "No $TON for ${user}, it's $$",
    "&lt; \\$x # \\",
]
# The page warns about {} in a button
BUTTONS = [text.replace("{user}", "you") for text in TEXTS]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_texts_arrive_as_typed(tmp_path):
    functions = re.findall(r"^const (?:html|q)=.*$", PAGE.read_text(), re.MULTILINE)
    script = "\n".join([
        *functions,
        "const [texts, buttons] = JSON.parse(process.argv[1])",
        "texts.forEach((x, i) => console.log(`welcome${i}=${q(html(x))}`))",
        "buttons.forEach((x, i) => console.log(`button${i}=${q(x)}`))",
    ])
    env = tmp_path / ".env"
    env.write_text(
        subprocess.run(
            ["node", "-e", script, json.dumps([TEXTS, BUTTONS])],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    # Each setting is one line, also with a line break inside
    assert len(env.read_text().splitlines()) == 2 * len(TEXTS)
    values = dotenv_values(env)
    for number, text in enumerate(TEXTS):
        welcome = values[f"welcome{number}"]
        assert unescape(welcome) == text
        # Telegram refuses other signs, Docker Compose replaces words after $
        assert not re.search(r"[<>$]|&(?!(lt|gt|amp|#36);)", welcome)
        assert values[f"button{number}"] == BUTTONS[number]
    # In single quotes Docker Compose leaves them
    assert "button2='No $TON" in env.read_text()
