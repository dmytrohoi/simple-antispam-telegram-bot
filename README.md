<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/hero-dark.svg">
  <img src="assets/readme/hero-light.svg" width="100%" alt="Doorty: new members knock first. A guest and a robot wait in front of a house with a party. The guest presses “I’m not a bot” and comes in. The robot stays silent, and the floor opens under it.">
</picture>

# Doorty

**New people in your Telegram group press a button before they can write. No press, no entry.** Try it on [do.orty.md](https://do.orty.md).

<table>
  <tr>
    <td width="33%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="assets/readme/knock-dark.svg">
        <img src="assets/readme/knock-light.svg" width="100%" alt="">
      </picture>
      <b>They knock.</b> Doorty mutes a new member and shows a button.
    </td>
    <td width="33%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="assets/readme/welcome-dark.svg">
        <img src="assets/readme/welcome-light.svg" width="100%" alt="">
      </picture>
      <b>They press.</b> The door opens, and they can write.
    </td>
    <td width="33%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: dark)" srcset="assets/readme/goodbye-dark.svg">
        <img src="assets/readme/goodbye-light.svg" width="100%" alt="">
      </picture>
      <b>They stay silent.</b> After 5 minutes the floor opens. They can join again, or you can choose a ban.
    </td>
  </tr>
</table>

> [!NOTE]
> Doorty only guards the door. Telegram also sends it what people write, because it is an administrator, but it uses only its own commands and does not store the rest.

## Where will it run?

| | Cloudflare Workers | Your server |
|---|---|---|
| **You need** | A free Cloudflare account, uv and Node.js on your computer | A Linux server with Docker or Podman, a domain |
| **Address with HTTPS** | You get one | You set up a reverse proxy |
| **Price** | Free up to 100,000 messages a day in all your groups. Without a daily limit from $5 a month | The price of the server and the domain |
| **Your own welcome text** | A line in `.env` | A line in `.env` |
| **Settings of a group** | `/settings` | `/settings` |
| **Where the data is** | In your Cloudflare account | On your server |
| **Guide** | **[Set it up on Cloudflare](CLOUDFLARE.md)** | **[Set it up on your server](#set-it-up-on-your-server)** |

**Not sure?** Take Cloudflare if you don't have a server. Take the server if your groups are very big. It is the same bot in both places.

**Want a page with statistics, or a bot that other people can use too?** [Doorty for everybody](PUBLIC.md) adds a dashboard with a Telegram sign-in. People add your bot to their groups or connect their own bots. It works only on Cloudflare for now.

> [!IMPORTANT]
> One bot works only in one place. To move it, stop the old one first. If both run, the old one does not know who pressed the button, and can remove them.

## Set it up on your server

**Have these ready:** a Linux server with Docker or Podman, and a domain that points to it. Ports `80` and `443` have to be open.

<details>
<summary><b>Podman in place of Docker? Read this first</b></summary>

You need Podman 4.7 or newer and [docker-compose](https://github.com/docker/compose#linux) 2 or newer. Not `podman-compose`: it does not notice when `.env` changes.

Run this once. The first line lets `docker-compose` talk to Podman. With the other two the bot runs when you are signed out, and after a restart of the server:

```bash
systemctl --user enable --now podman.socket
systemctl --user enable podman-restart
sudo loginctl enable-linger $USER
```

As `root`, leave out `--user` and the last line.

Then write `podman compose` in place of `docker compose` in all commands, always as the same user.

Did `podman-compose` start the bot before? `docker-compose` does not see that container, so remove it first: `podman rm -f application`, or `doorty` if it has this name. Your data stays in `.docker/app`.

</details>

### <picture><img src="assets/readme/step-1.svg" alt="Step 1." width="38" align="absmiddle"></picture>&nbsp; Create the bot

Write to [@BotFather](https://t.me/BotFather), send `/newbot`, copy the token.

### <picture><img src="assets/readme/step-2.svg" alt="Step 2." width="38" align="absmiddle"></picture>&nbsp; Get the code

```bash
git clone https://github.com/dmytrohoi/simple-antispam-telegram-bot.git doorty
cd doorty
cp .env.template .env
```

### <picture><img src="assets/readme/step-3.svg" alt="Step 3." width="38" align="absmiddle"></picture>&nbsp; Fill in 3 settings

Open `.env`:

| Setting | What to put there |
|---|---|
| `doorty_telegram__token` | The token from [@BotFather](https://t.me/BotFather) |
| `doorty_telegram__webhook_base_url` | Your public address, like `https://bot.example.com`. It has to start with `https://` |
| `doorty_administrators` | Who can add the bot to groups: your Telegram ID from [@userinfobot](https://t.me/userinfobot). For several people: `111,222`. For everyone: `*`. **If it is empty, nobody can add the bot** |

### <picture><img src="assets/readme/step-4.svg" alt="Step 4." width="38" align="absmiddle"></picture>&nbsp; Start it

```bash
docker compose -f compose.prod.yml up -d
```

> [!TIP]
> **It works if** the log says `Webhook set: True`. To see the log, run `docker compose -f compose.prod.yml logs -f`.

### <picture><img src="assets/readme/step-5.svg" alt="Step 5." width="38" align="absmiddle"></picture>&nbsp; Open it for Telegram

The bot listens on port `8080`, only for programs on the same server. Telegram needs HTTPS, so put a reverse proxy in front of it.

The easiest one is [Caddy](https://caddyserver.com/docs/install), it gets the certificate by itself. Put this into `/etc/caddy/Caddyfile`, with your own address:

```
bot.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Then run `sudo systemctl reload caddy`. With nginx or Traefik, send the whole address to `127.0.0.1:8080`.

If the proxy runs in its own container or on another server, change `ports` in [compose.prod.yml](compose.prod.yml).

Now check it from your own computer:

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://bot.example.com/doorty/webhook
```

> [!TIP]
> **It works if** you see `405`. The bot answers, and it takes only messages from Telegram. If you see something else, look [here](#something-is-wrong).

### <picture><img src="assets/readme/step-6.svg" alt="Step 6." width="38" align="absmiddle"></picture>&nbsp; Put it on the door

Add the bot to your group, then make it an **administrator** with the **Ban users** right.

> [!TIP]
> **It works if** the bot writes "I will start to work in this group. 😊" You can stop reading here.

## Run the door your way

### One group

Send `/settings` in the group. You can change the time, choose remove or ban, and switch between English and Ukrainian. Only administrators who can ban users can do it.

### All groups

These work for groups that did not choose their own settings. Everything here is optional. Add a line to `.env` only for what you want to change, then run `docker compose -f compose.prod.yml up -d` again. On Cloudflare, [deploy](CLOUDFLARE.md#update) again.

<details>
<summary><b>Times and removal</b></summary>

| Setting | Default | What it does |
|---|---|---|
| `doorty_default_settings__remove_user_after` | `5` | Minutes to press the button |
| `doorty_default_settings__additional_delay_for_permissions` | `2` | Extra minutes the mute lasts if nobody presses. `0` means new members are not muted when they join. On Cloudflare a removal can come a minute later, so leave at least `2` there |
| `doorty_default_settings__timeout_action` | `remove` | `remove` lets people join again, `ban` does not |

</details>

<details>
<summary><b>Texts</b></summary>

The [site](https://do.orty.md/#control) can write the welcome for you. Keep the words in `{}` as they are, the bot replaces them.

Messages are HTML, so `<b>bold</b>` works in them. For a plain `<` or `&` write `&lt;` or `&amp;`: if Telegram can't read your welcome, new members get no button and are removed. For `$` write `&#36;`, because Docker replaces the word after it. Buttons and the two `button_click` texts are not HTML: put a text with `$` in single quotes there.

These texts are used in groups with English. If you write them in another language, leave the groups on English. A group that is already in Ukrainian shows them after you choose English in `/settings`. The full list is in [templates.py](src/doorty/config/models/templates.py).

The bot also shows your welcome and button after `/start` in a private chat, with the last four texts around them. These are ready in English and Ukrainian. If your welcome is in another language, translate them too.

```dotenv
doorty_text_templates__welcome_message_text="Welcome, {user}!\nPress the button below to show that you're not a bot ⤵️"
doorty_text_templates__confirm_button_text="I'm not a bot"
doorty_text_templates__confirmed_member_text="Welcome {user}!\nYou are now a member."
doorty_text_templates__user_left_text="User {user} has left the group."
doorty_text_templates__kicked_user_text="{user} has been kicked from the group."
doorty_text_templates__kick_user_error_text="Failed to kick {user} from the group."
doorty_text_templates__additional_text_for_permissions="\n\n<i><b>NOTE:</b>\nAccess to the group will be granted after {access_dt}</i>"
doorty_text_templates__button_click_user_id_mismatch_text="It seems you are not the one who should confirm this action."
doorty_text_templates__button_click_confirmed_member_text="You have confirmed your membership."
doorty_text_templates__invited_not_by_admin_text="I can't start to work in this group, because I was invited by someone who is not an administrator. 😢"
doorty_text_templates__invited_by_admin_text="I will start to work in this group. 😊"
doorty_text_templates__trial_text="Knock, knock! 🚪\nThis is what a new member of your group sees:"
doorty_text_templates__trial_done_text="<b>The door is open</b> 🎉\nThat's all your new members have to do. Those who stay silent for {minutes} min are shown out."
doorty_text_templates__private_start_text="Add me to your group, keep the <b>Ban users</b> right on, then send /settings there."
doorty_text_templates__add_to_group_button_text="Add to my group"
```

</details>

## Update and backup

```bash
git pull
docker compose -f compose.prod.yml up -d --build
```

Settings of groups are in `.docker/app/db`. Copy this folder to keep a backup.

**Was `doorty_administrators` empty, so that anyone could add your bot?** Write `*` there now. Empty means nobody. Groups that already have the bot keep it.

<details>
<summary><b>Your settings start with <code>sastb_</code>? Read this once</b></summary>

That was the old name of Doorty. For the first update, use these commands instead, they also stop the old container:

```bash
git pull
docker compose -p sastb-prod -f compose.prod.yml down --remove-orphans
docker compose -f compose.prod.yml up -d --build
```

- The old names in `.env` still work. Change only an empty `sastb_administrators`, see above.
- Settings of groups stay, and people who are waiting at the door are still checked.
- Silent people were banned before, now they can join again. To keep the ban, add `doorty_default_settings__timeout_action=ban`.
- The address for Telegram is now `/doorty/webhook`. If your proxy sends only `/bots/satb/webhook` to the bot, change it there.

</details>

## Something is wrong

This is about your own server. For Cloudflare, look [here](CLOUDFLARE.md#something-is-wrong) first.

| What you see | What to do |
|---|---|
| The check in Step 5 shows `502` | The proxy works, but the bot does not. Look at the log of the bot, and check that the proxy uses port `8080` |
| The check in Step 5 shows `404` | The proxy sends only a part of the address, or another site answers. Send the whole address to the bot |
| The check in Step 5 shows `000` | The domain does not point to the server, a port is closed, or there is no certificate yet. Look at the log of the proxy |
| The log is fine, but the bot never answers | Telegram can't reach it. `Webhook set: True` only means that Telegram saved the address. Do the check in Step 5 |
| The bot stops at start and mentions `webhook_secret_token` | Delete this line from `.env`, the bot makes the secret itself. `test` is not accepted |
| The bot leaves the group right away | Add the ID of the person who invited it to `doorty_administrators` |
| The proxy says `502` after an update | The port is now open only for the same server, see Step 5 |
| `/settings` does not answer | You need to be an administrator who can ban users |
| Nothing happens when someone joins | Make the bot an administrator of the group |
| "Failed to kick" in the chat | Give the bot the **Ban users** right |
| New members can write before they press | Turn the group into a supergroup. Telegram can't mute people in basic groups |

## Work on the code

<details>
<summary><b>Run it on your computer</b></summary>

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and a tunnel such as [ngrok](https://ngrok.com). Docker is not needed.

```bash
uv sync
cp .env.template .env
ngrok http 8080
```

Put the ngrok address into `doorty_telegram__webhook_base_url`, fill in the other settings, then:

```bash
uv run python -m doorty start
```

</details>

<details>
<summary><b>Run the tests</b></summary>

They do not need Telegram or a Cloudflare account:

```bash
uv run pytest
```

This one starts the whole bot on both platforms with a fake Telegram. It needs Node.js and takes about 4 minutes:

```bash
uv run --group cloudflare pytest -m slow
```

The pictures of the readmes use the characters of the site. To draw them again, run `uv run assets/readme/build.py`.

</details>

<details>
<summary><b>What is where</b></summary>

One bot runs in both places. The rules of the door don't know where they run, they get everything from one object, the `door`.

| In [src/doorty](src/doorty) | What it is |
|---|---|
| [bot.py](src/doorty/bot.py) | The bot that is started. Additions are applied here |
| [door.py](src/doorty/door.py) | The `door`: the bot, settings, groups, people who wait |
| [modules/bot](src/doorty/modules/bot) | The rules: who is muted, the button, `/settings`, removal |
| [modules/groups](src/doorty/modules/groups), [modules/newcomers.py](src/doorty/modules/newcomers.py) | Settings of groups, and people who wait at the door |
| [migrations](src/doorty/migrations) | Tables of the database, the same for both places |
| [server](src/doorty/server) | Your server: aiohttp, SQLite, APScheduler |
| [cloudflare](src/doorty/cloudflare) | Cloudflare: a Worker, D1, Durable Objects |

</details>

<details>
<summary><b>Add something of your own</b></summary>

The base bot only guards the door. Everything else is an addition, and it works only if you apply it in [bot.py](src/doorty/bot.py):

```python
from doorty.additions import Addition
from doorty.app import Doorty


class Reports(Addition):
    async def on_event(self, door, event):
        if event.name == "removed":
            await door.bot.send_message(123456789, f"Removed in {event.chat_id}")


doorty = Doorty()
doorty.use(Reports())
```

It works on your server and on Cloudflare. On Cloudflare it hears about new members once a minute, a few of them at a time. To save or send many of these events together, replace `on_events` too, your own server does not call it. Everything that an addition can do is in [additions](src/doorty/additions/base.py). An error in an addition never stops the bot.

</details>

Built with Python 3.13, aiogram and uv.

## Support

Doorty was made in Ukraine during the war. If it helps you, please [support the Ukrainian army](https://war.ukraine.ua).

You can also thank the author: [Buy Me a Coffee](https://buymeacoffee.com/dmytrohoi) or [Monobank](https://send.monobank.ua/2iXxdPt2Rf).

[MIT licence](LICENSE)
