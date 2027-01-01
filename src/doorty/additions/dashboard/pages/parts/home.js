import { call, getGroups } from './api.js';
import { door, knock, sign } from './door.js';
import { count, h, link } from './dom.js';
import { feed, fold, today } from './events.js';
import { ways } from './ways.js';

const go = (path) => () => { location.hash = `#/${path}`; };

export const getWays = (me) => ways({
  bot: me.bot.can_add && me.bot,
  onOurs: go('start/ours'),
  onOwn: me.bots && go('start/own'),
});

export function groupCard(group) {
  return h('li', {}, h('a', { class: 'card group', href: `#/group/${group.bot_id}/${group.chat_id}`, 'data-chat': `${group.bot_id}/${group.chat_id}` },
    door(group.is_ready ? 'guarded' : 'empty'),
    h('div', {},
      h('h3', {}, group.title || 'Group without a name'),
      h('p', { class: group.is_ready ? 'state' : 'state bad' }, group.is_ready ? 'Guarded'
        : group.is_ready === false ? 'Not guarded: the bot can\'t ban users'
          : "Couldn't check the bot's rights"),
      h('p', { class: 'note' }, `@${group.bot}`)),
    today(group.today)));
}

function botCard(bot, text, isWorking = true) {
  return h('li', {}, h('a', { class: 'card bot', href: `#/bot/${bot.id}` }, sign(isWorking ? 'ok' : 'bad'),
    h('div', {}, h('h3', {}, bot.name || `@${bot.username}`), h('p', { class: isWorking ? 'note' : 'bad' }, text))));
}

export async function showHome(page) {
  const { me } = page;
  let [groups, { events }] = await Promise.all([getGroups(), call('GET', 'feed')]);

  if (!groups.length && !me.bots?.length) {
    page.show(h('h1', {}, `Welcome, ${me.name || 'neighbour'}`),
      h('p', { class: 'lead' }, 'You have no doors yet. Choose how to start, you can use both.'),
      getWays(me),
      me.bot.username && h('p', { class: 'note' }, `Is @${me.bot.username} already in your group? Send /settings there, then open this page again. You see groups where you can ban users.`));
    return 'Welcome';
  }

  const list = h('ul', { class: 'groups' });
  const news = h('div', {});
  const summary = h('p', { class: 'lead', role: 'status' });
  const show = () => {
    const open = groups.filter((x) => !x.is_ready).length;
    summary.textContent = !groups.length ? 'Your bot has no groups yet. Add it to one to start.'
      : open ? `${count(groups.length, 'group')}, ${open} without a guard.` : `${count(groups.length, 'group')}, all guarded.`;
    // Doors that need help come first
    list.replaceChildren(...groups.toSorted((a, b) => Boolean(a.is_ready) - Boolean(b.is_ready)).map(groupCard));
  };
  let limit = 8;
  const showNews = () => news.replaceChildren(
    feed(events, 'Quiet so far. New members and changes of the last 7 days will be here.', { limit, withTitle: true }),
    ...(fold(events).length > limit ? [h('button', { class: 'plain', onclick: () => { limit = Infinity; showNews(); } }, 'Show everything')] : []));
  show();
  showNews();

  page.show(
    h('div', { class: 'title' }, h('div', {}, h('h1', {}, 'My doors'), summary),
      link('#/start', 'Add a door', { class: 'big' })),
    h('div', { class: 'home' },
      h('section', { 'aria-label': 'Groups' }, list),
      h('section', { class: 'news', 'aria-labelledby': 'news' }, h('h2', { id: 'news' }, "What's happening"), news)),
    me.bots && h('section', { 'aria-labelledby': 'bots' }, h('h2', { id: 'bots' }, 'My bots'),
      h('ul', { class: 'bots' },
        me.bots.map((x) => botCard(x, x.is_working ? `@${x.username}` : 'Telegram refuses its token', x.is_working)),
        me.bots.length < me.max_bots && h('li', {}, link('#/start/own', 'Connect your own bot', { class: 'card more' })))));

  // The server asks Telegram about every group, so this happens only after news
  // and not more often than once in a minute
  let asked = Date.now();
  page.every(30, async () => {
    const last = events[0]?.time ?? 0;
    ({ events } = await call('GET', 'feed'));
    showNews();
    const fresh = events.filter((x) => x.time > last);
    if (!fresh.length) return;
    if (Date.now() - asked > 60_000) {
      asked = Date.now();
      groups = await getGroups();
      show();
    }
    for (const id of new Set(fresh.map((x) => `${x.bot_id}/${x.chat_id}`))) {
      const place = list.querySelector(`[data-chat="${id}"] .door`);
      if (place) knock(place);
    }
  });
  return 'My doors';
}
