import { addLink, call, explain } from './api.js';
import { numbers } from './chart.js';
import { readChecks, showChecks } from './checks.js';
import { ask, h, link, outside } from './dom.js';
import { feed } from './events.js';
import { groupCard } from './home.js';
import { signInAgain, tokenForm } from './token.js';

export async function showBot(page, id) {
  const load = (days) => call('GET', `bots/${id}?days=${days}`);
  const [bot, check] = await Promise.all([load(30), call('GET', `bots/${id}/check`)]);
  const isMain = bot.id === page.me.bot.id;
  const isMine = page.me.bots?.some((x) => x.id === bot.id);

  // ---- does it work
  const checks = h('div', { role: 'status' });
  const again = h('div', {});
  const show = (answer) => {
    checks.replaceChildren(showChecks(readChecks(bot, answer)));
    const isBroken = !answer.token || answer.webhook !== 'ok';
    if (!isBroken || !(isMine || isMain)) again.replaceChildren();
    else if (!again.children.length) again.replaceChildren(answer.token ? reconnect() : tokenForm(page, 'Connect again', openConnected));
  };
  // It can be a token of another bot
  const openConnected = (x) => (x.id === bot.id ? reopen() : location.assign(`#/bot/${x.id}`));
  const reopen = async () => {
    await page.refresh();
    show(await call('GET', `bots/${id}/check`));
  };
  const reconnect = () => {
    const status = h('p', { role: 'status' });
    return h('div', { class: 'stack' }, h('button', {
      class: 'big',
      onclick: async ({ target }) => {
        target.disabled = true;
        try {
          await call('POST', `bots/${id}/connect`);
          await reopen();
        } catch (error) {
          if (error.status === 401) page.signOut();
          else if (error.message === 'sign_in_again') again.replaceChildren(signInAgain(page, 'connect the bot'));
          else status.textContent = explain(error);
        }
        target.disabled = false;
      },
    }, 'Connect again'), status);
  };
  show(check);

  // ---- goodbye
  const goodbye = h('div', { class: 'stack' });
  goodbye.append(h('p', {}, 'Its groups will no longer be guarded, and we delete its token, settings and numbers. The bot itself stays yours in @BotFather.'),
    h('button', {
      class: 'quiet',
      onclick: async () => {
        if (!await ask(`Disconnect @${bot.username}?`, 'Its groups will no longer be guarded, and their settings and numbers will be deleted.', 'Disconnect')) return;
        try {
          await call('DELETE', `bots/${id}`);
          await page.refresh();
          location.hash = '#/';
        } catch (error) {
          if (error.status === 401) page.signOut();
          else if (error.message === 'sign_in_again') goodbye.replaceChildren(signInAgain(page, 'disconnect the bot'));
          else page.tell(explain(error));
        }
      },
    }, `Disconnect @${bot.username}`));

  const news = h('div', {});
  const showNews = (x) => news.replaceChildren(feed(x.events, 'Nothing in the last 7 days.', { limit: 8, withTitle: true }));
  showNews(bot);
  const table = numbers(bot, load);
  page.show(
    h('p', {}, link('#/', '← My doors')),
    h('h1', { class: 'name' }, bot.name || `@${bot.username}`),
    h('div', { class: 'pair' },
      h('section', { class: 'card', 'aria-labelledby': 'works' }, h('h2', { id: 'works' }, 'Does it work?'), checks, again),
      h('section', { class: 'card', 'aria-labelledby': 'news' }, h('h2', { id: 'news' }, "What's happening"), news)),
    table.element,
    // The owner of the service does not see groups of other people
    bot.groups && h('section', { 'aria-labelledby': 'groups' },
      h('div', { class: 'title' }, h('h2', { id: 'groups' }, 'Its groups'),
        isMain ? outside(addLink(bot), 'Add to a group', { class: 'big' }) : link(`#/start/own/${bot.id}`, 'Add to a group', { class: 'big' })),
      bot.groups.length ? h('ul', { class: 'groups' }, bot.groups.map(groupCard)) : h('p', { class: 'note' }, 'It is not in any group yet.')),
    isMine && h('section', { class: 'card', 'aria-labelledby': 'bye' }, h('h2', { id: 'bye' }, 'Disconnect the bot'), goodbye));

  let turn = 0;
  page.every(15, async () => {
    show(await call('GET', `bots/${id}/check`));
    turn += 1;
    if (turn % 2) return;
    const length = table.getLength();
    const answer = await load(length);
    showNews(answer);
    if (length === table.getLength()) table.show(answer);
  });
  return bot.name || `@${bot.username}`;
}
