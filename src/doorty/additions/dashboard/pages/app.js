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
let isSigningOut = false;

const getPath = () => location.hash.replace(/^#\/?/, '');

/** Leave the page of before, with its timers and with what it has said. */
function leave() {
  visit.abort();
  visit = new AbortController();
  notice.textContent = '';
  return visit.signal;
}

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
    signOut() {
      // The answer can come after the person has signed out
      if (!signal.aborted) showSignedOut('ended');
    },
    /** Read who it is again, for example after a bot is connected. */
    async refresh() {
      this.me = await call('GET', 'me');
      // They can sign out before this answer comes
      if (me) me = this.me;
    },
    /** Open another page, if the person has not done that before this answer. */
    go(to) {
      if (!signal.aborted) location.hash = to;
    },
    tell(text) {
      notice.textContent = text;
    },
    /** Repeat while the page is open and visible. Errors only skip one turn. */
    every(seconds, work) {
      // Another page has opened while this one was loading
      if (signal.aborted) return () => {};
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

/** Requests are counted for the person, so a thief can use them up too. Then only these two buttons help. */
function showTooOften(page) {
  page.show(h('h1', {}, 'Too many attempts'),
    h('p', {}, 'Your settings are safe. Wait a minute and try again.'),
    h('p', {}, h('button', { class: 'big', onclick: open }, 'Try again')),
    // If Telegram has not signed in anybody here, there is nothing to end
    (launch === null || open.isSignedIn) && [
      h('p', {}, 'If this comes back, somebody else may be signed in as you. Then sign out everywhere. If that is refused too, sign in again first.'),
      h('div', { class: 'again' }, signOutButton('sessions', 'everywhere', 'Sign out everywhere'),
        h('button', { class: 'plain', onclick: () => page.signIn() }, 'Sign in again')),
    ]);
}

function signOutButton(request, reason, text) {
  return h('button', {
    class: 'plain',
    onclick: async () => {
      // The answer to a second click would be that nobody is signed in
      if (isSigningOut) return;
      isSigningOut = true;
      const wasSignedIn = me !== null;
      const { status } = await call('DELETE', request).catch((error) => error);
      isSigningOut = false;
      if (status === undefined || status === 401) {
        // The next person here should not get to the page of this one
        if (launch) forgetLaunch(launch);
        history.replaceState(null, '', '/');
        // With 401 this session was over before, but others can still be there
        showSignedOut(status === 401 ? 'ended' : reason);
        return;
      }
      // A timer has heard meanwhile that the sign-in is over, and the page says so
      if (wasSignedIn && !me) return;
      if (status === 429) {
        const page = createPage(leave());
        // The open menu would cover it
        showMenu();
        showTooOften(page);
        main.classList.remove('old');
        notice.textContent = 'You are still signed in.';
      } else {
        notice.textContent = "You are still signed in, the dashboard doesn't answer. Try again.";
      }
    },
  }, text);
}

function showMenu() {
  if (!me) return menu.replaceChildren();
  const path = getPath();
  const item = (to, text) => link(`#/${to}`, text, { 'aria-current': path === to && 'page' });
  return menu.replaceChildren(item('', 'My doors'), ...(me.is_owner ? [item('house', 'Whole house')] : []),
    h('details', { class: 'person' }, h('summary', {}, me.name || 'You'),
      h('div', {}, signOutButton('session', 'out', 'Sign out'), signOutButton('sessions', 'everywhere', 'Sign out everywhere'))));
}

async function showSignedOut(reason) {
  const signal = leave();
  me = null;
  // Nobody should see or press the page of before until the next one is there
  main.replaceChildren(h('p', {}, 'Opening the door…'));
  showMenu();
  document.title = 'Sign in | Doorty';
  await showWelcome(createPage(signal), REASONS[reason]);
  main.classList.remove('old');
}

async function open() {
  const signal = leave();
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
    const person = me ?? await call('GET', 'me');
    // They can sign out before this answer comes
    if (signal.aborted) return undefined;
    me = person;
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
    else if (error.status === 401) {
      const login = new URLSearchParams(location.search).get('login');
      // A link can say anything, the server says only these two
      await showSignedOut(['failed', 'cancelled'].includes(login) ? login : me && 'ended');
    } else if (error.status === 404) {
      createPage(signal).show(h('h1', {}, 'Nobody opens this door'),
        h('p', {}, 'The group or the bot is not here, or you can no longer change it. Only people who can ban users in a group see it.'),
        h('p', {}, link('#/', 'Back to my doors', { class: 'big' })));
    } else if (error.status === 429) {
      showTooOften(createPage(signal));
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
