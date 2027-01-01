import { call } from './api.js';
import { numbers } from './chart.js';
import { door, knock } from './door.js';
import { h, link } from './dom.js';
import { feed } from './events.js';
import { rules } from './rules.js';

export const HOW_TO_GIVE_RIGHTS = 'In Telegram open the group, tap its name, then Edit → Administrators → the bot, and turn on “Ban users”.';

export async function showGroup(page, bot, chat) {
  const load = (days) => call('GET', `groups/${bot}/${chat}?days=${days}`);
  const first = await load(30);
  const title = first.title || 'Group without a name';
  const guard = h('div', { role: 'status' });
  const news = h('div', {});
  let last = 0;
  const show = (group) => {
    guard.className = group.is_ready ? 'guard' : 'guard alarm';
    guard.replaceChildren(door(group.is_ready ? 'guarded' : 'empty'), h('div', {},
      h('p', { class: group.is_ready ? 'state' : 'state bad' }, group.is_ready ? 'Guarded'
        : group.is_ready === false ? "Not guarded: the bot can't ban users" : "Couldn't check the bot's rights"),
      h('p', {}, group.is_ready ? 'New members are muted until they press the button.' : HOW_TO_GIVE_RIGHTS)));
    news.replaceChildren(feed(group.events, 'Nothing in the last 7 days.', { limit: 10 }));
    last = group.events[0]?.time ?? 0;
  };
  show(first);

  const table = numbers(first, load);
  page.show(
    h('p', {}, link('#/', '← My doors')),
    h('h1', { class: 'name' }, title),
    guard,
    table.element,
    h('div', { class: 'pair' },
      h('section', { class: 'card', 'aria-labelledby': 'rules' }, h('h2', { id: 'rules' }, 'Rules of the door'), 
        first.can_change === false
          ? h('p', {}, 'You see this group because the bot is yours. Only its administrators who can ban users can change the rules.')
          : rules(first, page.signOut)),
      h('section', { class: 'card', 'aria-labelledby': 'news' }, h('h2', { id: 'news' }, "What's happening"), news)));

  page.every(20, async () => {
    const before = last;
    const length = table.getLength();
    const group = await load(length);
    show(group);
    if (last <= before || length !== table.getLength()) return;
    table.show(group);
    knock(guard.querySelector('.door'));
  });
  return title;
}
