<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/security-dark.svg">
  <img src="assets/readme/security-light.svg" width="100%" alt="Found a hole in the door? A robot looks through a hole in a door.">
</picture>

# Security of Doorty

**Found a security problem? Please don't open a public issue.** Somebody else can use it before it is fixed.

1. Open [Report a vulnerability](https://github.com/dmytrohoi/simple-antispam-telegram-bot/security/advisories/new). Only the maintainer sees it.
2. Write what happens and how to repeat it.
3. Don't include real bot tokens or data of other people.

Please wait for a fix before you write about it in public.

## Which versions get fixes

Only the newest code on `main`.

## If your bot token leaked

Send `/revoke` to [@BotFather](https://t.me/BotFather), put the new token into `.env` and start the bot again. On Cloudflare, run `uv run python -m doorty deploy` and open the address of the bot.
