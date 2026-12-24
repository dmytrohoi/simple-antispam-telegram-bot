# 🚪 Simple antispam bot

**New people in your Telegram group must press a button. No press, no entry.**

1. 👋 Someone joins. The bot mutes them and shows a button.
2. ✅ They press it. They can write.
3. 🚫 They don't press it in 5 minutes. The bot bans them.

> [!NOTE]
> The bot only checks people **when they join**. It does not read messages or filter spam from members.

## 🚀 Set it up

**Have these ready:** a Linux server with Docker or Podman, and a domain with HTTPS.

### Step 1. Create the bot

Write to [@BotFather](https://t.me/BotFather), send `/newbot`, copy the token.

### Step 2. Get the code

```bash
git clone https://github.com/dmytrohoi/simple-antispam-telegram-bot.git
cd simple-antispam-telegram-bot
cp .env.template .env
```

### Step 3. Fill in 4 settings

Open `.env`:

| Setting in `.env` | What to put there |
|---|---|
| `sastb_telegram__token` | The token from [@BotFather](https://t.me/BotFather) |
| `sastb_telegram__webhook_base_url` | Your public address, like `https://bot.example.com` |
| `sastb_telegram__webhook_secret_token` | A random value. Create it with `openssl rand -hex 32` |
| `sastb_administrators` | Your Telegram ID from [@userinfobot](https://t.me/userinfobot). For several people: `111,222` |

### Step 4. Start it

```bash
docker compose -f compose.prod.yml up -d
```

The bot listens on port `8080`. Telegram needs HTTPS, so put a reverse proxy (Caddy, nginx, Traefik) in front of it.

✅ **It works if** the log says `Webhook set: True`:

```bash
docker compose -f compose.prod.yml logs -f
```

### Step 5. Add it to your group

Add the bot, then make it an **administrator** with the **Ban users** right.

✅ **It works if** the bot writes "I will start to work in this group. 😊"

🎉 **Done.** You can stop reading here.

---

## 🧯 Something is wrong

| What you see | What to do |
|---|---|
| The bot stops at start and mentions `webhook_secret_token` | Set your own random secret. `test` is not accepted |
| The bot leaves the group right away | Add the ID of the person who invited it to `sastb_administrators` |
| Nothing happens when someone joins | Make the bot an administrator of the group |
| "Failed to kick" in the chat | Give the bot the **Ban users** right |
| New members can write before they press | Turn the group into a supergroup. Telegram can't mute people in basic groups |

## 🎨 Change how it behaves

Everything here is optional. Add a line to `.env` only for what you want to change.

<details>
<summary><b>⏱ Times</b></summary>

| Setting | Default | What it does |
|---|---|---|
| `sastb_default_settings__remove_user_after` | `5` | Minutes to press the button |
| `sastb_default_settings__additional_delay_for_permissions` | `2` | Extra minutes the mute lasts if nobody presses. `0` means new members are not muted when they join |

</details>

<details>
<summary><b>💬 Texts</b></summary>

Keep the words in `{}` as they are. The bot replaces them.

```dotenv
sastb_text_templates__welcome_message_text="Welcome {user}!\nPlease click button below ⤵️"
sastb_text_templates__confirm_button_text="I'm not a bot"
sastb_text_templates__confirmed_member_text="Welcome {user}!\nYou are now a member."
sastb_text_templates__user_left_text="User {user} has left the group."
sastb_text_templates__kicked_user_text="{user} has been kicked from the group."
sastb_text_templates__kick_user_error_text="Failed to kick {user} from the group."
sastb_text_templates__additional_text_for_permissions="\n\n<i><b>NOTE:</b>\nAccess to the group will be granted after {access_dt}</i>"
sastb_text_templates__button_click_user_id_mismatch_text="It seems you are not the one who should confirm this action."
sastb_text_templates__button_click_confirmed_member_text="You have confirmed your membership."
sastb_text_templates__invited_not_by_admin_text="I can't start to work in this group, because I was invited by someone who is not an administrator. 😢"
sastb_text_templates__invited_by_admin_text="I will start to work in this group. 😊"
```

</details>

Changed something in `.env`? Run `docker compose -f compose.prod.yml up -d` again.

## 💻 Work on the code

<details>
<summary><b>Run it on your computer</b></summary>

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and a tunnel such as [ngrok](https://ngrok.com). Docker is not needed.

```bash
uv sync
cp .env.template .env
ngrok http 8080
```

Put the ngrok address into `sastb_telegram__webhook_base_url`, fill in the other settings, then:

```bash
uv run python -m sastb start
```

</details>

Built with Python 3.13, aiogram and uv.

## 💙 Support

This bot was made in Ukraine during the war. If it helps you, please [support the Ukrainian army](https://war.ukraine.ua).

You can also thank the author: [Buy Me a Coffee](https://buymeacoffee.com/dmytrohoi) or [Monobank](https://send.monobank.ua/2iXxdPt2Rf).

[MIT licence](LICENSE)
