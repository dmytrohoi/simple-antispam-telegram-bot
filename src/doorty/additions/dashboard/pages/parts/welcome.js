import { call } from './api.js';
import { h } from './dom.js';
import { ways } from './ways.js';

/** The page for people who are not signed in. */
export async function showWelcome(page, reason) {
  const site = await call('GET', 'public').catch(() => ({}));
  const { groups } = site;
  page.show(
    h('div', { class: 'street' },
      h('h1', {}, 'Who knocks at your group?'),
      h('p', { class: 'lead' }, 'Doorty keeps new members of a Telegram group muted until they press a button. Choose a door, and see here who came in and who was shown out.'),
      reason && h('p', { class: 'reason', role: 'status' }, reason),
      ways({ bot: site.bot, onOurs: () => page.signIn('start/ours'), onOwn: () => page.signIn('start/own') }),
      h('div', { class: 'again' },
        h('button', { class: 'big', onclick: () => page.signIn() }, 'Sign in with Telegram'),
        h('p', {}, 'Both doors start with a Telegram sign-in. We get your name and Telegram ID, not your phone number or chats.'))),
    groups && h('p', { class: 'note' }, `${groups.total.toLocaleString('en')} groups are guarded right now.`),
  );
}
