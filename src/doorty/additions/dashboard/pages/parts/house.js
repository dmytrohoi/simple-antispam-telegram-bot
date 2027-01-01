import { ApiError, call, explain, startLink } from './api.js';
import { numbers } from './chart.js';
import { showChecks } from './checks.js';
import { ago, ask, count, h, link, outside, time } from './dom.js';
import { signInAgain } from './token.js';

const ERRORS = {
  press_start: 'Open the bot in Telegram and press Start first.',
  unknown_target: 'Write the ID of a group, like -1001234567890, or the username of a connected bot, like @their_bot.',
};
const why = (error) => ERRORS[error.message] ?? explain(error);
const HOUR = 3600;
// Million requests in a month that Workers Paid includes, for all Workers of
// the account together
const INCLUDED = 10;

/** A button that says what has happened next to it. */
function action(page, text, work, look = 'quiet') {
  const status = h('span', { role: 'status' });
  const button = h('button', {
    class: look,
    onclick: async () => {
      button.disabled = true;
      status.className = '';
      status.textContent = 'Working…';
      try {
        status.textContent = await work();
      } catch (error) {
        if (!(error instanceof ApiError)) throw error;
        if (error.status === 401) page.signOut();
        status.className = 'bad';
        status.textContent = why(error);
      }
      button.disabled = false;
    },
  }, text);
  return h('div', { class: 'row middle' }, button, status);
}

/** What needs the owner now: [state, title, explanation]. */
export function readState(page, data) {
  const { webhook } = data.main_bot;
  const isErrorNew = webhook?.last_error_at > Date.now() / 1000 - HOUR;
  const { today, month, limit } = data.requests;
  // Only the free plan has a limit for a day. Never rounded up, 100% means all
  const used = Math.floor(limit ? today * 100 / limit : month / INCLUDED / 10_000);
  const { total, can_remind: canRemind } = data.unguarded;
  return [
    !webhook ? ['wait', "Couldn't ask Telegram about the main bot", 'Open the page again in a minute.']
      : !webhook.is_set ? ['bad', 'The main bot is not connected', 'We check it every 10 minutes and connect it again.']
        : isErrorNew ? ['bad', "Telegram couldn't reach the main bot", `${ago(webhook.last_error_at)}: “${webhook.last_error}”`]
          : ['ok', 'Telegram reaches the main bot', webhook.waiting ? `${count(webhook.waiting, 'message')} on the way` : 'Nothing is waiting.'],
    limit
      ? [used >= 80 ? 'bad' : 'ok', `${used}% of the daily requests are used`,
        `About ${today.toLocaleString('en')} of ${limit.toLocaleString('en')}. After 100% all bots stop until midnight UTC, Workers Paid has no such limit. You have it already? Set doorty_dashboard__request_limit to 0 and deploy.`]
      : [used >= 100 ? 'wait' : 'ok', `${used}% of the included requests are used`,
        `Doorty alone: about ${month.toLocaleString('en')} of ${INCLUDED} million in 30 days. Workers Paid has no daily limit, but the bill can grow, also from processor time.`],
    total ? ['bad', `${count(total, 'group')} without a guard`, [
      'The bot can\'t ban users there. ',
      canRemind ? action(page, `Remind ${count(canRemind, 'group')}`, async () => `Sent to ${count((await call('POST', 'overview/remind')).sent, 'group')}.`)
        : 'They were reminded less than 3 days ago.']]
      : ['ok', 'Every group is guarded', 'The bots can ban users everywhere.'],
    data.can_write
      ? ['ok', 'The bot can write to you', action(page, 'Send a test message', async () => {
        await call('POST', 'overview/test');
        return 'Sent, look in Telegram.';
      })]
      : ['wait', 'Let the bot write to you', [outside(startLink(data.main_bot), 'Open the bot'),
        ' and press Start. It tells you about problems, like a raid or a broken connection, and sends a summary once a week.']],
  ].filter(Boolean);
}

/** A table that gets its next rows with a button. */
function table(page, caption, heads, first, next, load, row) {
  const body = h('tbody', {}, first.map(row));
  const more = h('div', { class: 'more-rows' });
  const showMore = (from) => more.replaceChildren(...(from === null ? [] : [action(page, 'Show more', async () => {
    const [rows, last] = await load(from);
    body.append(...rows.map(row));
    showMore(last);
    return '';
  })]));
  showMore(next);
  return [h('div', { class: 'scroll' }, h('table', {}, h('caption', { class: 'hidden' }, caption),
    h('thead', {}, h('tr', {}, heads.map((x) => h('th', { scope: 'col', class: ['Bot', 'Guard'].includes(x) && 'text' }, x)))), body)), more];
}
const cells = (month) => [month.joined, month.confirmed, month.left, month.removed].map((x) => h('td', {}, x.toLocaleString('en')));

function blocking(page, data) {
  const place = h('div', { class: 'stack' });
  const list = h('ul', { class: 'blocks' });
  const show = ({ blocks }) => list.replaceChildren(...blocks.map((x) => h('li', {},
    h('div', {}, h('b', {}, x.kind === 'group' ? `Group ${x.id}` : x.label ? `@${x.label}` : `Bot ${x.id}`), h('p', { class: 'note' }, 'Blocked ', time(x.created_at))),
    action(page, 'Unblock', async () => {
      show(await call('DELETE', `overview/blocks/${x.kind}/${x.id}`));
      return '';
    }))));
  show(data);
  if (!data.can_block) place.append(signInAgain(page, 'block or unblock'));
  else {
    const input = h('input', { id: 'target', required: true, autocomplete: 'off', spellcheck: 'false', 'aria-describedby': 'targetNote' });
    const button = action(page, 'Block', async () => {
      const target = input.value.trim();
      if (!target) throw new ApiError(400, 'unknown_target');
      if (!await ask(`Block ${target}?`, 'A blocked group loses the bot at once. A blocked bot is disconnected and can\'t be connected again.', 'Block')) return '';
      show(await call('POST', 'overview/blocks', { target }));
      input.value = '';
      return 'Blocked.';
    });
    place.append(h('label', { for: 'target' }, 'Group ID or @username of a bot'), input,
      h('p', { class: 'note', id: 'targetNote' }, 'Use it against spam and abuse. Unblocked groups have to add the bot again.'), button);
  }
  return [place, list];
}

/** Everything that happens in the service, only for its owner. */
export async function showHouse(page) {
  const load = (days) => call('GET', `overview?days=${days}`);
  const [data, all] = await Promise.all([load(30), call('GET', 'overview/groups?from=0')]);
  const names = new Map(data.bots.map((x) => [x.id, `@${x.username}`]));
  const tile = (label, value, note) => h('div', {}, h('dt', {}, label), h('dd', {}, value.toLocaleString('en')), note && h('dd', { class: 'note' }, note));
  const WHO = ['Knocked', 'Came in', 'Left', 'Shown out'];

  page.show(
    h('h1', {}, 'The whole house'),
    h('div', { class: 'pair' },
      h('section', { class: 'card', 'aria-labelledby': 'state' }, h('h2', { id: 'state' }, 'What needs you'), showChecks(readState(page, data))),
      h('section', { class: 'card', 'aria-labelledby': 'size' }, h('h2', { id: 'size' }, 'How big it is'), h('dl', { class: 'tiles' },
        tile('Groups', data.groups.total, `${data.groups.with_ban} ban silent people, ${data.groups.in_ukrainian} in Ukrainian`),
        tile('People here', data.users.total, `${data.users.new} new and ${data.users.active} active in 30 days`),
        tile('Knocked in all time', data.totals.joined, `${data.totals.confirmed.toLocaleString('en')} came in, ${data.totals.removed.toLocaleString('en')} shown out`),
        tile('Requests today', data.requests.today, 'About, with all messages in all groups')))),
    numbers(data, load).element,
    h('section', { 'aria-labelledby': 'bots' }, h('h2', { id: 'bots' }, 'Bots, last 30 days'), h('div', { class: 'card' }, table(
      page, 'Bots', ['Bot', 'Groups', ...WHO], data.bots, data.next_bots,
      async (from) => {
        const answer = await call('GET', `overview/bots?from=${from}`);
        return [answer.bots, answer.next];
      },
      (x) => h('tr', {}, h('th', { scope: 'row' }, link(`#/bot/${x.id}`, `@${x.username}`), x.is_main && ' (main)', !x.is_working && h('span', { class: 'bad' }, ' not working')),
        h('td', {}, x.groups), cells(x.month))))),
    h('section', { 'aria-labelledby': 'all' }, h('div', { class: 'title' }, h('div', {}, h('h2', { id: 'all' }, 'Groups, last 30 days'),
      h('p', { class: 'note' }, 'Only numbers here: names of groups stay with their people.'))),
    all.groups.length ? h('div', { class: 'card' }, table(
      page, 'Groups', ['Group', 'Bot', 'Guard', ...WHO, 'Requests'], all.groups, all.next,
      async (from) => {
        const answer = await call('GET', `overview/groups?from=${from}`);
        return [answer.groups, answer.next];
      },
      (x) => h('tr', {}, h('th', { scope: 'row' }, x.chat_id), h('td', { class: 'text' }, names.get(x.bot_id) ?? x.bot_id),
        h('td', { class: x.is_ready === false ? 'text bad' : 'text' }, x.is_ready ? 'yes' : x.is_ready === false ? 'no' : 'not checked'),
        cells(x.month), h('td', {}, x.month.requests.toLocaleString('en'))))) : h('p', { class: 'note' }, 'No groups yet.')),
    h('section', { class: 'card', 'aria-labelledby': 'blocks' }, h('h2', { id: 'blocks' }, 'Blocked'), blocking(page, data)));
  return 'Whole house';
}
