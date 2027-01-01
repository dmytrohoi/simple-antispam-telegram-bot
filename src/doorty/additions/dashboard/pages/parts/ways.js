import { door } from './door.js';
import { h } from './dom.js';

/** Two doors to start with: our bot or your own one. */
export function ways({ bot, onOurs, onOwn }) {
  const way = (colour, name, title, text, steps, action, onclick) => h('li', { class: `way ${colour}` },
    h('div', { class: 'front' }, h('b', { class: 'plate' }, name), door('guarded', colour)),
    h('div', { class: 'about' },
      h('h2', {}, title), h('p', {}, text),
      h('ol', {}, steps.map((x) => h('li', {}, x))),
      h('button', { class: 'big', onclick }, action)));
  return h('ul', { class: 'ways' },
    bot && onOurs && way('teal', `@${bot.username}`, 'Our bot at your door', 'The fastest way. Nothing to create, nothing to install.',
      ['Add the bot to your group', 'Let it ban users', 'Set the rules'], 'Start with our bot', onOurs),
    onOwn && way('violet', '@your_bot', 'Your own bot', 'Your name and picture on the door. We do the work behind it.',
      ['Create a bot in @BotFather', 'Paste its token here', 'Check that it answers', 'Add it to your group'], 'Connect my bot', onOwn));
}
