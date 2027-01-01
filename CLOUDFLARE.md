<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/cloud-dark.svg">
  <img src="assets/readme/cloud-light.svg" width="100%" alt="No server, no domain. A house with a party inside stands on a cloud.">
</picture>

# Doorty on Cloudflare Workers

**Run your own bot without a server and without a domain.** Cloudflare gives it an address, and the free plan is enough for most groups. It is the same bot and the same `.env` as on [your own server](README.md#set-it-up-on-your-server).

Read [the limits](#limits) first. Want a dashboard, or a bot that other people can use too? It is in [another guide](PUBLIC.md).

## Set it up

**Have these ready:**

- a free [Cloudflare account](https://dash.cloudflare.com/sign-up) with a confirmed email
- [uv](https://docs.astral.sh/uv/getting-started/installation/), [Node.js](https://nodejs.org) 22.19 or newer, and Git on your computer. The tool of Cloudflare is made with Node.js, you don't use it yourself

### <picture><img src="assets/readme/step-1.svg" alt="Step 1." width="38" align="absmiddle"></picture>&nbsp; Create the bot

Write to [@BotFather](https://t.me/BotFather), send `/newbot`, copy the token.

### <picture><img src="assets/readme/step-2.svg" alt="Step 2." width="38" align="absmiddle"></picture>&nbsp; Get the code

```bash
git clone https://github.com/dmytrohoi/simple-antispam-telegram-bot.git doorty
cd doorty
cp .env.template .env
```

### <picture><img src="assets/readme/step-3.svg" alt="Step 3." width="38" align="absmiddle"></picture>&nbsp; Fill in 2 settings

Open `.env`:

| Setting | What to put there |
|---|---|
| `doorty_telegram__token` | The token from [@BotFather](https://t.me/BotFather) |
| `doorty_administrators` | Who can add the bot to groups: your Telegram ID from [@userinfobot](https://t.me/userinfobot). For several people: `111,222`. For everyone: `*`. **If it is empty, nobody can add the bot** |

You don't need the third one here.

### <picture><img src="assets/readme/step-4.svg" alt="Step 4." width="38" align="absmiddle"></picture>&nbsp; Deploy

```bash
uv run python -m doorty deploy
```

The first time, it opens a page to sign in to Cloudflare and creates a database. Answer `y` when it asks about the tables. If this is your first Worker, it also asks for a name for your free address.

At the end it prints the address, like `https://doorty.your-name.workers.dev`. **Open it in a browser. This connects the bot.** A new address can need a few minutes before it opens.

> [!TIP]
> **It works if** the page says "The bot is connected".

### <picture><img src="assets/readme/step-5.svg" alt="Step 5." width="38" align="absmiddle"></picture>&nbsp; Put it on the door

Add the bot to your group, then make it an **administrator** with the **Ban users** right.

> [!TIP]
> **It works if** the bot writes "I will start to work in this group. 😊"

**Done.** To change the time, the language, or choose a ban, send `/settings` in the group. For your own texts and times in all groups, add [the same lines to `.env`](README.md#all-groups) as on a server, then deploy again.

## Limits

**Every message in your groups is one request**, because Telegram sends all of them to an administrator. How many you can have depends on the plan of your Cloudflare account:

| | Free plan | [Workers Paid](https://developers.cloudflare.com/workers/platform/pricing/), from $5 a month |
|---|---|---|
| **Requests** | 100,000 a day, about 70 messages every minute | No daily limit. 10 million a month are included, each next million costs $0.30 |
| **After that** | The bot stops until midnight UTC. New people are not muted and get no button. Telegram tries again later, but some of them can stay unchecked | The bot goes on, only the bill grows |
| **Processor time** | 10 ms for one request. Doorty often needs more, and in our tests Cloudflare allowed it | 30 seconds for one request. 30 million ms a month are included, each next million costs $0.02. Our first 400 runs took 18 ms on average, so these are enough for about 1.7 million requests |

The numbers are for all Workers of your account together.

On Workers Paid, Cloudflare can write to you when the extra costs reach an amount: **Billing** → **Billable Usage** → **Create budget alert**. Don't take a limit in **Spend Management** for that: at this limit Cloudflare stops the bot.

> [!IMPORTANT]
> Have you changed to Workers Paid? The daily limit is gone, but [deploy once more](#update): a bot that was deployed before keeps the 10 ms.

The rest is the same on both plans:

| What | Limit |
|---|---|
| **Time** | The clock of the bot rings once a minute, because every ring is counted by Cloudflare. A silent person can stay up to a minute longer than you have chosen. If hundreds of them come at once, the last ones stay a bit longer. If Telegram does not answer, the clock tries again after 1, 2, 4, 8 and then every 16 minutes |
| **Basic groups** | New members can write before they press the button. Telegram mutes people only in supergroups. It is the same on your own server |

To see how many requests you use, open **Workers & Pages** → **doorty** → **Metrics** in Cloudflare.

The limits of Cloudflare can change, the current ones are [in its documentation](https://developers.cloudflare.com/workers/platform/limits/).

## Keep it safe

- The token is in `.env`. Git ignores this file, don't send it to anybody.
- The deploy sends only the lines that start with `doorty_`, or with `sastb_` from the old version. Cloudflare keeps them as secrets.
- Turn on two-factor sign-in in Cloudflare. A person with full access to your account can take over the bot.
- The bot reads only its own commands. It does not store what people write.
- If the token leaked, send `/revoke` to [@BotFather](https://t.me/BotFather), put the new token into `.env`, deploy and open the address again.

## Update

```bash
git pull
uv run python -m doorty deploy
```

Then open the address of the bot again. Settings of your groups stay.

If you have set `doorty_default_settings__additional_delay_for_permissions`, leave at least `2` there. A removal can come a minute later, and the mute has to last until then.

## Move to your server, or delete

One bot works only in one place. Delete it here first:

```bash
uv run --group cloudflare pywrangler delete
uv run --group cloudflare pywrangler d1 delete doorty
```

Then [start it on your server](README.md#set-it-up-on-your-server) with the same token. Telegram keeps new messages meanwhile, so nobody gets in without a check. Only people who were already waiting at the door are not removed.

The bot stays in your groups, but their settings don't move. Send `/settings` in each group to choose them again.

## Something is wrong

| What you see | What to do |
|---|---|
| "There is no doorty_… in .env" or "Wrong settings in .env" | Fill in or correct this setting and deploy again |
| "Telegram does not accept the token" | Copy the token again, without spaces, and deploy |
| "Too many attempts" | Wait a minute, then open the address again |
| The address does not open | Wait a few minutes, a new address does not work at once |
| The bot leaves the group right away | Add the ID of the person who invited it to `doorty_administrators` and deploy again |
| The bot worked and then stopped | On the free plan check the daily limit in **Metrics**, on Workers Paid your own limit in **Billing** → **Spend Management**. If it is fine, open the address again: maybe the bot was started in another place |
| Something else | Run `uv run --group cloudflare pywrangler tail`, repeat the problem and read what it shows |

Problems inside a group are the same as [on a server](README.md#something-is-wrong).
