// The page inside Telegram, opened with the menu button of the bot. The script of
// Telegram does much more and would run next to tokens of bots, so it is not used:
// https://core.telegram.org/bots/webapps
const WEB = 'https://web.telegram.org';
const DATA = 'tgWebAppData';
const USED = 'usedData';

/** Tell something to the app around the page. It has another way in every app. */
function tell(name, data = {}) {
  if (window.TelegramWebviewProxy) window.TelegramWebviewProxy.postEvent(name, JSON.stringify(data));
  else if (window.external && 'notify' in window.external) window.external.notify(JSON.stringify({ eventType: name, eventData: data }));
  else if (parent !== window) parent.postMessage(JSON.stringify({ eventType: name, eventData: data }), WEB);
}

/**
 * Read the data from the address.
 *
 * Only one value is accepted, and nothing before it: somebody can open this page
 * with their own data in the address, then Telegram adds the real one after it.
 */
function read(hash) {
  const values = new URLSearchParams(hash.slice(1)).getAll(DATA);
  return hash.startsWith(`#${DATA}=`) && values.length === 1 && hash.split(DATA).length === 2 ? values[0] : null;
}

/**
 * Is it a window of a bot? Everybody can send a link with their own data, and the
 * browser inside Telegram looks the same to the page, also the window of a game in
 * the web version. But only the window of a bot answers this question.
 */
function isWindowOfBot() {
  return new Promise((resolve) => {
    let isAnswered = false;
    let questions = 0;
    const receiveEvent = (name) => {
      if (name !== 'theme_changed') return;
      isAnswered = true;
      resolve(true);
    };
    // Apps look for different names, the web version sends a message
    window.TelegramGameProxy = { receiveEvent };
    window.Telegram = { WebView: { receiveEvent } };
    addEventListener('message', ({ source, origin, data }) => {
      if (parent === window || source !== parent || origin !== WEB) return;
      try {
        receiveEvent(JSON.parse(data).eventType);
      } catch {
        // It is not for us
      }
    });
    const ask = () => {
      if (isAnswered) return;
      if (questions === 10) {
        resolve(false);
        return;
      }
      questions += 1;
      tell('web_app_request_theme');
      setTimeout(ask, 500);
    };
    ask();
  });
}

// Browsers can forbid to keep things in a frame. Then the first address signs in
// again after a sign-out, until its data is too old (10 minutes)
function keep(name, value) {
  try {
    if (value === null) sessionStorage.removeItem(name);
    else sessionStorage.setItem(name, value);
  } catch { /* see above */ }
}
function getKept(name) {
  try {
    return sessionStorage.getItem(name);
  } catch {
    return null;
  }
}

/** Sign out of this window: the page stays inside Telegram, but its data is used up. */
export function forgetLaunch(launch) {
  keep(DATA, '');
  keep(USED, launch);
}

/**
 * Take what Telegram has added to the address. Null in a usual browser, an empty
 * text after a sign-out.
 */
export async function takeLaunch() {
  const { hash } = location;
  const isNew = hash.includes('tgWebApp');
  if (isNew) history.replaceState(null, '', '/');
  // The app can load the page again: without the data, or with the old one
  let launch = isNew ? read(hash) : getKept(DATA);
  // An address that is not clear, the data from before is not for it
  if (isNew && launch === null) keep(DATA, null);
  if (launch === null || !await isWindowOfBot()) return null;
  if (launch === getKept(USED)) launch = '';
  keep(DATA, launch);
  tell('web_app_ready');
  tell('web_app_expand');
  // The window around the page has no tabs, the app opens other addresses itself
  document.addEventListener('click', (event) => {
    const url = event.target.closest?.('a[href]');
    if (!url || url.origin === location.origin) return;
    event.preventDefault();
    if (url.hostname === 't.me') tell('web_app_open_tg_link', { path_full: url.pathname + url.search });
    else tell('web_app_open_link', { url: url.href });
  });
  return launch;
}
