import { call, explain } from './api.js';
import { ask, h } from './dom.js';

const ERRORS = {
  bad_token: "Telegram doesn't accept this token. Copy it from @BotFather again, the whole line.",
  main_bot: 'This is our own bot. You can add it to your group without a token.',
  taken: 'Another person has connected this bot. If it is yours, revoke the token in @BotFather and connect the new one.',
  too_many: 'You have the most bots one person can connect. Disconnect one first.',
  blocked: 'This bot can\'t be connected here.',
};

/** Bots can be changed only soon after a sign-in, a forgotten browser is not enough. */
export const signInAgain = (page, action) => h('div', { class: 'stack' },
  h('p', {}, `To ${action}, sign in once more. This protects your bots if somebody else gets to your browser.`),
  h('button', { class: 'big', onclick: () => page.signIn() }, 'Sign in again'));

/** The form that connects a bot. */
export function tokenForm(page, action, onConnected) {
  if (!page.me.can_change_bots) return signInAgain(page, 'connect a bot');

  const place = h('div', { class: 'stack' });
  const status = h('p', { role: 'status' });
  const input = h('input', {
    id: 'token', type: 'password', autocomplete: 'off', spellcheck: 'false', required: true, 'aria-describedby': 'tokenNote',
  });
  const button = h('button', { class: 'big' }, action);
  const connect = async (token, replace) => {
    try {
      return (await call('POST', 'bots', { token, ...(replace && { replace }) })).bot;
    } catch (error) {
      if (error.message !== 'used_elsewhere' || replace) throw error;
      const isSure = await ask('This bot already works somewhere else',
        'Another program gets its messages now. If you connect the bot here, that program stops getting them.', 'Connect it here');
      return isSure ? connect(token, true) : null;
    }
  };
  const form = h('form', {
    class: 'stack',
    onsubmit: async (event) => {
      event.preventDefault();
      const token = input.value.trim();
      button.disabled = true;
      status.className = '';
      status.textContent = 'Asking Telegram…';
      try {
        const bot = await connect(token);
        input.value = '';
        status.textContent = '';
        if (bot) await onConnected(bot);
      } catch (error) {
        if (error.status === 401) page.signOut();
        else if (error.message === 'sign_in_again') place.replaceChildren(signInAgain(page, 'connect a bot'));
        else {
          status.className = 'bad';
          status.textContent = ERRORS[error.message] ?? explain(error);
        }
      }
      button.disabled = false;
    },
  },
  h('label', { for: 'token' }, 'Token from @BotFather'),
  input,
  h('p', { class: 'note', id: 'tokenNote' }, `The bot will belong to your account${page.me.name ? `, ${page.me.name}` : ''} (Telegram ID ${page.me.id}). We keep it encrypted and never show it again. You can revoke it in @BotFather at any time.`),
  button, status);
  place.append(form);
  return place;
}
