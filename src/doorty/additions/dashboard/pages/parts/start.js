import { addLink, ApiError, call, explain, getGroups, startLink } from './api.js';
import { readChecks, showChecks } from './checks.js';
import { door, sign } from './door.js';
import { h, link, outside } from './dom.js';
import { fold } from './events.js';
import { HOW_TO_GIVE_RIGHTS } from './group.js';
import { getWays } from './home.js';
import { rules } from './rules.js';
import { tokenForm } from './token.js';

const WAIT_FOR = 600_000;

export async function showStart(page) {
  page.show(h('p', {}, link('#/', '← My doors')), h('h1', {}, 'Choose a door'), getWays(page.me));
  return 'Choose a door';
}

/** The steps wait for a person, so the page opens without waiting for them. */
function follow(page, flow) {
  flow.catch((error) => {
    if (!(error instanceof ApiError)) throw error;
    // The person can have opened another page meanwhile
    if (page.signal.aborted) return;
    if (error.status === 401) page.signOut();
    else page.tell(`${explain(error)} Open this page again to continue.`);
  });
}

/** Steps one after another, only one of them is open. The door beside them shows how far it is. */
function createSteps(titles, colour, name) {
  const front = h('div', { class: `front ${colour}` });
  const setDoor = (state, plate) => front.replaceChildren(h('b', { class: 'plate' }, plate), door(state, colour));
  setDoor('empty', name);
  const items = titles.map((title, i) => {
    const place = h('div', { class: 'stack' });
    const number = h('span', { class: 'number', 'aria-hidden': 'true' }, i + 1);
    return { place, number, item: h('li', { class: 'later' }, number, h('h2', {}, title), place) };
  });
  return {
    setDoor,
    element: h('div', { class: 'guide' }, h('ol', { class: 'steps' }, items.map((x) => x.item)), h('div', { class: 'beside', 'aria-hidden': 'true' }, front)),
    open(i, ...body) {
      items[i].item.className = 'now';
      items[i].item.setAttribute('aria-current', 'step');
      items[i].place.replaceChildren(...body.flat().filter(Boolean));
      if (i) items[i].item.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    },
    close(i, text) {
      items[i].item.className = 'done';
      items[i].item.removeAttribute('aria-current');
      items[i].number.replaceChildren(sign('ok'));
      items[i].place.replaceChildren(h('p', {}, text));
    },
  };
}

/** A line that says what the page waits for, and the thing it waited for. */
function waitFor(page, text, test) {
  const line = h('div', { class: 'waiting', role: 'status' });
  const promise = new Promise((resolve) => {
    const start = () => {
      const until = Date.now() + WAIT_FOR;
      line.replaceChildren(h('i', { 'aria-hidden': 'true' }), h('span', {}, text));
      const stop = page.every(4, async () => {
        const answer = await test();
        if (answer) {
          stop();
          resolve(answer);
        } else if (Date.now() > until) {
          stop();
          line.replaceChildren(h('span', {}, 'Nothing has changed for 10 minutes.'), h('button', { class: 'quiet', onclick: start }, 'Look again'));
        }
      });
    };
    start();
  });
  return { line, promise };
}

/** The last three steps are the same for our bot and for your own one. */
const LAST_STEPS = ['Add it to your group', 'Let it ban users', 'Set the rules and try it'];

async function guideToGroup(page, steps, from, bot) {
  const ofBot = async () => (await getGroups()).filter((x) => x.bot_id === bot.id);
  const before = await ofBot();
  const known = new Set(before.map((x) => x.chat_id));
  const waiting = waitFor(page, 'Waiting until the bot is in your group…', async () => (await ofBot()).find((x) => !known.has(x.chat_id)));
  const chosen = new Promise((resolve) => {
    const unfinished = before.filter((x) => !x.is_ready).slice(0, 5);
    steps.open(from,
      h('p', {}, 'Telegram asks you which group, and offers to let the bot ban users. Leave that on and confirm.'),
      h('p', {}, outside(addLink(bot), `Add @${bot.username} to a group`, { class: 'big' })),
      waiting.line,
      unfinished.length > 0 && h('div', { class: 'stack' }, h('p', {}, 'Or finish a group where the bot already is:'),
        h('div', { class: 'choices' }, unfinished.map((x) => h('button', { class: 'quiet', onclick: () => resolve(x) }, x.title || 'Group without a name')))));
  });
  let group = await Promise.race([waiting.promise, chosen]);
  steps.close(from, group.title || 'Group without a name');

  // ---- rights
  if (!group.is_ready) {
    const { chat_id: chat } = group;
    const right = waitFor(page, 'Waiting for the right to ban users…', async () => {
      const groups = await ofBot();
      // With new administrators a small group becomes a supergroup, it has another ID
      const answer = groups.find((x) => x.chat_id === chat) ?? groups.find((x) => !known.has(x.chat_id));
      return answer?.is_ready && answer;
    });
    steps.open(from + 1, h('p', {}, HOW_TO_GIVE_RIGHTS), h('p', { class: 'note' }, 'Without it the bot can greet people, but it can\'t mute or remove anyone.'), right.line);
    group = await right.promise;
  }
  steps.close(from + 1, 'The bot can mute and remove people.');
  steps.setDoor('guarded', `@${bot.username}`);

  // ---- rules and a real try
  const path = `groups/${group.bot_id}/${group.chat_id}?days=7`;
  group = await call('GET', path);
  const opened = Date.now() / 1000;
  const live = h('div', { class: 'live', role: 'status' }, door('guarded'), h('div', {},
    h('b', {}, 'Try it (you can skip this)'),
    h('p', {}, 'Open an invite link to the group from a second account, or ask a friend to leave and come back. You will see it here.')));
  steps.open(from + 2, rules(group, page.signOut), live,
    h('p', {}, link(`#/group/${group.bot_id}/${group.chat_id}`, 'Open my door', { class: 'big' })));
  const stop = page.every(4, async () => {
    const { events } = await call('GET', path);
    const fresh = fold(events.filter((x) => x.time >= opened - 5));
    const [text, isEnd] = fresh.some((x) => x.name === 'confirmed') ? ['Somebody pressed the button and came in. It works!', true]
      : fresh.some((x) => ['removed', 'banned'].includes(x.name)) ? ['A silent guest was shown out. It works!', true]
        : fresh.some((x) => x.name === 'joined') ? ['Somebody knocked, the bot waits for the button.', false] : [];
    if (!text) return;
    live.className = 'live works';
    live.replaceChildren(door('open'), h('b', {}, text));
    steps.setDoor('open', `@${bot.username}`);
    if (isEnd) stop();
  });
}

const getTitle = (text) => [h('p', {}, link('#/start', '← Choose another door')), h('h1', {}, text)];

export async function showOurs(page) {
  const { bot } = page.me;
  if (!bot.can_add) {
    page.show(getTitle('Our bot is not open to everyone'), h('p', {}, 'Only people chosen by its owner can add it to groups.'));
    return 'Our bot';
  }
  const steps = createSteps(LAST_STEPS, 'teal', `@${bot.username}`);
  page.show(getTitle('Our bot at your door'), steps.element);
  follow(page, guideToGroup(page, steps, 0, bot));
  return 'Our bot at your door';
}

const says = (who, ...text) => h('li', { class: who }, h('span', { class: 'hidden' }, who === 'me' ? 'You: ' : 'BotFather: '), text);

export async function showOwn(page, id) {
  const { me } = page;
  const title = 'Your own bot';
  if (!me.bots) {
    page.show(getTitle('Own bots are closed here'), h('p', {}, 'You can still run Doorty yourself, the source code is open.'));
    return title;
  }
  const steps = createSteps(['Create a bot in Telegram', 'Paste its token', 'Check that it answers', ...LAST_STEPS], 'violet', '@your_bot');
  page.show(getTitle(title), steps.element);

  const known = id && me.bots.find((x) => x.id === Number(id));
  if (known) {
    steps.close(0, known.name);
    steps.close(1, `@${known.username} is connected.`);
    follow(page, checkBot(page, steps, known));
    return title;
  }
  if (me.bots.length >= me.max_bots) {
    steps.open(0, h('p', {}, `You have ${me.bots.length} bots, this is the most one person can connect. Disconnect one first.`));
    return title;
  }

  const askForToken = () => {
    steps.close(0, 'The bot is created, its token is in your chat with @BotFather.');
    steps.open(1, tokenForm(page, 'Connect my bot', async (bot) => {
      await page.refresh();
      if (page.signal.aborted) return;
      // After a reload the page continues from this bot
      history.replaceState(null, '', `#/start/own/${bot.id}`);
      steps.close(1, `@${bot.username} is connected.`);
      follow(page, checkBot(page, steps, bot));
    }));
    document.getElementById('token')?.focus();
  };
  steps.open(0,
    h('p', {}, 'Bots are made by another bot, @BotFather. Send it /newbot and answer two questions:'),
    h('ul', { class: 'chat' },
      says('me', '/newbot'),
      says('them', 'How are we going to call it?'),
      says('me', 'Front door'),
      says('them', 'Now choose a username. It must end in “bot”.'),
      says('me', 'front_door_bot'),
      says('them', 'Done! Use this token: ', h('mark', {}, '1234567890:AAE…'), ' ← copy it')),
    h('div', { class: 'row' },
      outside('https://t.me/BotFather?text=/newbot', 'Open @BotFather', { class: 'big' }),
      h('button', { class: 'quiet', onclick: askForToken }, 'I have a token')),
    h('p', { class: 'note' }, 'You can use a bot that you already have. If it works in another program, it will stop working there.'));
  return title;
}

async function checkBot(page, steps, bot) {
  steps.setDoor('empty', `@${bot.username}`);
  let check = await call('GET', `bots/${bot.id}/check`);
  if (!check.token || check.webhook !== 'ok') {
    steps.open(2, showChecks(readChecks(bot, check)), h('p', {}, link(`#/bot/${bot.id}`, 'Repair the connection', { class: 'big' })));
    return;
  }
  if (!check.started_at) {
    const list = h('div', {});
    const show = () => list.replaceChildren(showChecks(readChecks(bot, check).slice(0, 3)));
    show();
    const waiting = waitFor(page, 'Waiting for you to press Start…', async () => {
      check = await call('GET', `bots/${bot.id}/check`);
      show();
      return check.started_at;
    });
    steps.open(2, h('p', {}, 'Open the bot and press Start. If it answers, everything between Telegram and us works.'),
      h('p', {}, outside(startLink(bot), `Open @${bot.username}`, { class: 'big' })), list, waiting.line);
    await waiting.promise;
  }
  steps.close(2, 'The bot answers.');
  await guideToGroup(page, steps, 3, bot);
}
