import { startLink } from './api.js';
import { sign } from './door.js';
import { count, h, outside, time } from './dom.js';

const WEBHOOK = {
  missing: "Telegram doesn't send messages here. Connect the bot again.",
  other: 'Another program has taken this bot over. Connect it again to bring it back.',
  error: "Telegram couldn't deliver the last messages.",
};

/** Turn the answer of the server into lines: [state, title, explanation]. */
export function readChecks(bot, check) {
  const isConnected = check.token && check.webhook === 'ok';
  return [
    check.token
      ? ['ok', 'Telegram knows this bot', `@${bot.username}`]
      : ['bad', 'Telegram refuses the token', 'It was probably replaced in @BotFather. Connect the bot again with the new token.'],
    check.token && [check.webhook === 'ok' ? 'ok' : 'bad', 'Telegram sends messages here',
      check.webhook === 'ok'
        ? (check.last_update_at ? ['The last one came ', time(check.last_update_at)] : 'Nothing has come yet.')
        : [WEBHOOK[check.webhook], check.webhook_error && ` Telegram says: “${check.webhook_error}”`]],
    isConnected && (check.started_at
      ? ['ok', 'The bot answers', ['Somebody pressed Start ', time(check.started_at)]]
      : ['wait', 'The bot answers', [outside(startLink(bot), 'Open the bot'), ' and press Start, it should answer you.']]),
    isConnected && (!check.groups
      ? ['wait', 'It guards a group', 'It is not in any group yet.']
      : check.groups_not_ready
        ? ['bad', 'It guards every group', `In ${count(check.groups_not_ready, 'group')} of ${check.groups} the bot can't ban users.`]
        : ['ok', check.groups === 1 ? 'It guards a group' : 'It guards every group', count(check.groups, 'group')]),
  ].filter(Boolean);
}

export const showChecks = (lines) => h('ul', { class: 'checks' }, lines.map(([state, title, text]) => h('li', { class: state },
  sign(state), h('div', {}, h('b', {}, title), h('div', { class: 'why' }, text)))));
