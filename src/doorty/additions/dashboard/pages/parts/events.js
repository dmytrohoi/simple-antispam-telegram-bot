import { count, h, link, time } from './dom.js';

const TEXTS = {
  joined: ['Somebody knocked', (n) => `${n} people knocked`],
  confirmed: ['Pressed the button and came in', (n) => `${n} people came in`],
  left: ['Left without pressing the button', (n) => `${n} people left without pressing`],
  removed: ['Stayed silent and was shown out', (n) => `${n} silent people were shown out`],
  banned: ['Stayed silent and was banned', (n) => `${n} silent people were banned`],
  failed: ['The bot could not remove a silent person', (n) => `The bot could not remove ${n} silent people`],
  raid: ['Many people are joining at once, it looks like a raid'],
  group_added: ['The bot was added to the group'],
  group_removed: ['The bot was removed from the group'],
  rights_on: ['The bot can ban users, the group is guarded'],
  rights_off: ["The bot can't ban users, the group is not guarded"],
  started: ['Somebody pressed Start in the bot', (n) => `${n} people pressed Start in the bot`],
};
const KINDS = { joined: 'knock', confirmed: 'in', left: 'left', removed: 'out', banned: 'out', failed: 'bad', raid: 'bad', group_removed: 'bad', rights_off: 'bad' };
const JOIN_WITHIN = 600;

/** Twenty people who join together are one line. */
export function fold(events) {
  const lines = [];
  for (const event of events) {
    if (!TEXTS[event.name]) continue;
    const last = lines.at(-1);
    const isSame = last && last.name === event.name && last.chat_id === event.chat_id
      && last.bot_id === event.bot_id && last.until - event.time < JOIN_WITHIN;
    if (isSame) {
      last.count += 1;
      last.until = event.time;
    } else lines.push({ ...event, count: 1, until: event.time });
  }
  return lines;
}

/**
 * What has happened, the newest first.
 *
 * @param {{ limit?: number, withTitle?: boolean }} options
 */
export function feed(events, empty, { limit = 20, withTitle = false } = {}) {
  if (!events.length) return h('p', { class: 'note' }, empty);
  return h('ol', { class: 'feed' }, fold(events).slice(0, limit).map((x) => h('li', { class: KINDS[x.name] },
    h('span', {}, x.count > 1 && TEXTS[x.name][1] ? TEXTS[x.name][1](x.count) : TEXTS[x.name][0]),
    h('small', {}, withTitle && x.title && [link(`#/group/${x.bot_id}/${x.chat_id}`, x.title), ' · '], time(x.time)))));
}

/** Today in one line: how many knocked and what happened to them. */
export function today(numbers) {
  const cell = (n, text) => h('div', {}, h('dt', {}, text), h('dd', {}, n.toLocaleString('en')));
  return h('dl', { class: 'today', 'aria-label': `Today: ${count(numbers.joined, 'person', 'people')} knocked` },
    cell(numbers.joined, 'knocked'),
    cell(numbers.confirmed, 'came in'),
    cell(numbers.removed + (numbers.banned ?? 0), 'shown out'));
}
