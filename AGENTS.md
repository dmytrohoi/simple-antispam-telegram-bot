# Doorty

A Telegram bot that asks new members of a group to press a button. Those who stay silent are removed. The same Python code runs on a server and on Cloudflare Workers.

## Commands

| What | Command |
|---|---|
| Install | `uv sync` |
| Quick tests | `uv run pytest` |
| Long tests: the whole bot on both platforms, about 4 minutes, needs Node.js | `uv run --group cloudflare pytest -m slow` |
| Style | `uv run ruff check` |
| Try it with a fake Telegram, without any accounts | `uv run --group cloudflare python -m tests.local` |
| Container. It starts the real bot from `.env` | `docker compose -f compose.prod.yml up -d --build` |

Some tests measure time. If one of them fails while the computer is busy, run it again alone before you look for a fault. `test_story[start_server]` can run next to one of the other long tests. Do not start the two that use Wrangler at the same time: one can fail with "Address already in use".

## Where things are

- `src/doorty/bot.py`: the base bot, with no additions. `public.py`: the same bot with the dashboard and bots of other people.
- `door.py` is one bot, `house.py` is all bots of one place, `web.py` is everything that comes to the address on Cloudflare.
- `modules/bot/routes`: what the bot does in Telegram. `modules/bot/remove_silent.py`: what happens when the time is over.
- `additions`: the dashboard and connected bots. An addition is a class from `additions/base.py`.
- `server` (aiohttp, SQLite) and `cloudflare` (D1, Durable Objects): the two platforms.
- `cloudflare/clock.py`: the only clock on Cloudflare. It has everybody who waits, and rings at most once a minute: it removes silent people, gives additions what has happened, and starts their jobs. Only if that is too much for one run, the next one follows at once.
- `config/models/templates.py` and `templates_uk.py`: texts of the bot, English and Ukrainian. `profile.py`: what people see in Telegram before they press Start.
- `migrations`: tables, additions have their own folders.
- `wrangler.jsonc`: the base bot on Cloudflare. `public.jsonc`: the public one.
- `website`: https://do.orty.md. `hosting`: its settings for Cloudflare, and the redirect from the old address.
- Guides for people: `README.md` (server), `CLOUDFLARE.md`, `PUBLIC.md` (the public bot).

## Rules of the code

- The rules of the door do not import a platform, and the base bot does not import additions. `tests/test_platforms.py` checks both.
- Import `cloudflare/light_aiogram.py` before aiogram in a Worker: it has only 128 MB of memory.
- In a Worker a timer of Python can't be stopped, and Cloudflare counts the time until it rings. Use `cloudflare/timeout.py` and not `asyncio.timeout` or `asyncio.wait_for`.
- A failure must not stop the bot: catch it, write it to the log, go on. That is why `BLE001` is off. But raise or retry `TEMPORARY_ERRORS`, or a new member is never checked. If a check of rights fails, the answer is no.
- Texts that people see in Telegram are in English and Ukrainian. The dashboard with its messages, the site and the guides are in English.
- Text from people and from Telegram is escaped before it is shown.
- A function gets a docstring if its name does not say everything. A comment says why, not what.
- A change of behaviour gets a test, and a change of a setting gets its line in the guides and in the `.template` files.
- `dependencies` in `pyproject.toml` go into the Worker too. Packages only for a server go into the group `server`. `pylock.toml` has the packages for Cloudflare, `uv.lock` has all of them.

## Do not break

- **Rights:** ask Telegram before every change of a group, on the server and not in the page. A button and a page can be faked. A group or a bot of another person looks like it does not exist.
- **Owners** of the public bot see numbers of the whole service, but no names of groups of other people.
- **Tokens** are never in logs, errors or answers. Tokens of connected bots are stored only encrypted. Keep `invocation_logs`, `traces` and `diagnose` of loguru off: they would show tokens.
- An empty `doorty_administrators` means nobody can add the bot, `*` means everybody.
- Old settings that start with `sastb_` still work.
- **Migrations of the database:** never edit or rename one that exists, add a new file. They run before the new code is live, so the old code has to work with them. A new folder goes into `migrations_pattern` in `public.jsonc`.
- **Durable Objects:** never change an existing tag or class in `migrations` of the two configs, add a new tag. The class has to be exported from the entry file in `src`. The name `clock` in `cloudflare/clock.py` stays too: an object with another name does not know who waits. `code_update_strategy` stays `immediate`: an object that still has the old code does not understand calls of the new one.
- **The two configs** need different names, databases and `namespace_id`. A new address that the server answers goes into `run_worker_first` in `public.jsonc`.
- `doorty_multi_bots__webhook_key` can't change, or connected bots stop. To change `doorty_multi_bots__token_key`, keep the old one in `doorty_multi_bots__token_key_old`.
- One bot works only in one place at a time.

## Dangers

- `.env` and `.env.public` can hold tokens of bots that guard real groups. Do not read them, and do not start or deploy the bot with them to try something: use `tests.local`.
- Commit, push, deploy, DNS and settings of a live bot: each only when the owner asks for it.
- Deploys: `uv run python -m doorty deploy`, with `--public` for the public bot. The site: `npx wrangler@4 deploy --config hosting/site.jsonc`. After a deploy, open the address of the bot once, `/connect` for the public one. A push to `main` that changes `website` also publishes it to GitHub Pages.
