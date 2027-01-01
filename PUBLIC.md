<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/public-dark.svg">
  <img src="assets/readme/public-light.svg" width="100%" alt="One bot for everybody. A big building, many windows are lit.">
</picture>

# Doorty for everybody

**A public bot with a dashboard, on Cloudflare.** People sign in with Telegram, and then:

- **use your bot:** they add it to any of their groups
- **connect their own bot:** they create one in [@BotFather](https://t.me/BotFather), paste its token, and it works through your Worker

The page leads them step by step and checks that everything works. After that they see who came in and who was shown out, for each group and each bot.

> [!NOTE]
> Only want to protect your own groups? [The usual bot](CLOUDFLARE.md) is enough.

It is a separate Worker with its own database and its own settings file, so your private bot can stay in the same account.

## Who sees what

| Person | What they see |
|---|---|
| **You** (`doorty_owners`) | Numbers of the whole service, all bots and all groups. Only IDs of groups, not their names |
| **Owner of a connected bot** | Their bots and the groups of these bots |
| **Administrator of a group** | Groups where they can ban users. We ask Telegram every time they open or change one, so a former administrator loses access at once. Only the lists of groups and news can be a minute old |
| **Everybody else** | Nothing. A group or a bot of another person looks like it does not exist |

## Set it up

**Have these ready:** a Cloudflare account, best with [Workers Paid](#limits), and the same tools as for [the usual bot](CLOUDFLARE.md#set-it-up).

**Choose the address of the page.** People sign in there, so it is hard to change later:

| | Address |
|---|---|
| **Your domain** | Like `https://dashboard.example.com`. The domain has to be in the same Cloudflare account, the deploy connects the address itself |
| **A free one** | `https://doorty-public.your-name.workers.dev`. `your-name` is the name of your account in **Workers & Pages** |

### <picture><img src="assets/readme/step-1.svg" alt="Step 1." width="38" align="absmiddle"></picture>&nbsp; Create the bot

In [@BotFather](https://t.me/BotFather), create a new bot for this. Don't use the one that already guards your groups.

Then open the bot in the @BotFather app, find **Login Widget**, and add this allowed URL, with the address you have chosen:

```
https://dashboard.example.com/login/callback
```

Copy the **Client Secret** from the same page.

One command fills the rest of the profile, see [Step 3](#fill-its-profile).

### <picture><img src="assets/readme/step-2.svg" alt="Step 2." width="38" align="absmiddle"></picture>&nbsp; Fill in the settings

```bash
cp .env.public.template .env.public
```

Open `.env.public`. Git ignores this file, and your usual `.env` is not touched.

| Setting | What to put there |
|---|---|
| `doorty_telegram__token` | The token of the public bot |
| `doorty_administrators` | `*`, so everybody can add the bot and connect their own |
| `doorty_owners` | Who sees numbers of the whole service: your Telegram ID from [@userinfobot](https://t.me/userinfobot). If it is empty, nobody does |
| `doorty_dashboard__address` | The address you have chosen. It has to start with `https://` |
| `doorty_dashboard__client_secret` | The Client Secret from Step 1 |
| `doorty_multi_bots__token_key` | The output of `openssl rand -base64 32` |
| `doorty_multi_bots__webhook_key` | The output of `openssl rand -hex 32` |
| `doorty_dashboard__request_limit` | `0` on Workers Paid. On the free plan leave it out |

> [!IMPORTANT]
> Save `token_key` and `webhook_key` in your password manager.
>
> - Without `token_key` nobody can read the saved tokens, and people have to connect their bots again.
> - If `webhook_key` changes, connected bots stop until their owners connect them again.

### <picture><img src="assets/readme/step-3.svg" alt="Step 3." width="38" align="absmiddle"></picture>&nbsp; Deploy

```bash
uv run python -m doorty deploy --public
```

It creates a separate database and checks the settings before it sends anything. Answer `y` when it asks about the tables. Then open `/connect` on your address once: it connects the bot and starts its clock. The clock checks the connection every 10 minutes and saves the numbers once a minute.

> [!TIP]
> **It works if** you can sign in on the page, and the bot answers `/start` in a private chat.

#### Fill its profile

```bash
uv run python -m doorty profile
```

It shows what is different in the name, texts, command and avatar, before and after, in English and Ukrainian, and sends it only after your `y`. Run it again after you change something, with `--avatar` if the avatar is new too.

> [!IMPORTANT]
> The name is Doorty and the texts link to do.orty.md. For your own bot, change them first in [profile.py](src/doorty/profile.py). `doorty_telegram__info__*` settings are not used by the public bot.

One thing has to be done by hand. In @BotFather open **Edit Bot** → **Edit Description Picture** and send [description.png](assets/profile/description.png).

Now try both ways yourself: press **Add a door**, first with your public bot, then with one more test bot.

### <picture><img src="assets/readme/step-4.svg" alt="Step 4." width="38" align="absmiddle"></picture>&nbsp; Show it on the site

Put the username of the bot and the address of the page into [website/config.js](website/config.js). After the site is published, its setup section starts with **We run it**, with both ways to start.

**Done.** Open **Whole house** on the page and press Start in the bot. Then it writes to you about raids, a broken connection and, on the free plan, the daily limit.

## Limits

| What | Limit |
|---|---|
| **Messages** | **Every message in every group of every connected bot is one request.** So take [Workers Paid](https://developers.cloudflare.com/workers/platform/pricing/) for a public bot, from $5 a month. It has no daily limit: 10 million requests a month are included, each next million costs $0.30. Processor time is counted separately |
| **On the free plan** | 100,000 requests a day. After that all bots stop until midnight UTC. The bot writes to you when 80% are used |
| **Own bots** | Up to 3 for one person. Only its owner can add a connected bot to groups |
| **Numbers** | Days are kept for 90 days, the list of events for 7 days. A day starts at midnight UTC |

More about both plans and processor time is in [the guide of the usual bot](CLOUDFLARE.md#limits).

**Have you changed to Workers Paid?** Put `doorty_dashboard__request_limit=0` into `.env.public` and [deploy once more](#update). Then **Whole house** shows requests of 30 days and not a daily limit.

## What is stored

- **About people who sign in:** Telegram ID, name, and which groups they manage. A sign-in works for 12 hours. The **Dashboard** button next to the message field opens the page inside Telegram and signs in by itself.
- **About groups:** the name, settings, and how many people came in, left or were shown out. No names of new members and no messages.
- **About connected bots:** the name and the token. The token is encrypted, and the key is not in the database.

> [!WARNING]
> Encryption helps if somebody copies the database. A person with full access to your Cloudflare account can still get the tokens. Turn on two-factor sign-in, and tell people honestly that they trust you with their bots.

## Update

```bash
git pull
uv run python -m doorty deploy --public
```

Then open `/connect` once, like after the first deploy. It also sets the **Dashboard** button.

Groups, connected bots and numbers stay.

If you have set `doorty_default_settings__additional_delay_for_permissions`, leave at least `2` there. A removal can come a minute later, and the mute has to last until then.

## Numbers on the site

The "house we guard" on the site shows only sums: how many groups there are, and how many people came in, left or were shown out. It appears when the bot guards at least 5 groups. With fewer, the sums would tell what happens in one of them.

## Something is wrong

| What you see | What to do |
|---|---|
| "There is no doorty_… in .env.public" | Fill in this setting and deploy again |
| "Telegram's answer couldn't be confirmed" after the sign-in | Check the allowed URL in **Login Widget** and `doorty_dashboard__client_secret`, then deploy again |
| A person does not see their group | They need the **Ban users** right there. If the bot was in the group before, send `/settings` in it |
| There is no **Dashboard** button in the chat with the bot | Wait a minute, open `/connect` once more, then close the chat and open it again |
| "Telegram refuses the token" on the page of a bot | Its token was replaced in @BotFather. The owner connects the bot again with the new one |
| "Another program has taken this bot over" | The same token is used somewhere else. Stop it there, then press **Connect again** |
| Somebody uses the bot for spam | Open **Whole house** → **Blocked** and block the group or the bot |
