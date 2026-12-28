import { ApiError, call, signInWith } from './parts/api.js';
import { h, link } from './parts/dom.js';
import { showBot } from './parts/bot.js';
import { showGroup } from './parts/group.js';
import { showHome } from './parts/home.js';
import { showHouse } from './parts/house.js';
import { showOurs, showOwn, showStart } from './parts/start.js';
import { forgetLaunch, takeLaunch } from './parts/telegram.js';
import { showWelcome } from './parts/welcome.js';

const PAGES = [
  [/^$/, showHome],
  [/^start$/, showStart],
  [/^start\/ours$/, showOurs],
  [/^start\/own(?:\/(\d+))?$/, showOwn],
  [/^group\/(\d+)\/(-?\d+)$/, showGroup],
  [/^bot\/(\d+)$/, showBot],
  [/^house$/, showHouse],
];
const NEXT = 'next';
const REASONS = {
  failed: "Telegram's answer couldn't be confirmed. Try to sign in once more.",
  cancelled: 'You closed the sign-in. Try once more when you are ready.',
  launch: "Telegram's answer is too old or couldn't be confirmed. Close this window and press the Dashboard button again.",
  ended: 'Your sign-in has ended. Sign in again to continue.',
  out: 'You are signed out.',
  everywhere: 'You are signed out in all browsers.',
};
const OPEN_AGAIN = 'Close this window and press the Dashboard button in the chat with the bot. It signs you in.';

const main = document.getElementById('page');
const menu = document.getElementById('menu');
const notice = document.getElementById('notice');
const launch = await takeLaunch();
let me = null;
let visit = new AbortController();

const getPath = () => location.hash.replace(/^#\/?/, '');

/** What a page can use. It stops its timers when another page opens. */
function createPage(signal) {
  return {
    signal,
    me,
    show(...parts) {
      if (!signal.aborted) main.replaceChildren(...parts.flat(3).filter(Boolean));
    },
    /** Sign in and come back to the same step. */
    signIn(path = getPath()) {
      // Telegram gives new data only to a new window, and its sign-in page does
      // not open in a frame
      if (launch !== null || parent !== window) {
        notice.textContent = OPEN_AGAIN;
        return;
      }
      sessionStorage.setItem(NEXT, path);
      location.assign('/login');
    },
    signOut: () => showSignedOut('ended'),
    /** Read who it is again, for example after a bot is connected. */
    async refresh() {
      me = await call('GET', 'me');
      this.me = me;
    },
    tell(text) {
      notice.textContent = text;
    },
    /** Repeat while the page is open and visible. Errors only skip one turn. */
    every(seconds, work) {
      let isBusy = false;
      const timer = setInterval(async () => {
        if (isBusy || document.hidden) return;
        isBusy = true;
        try {
          await work();
        } catch (error) {
          if (!(error instanceof ApiError)) throw error;
          if (error.status === 401 && !signal.aborted) showSignedOut('ended');
        } finally {
          isBusy = false;
        }
      }, seconds * 1000);
      const stop = () => clearInterval(timer);
      signal.addEventListener('abort', stop);
      return stop;
    },
  };
}

function showMenu() {
  if (!me) return menu.replaceChildren();
  const path = getPath();
  const item = (to, text) => link(`#/${to}`, text, { 'aria-current': path === to && 'page' });
  const signOut = (request, reason, text) => h('button', {
    class: 'plain',
    onclick: async () => {
      try {
        await call('DELETE', request);
      } catch (error) {
        if (error.status !== 401) {
          notice.textContent = "You are still signed in, the dashboard doesn't answer. Try again.";
          return;
        }
      }
      // The next person here should not get to the page of this one
      if (launch) forgetLaunch(launch);
      history.replaceState(null, '', '/');
      showSignedOut(reason);
    },
  }, text);
  return menu.replaceChildren(item('', 'My doors'), ...(me.is_owner ? [item('house', 'Whole house')] : []),
    h('details', { class: 'person' }, h('summary', {}, me.name || 'You'),
      h('div', {}, signOut('session', 'out', 'Sign out'), signOut('sessions', 'everywhere', 'Sign out everywhere'))));
}

async function showSignedOut(reason) {
  visit.abort();
  visit = new AbortController();
  me = null;
  showMenu();
  document.title = 'Sign in | Doorty';
  await showWelcome(createPage(visit.signal), REASONS[reason]);
  main.classList.remove('old');
}

async function open() {
  visit.abort();
  visit = new AbortController();
  const { signal } = visit;
  notice.textContent = '';
  main.classList.add('old');
  try {
    // Signed out here before, and the cookie is of a usual browser
    if (launch === '') {
      await showSignedOut('out');
      return undefined;
    }
    if (launch !== null && !open.isSignedIn) {
      await signInWith(launch);
      open.isSignedIn = true;
    }
    me ??= await call('GET', 'me');
    const path = getPath();
    const [match, show] = PAGES.map(([pattern, page]) => [pattern.exec(path), page]).find(([x]) => x) ?? [];
    if (!match) return location.replace('#/');
    showMenu();
    const title = await show(createPage(signal), ...match.slice(1));
    if (signal.aborted) return undefined;
    document.title = `${title} | Doorty`;
    // People with a screen reader hear that the page is another one now
    main.querySelector('h1')?.setAttribute('tabindex', '-1');
    if (open.isSecond) main.querySelector('h1')?.focus({ preventScroll: true });
    open.isSecond = true;
    scrollTo(0, 0);
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    if (signal.aborted) return undefined;
    if (error.message === 'wrong_launch') await showSignedOut('launch');
    else if (error.status === 401) await showSignedOut(new URLSearchParams(location.search).get('login') ?? (me && 'ended'));
    else if (error.status === 404) {
      createPage(signal).show(h('h1', {}, 'Nobody opens this door'),
        h('p', {}, 'The group or the bot is not here, or you can no longer change it. Only people who can ban users in a group see it.'),
        h('p', {}, link('#/', 'Back to my doors', { class: 'big' })));
    } else if (error.status === 429) {
      createPage(signal).show(h('h1', {}, 'Too many attempts'),
        h('p', {}, 'Your settings are safe. Wait a minute and try again.'),
        h('p', {}, h('button', { class: 'big', onclick: open }, 'Try again')));
    } else {
      createPage(signal).show(h('h1', {}, "The dashboard doesn't answer"),
        h('p', {}, 'Your settings are safe. Check your connection and try again.'),
        h('p', {}, h('button', { class: 'big', onclick: open }, 'Try again')));
    }
  } finally {
    if (!signal.aborted) main.classList.remove('old');
  }
  return undefined;
}

addEventListener('hashchange', open);
// The step that was open before the sign-in
const next = launch !== null || parent !== window ? null : sessionStorage.getItem(NEXT);
const isFailed = new URLSearchParams(location.search).has('login');
if (next !== null && !isFailed) {
  sessionStorage.removeItem(NEXT);
  history.replaceState(null, '', `/#/${next}`);
}
await open();
if (isFailed) history.replaceState(null, '', `/${location.hash}`);
