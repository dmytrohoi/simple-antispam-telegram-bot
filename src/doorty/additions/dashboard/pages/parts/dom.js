// Names of groups, bots and people come from Telegram, so everything goes to
// the page as text and never as HTML

const SVG = 'http://www.w3.org/2000/svg';

function fill(element, props, children) {
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith('on')) element.addEventListener(name.slice(2), value);
    else element.setAttribute(name, value === true ? '' : value);
  }
  element.append(...children.flat(3).filter((x) => x !== undefined && x !== null && x !== false));
  return element;
}

export const h = (tag, props, ...children) => fill(document.createElement(tag), props, children);
export const s = (tag, props, ...children) => fill(document.createElementNS(SVG, tag), props, children);

export const link = (href, text, props) => h('a', { href, ...props }, text);
// A page of Telegram opens in another tab, this one keeps waiting for the bot
export const outside = (href, text, props) => link(href, text, { target: '_blank', rel: 'noopener', ...props });

export const count = (n, one, many = `${one}s`) => `${n.toLocaleString('en')} ${n === 1 ? one : many}`;

const RELATIVE = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });
export function ago(seconds) {
  const passed = Math.max(0, Date.now() / 1000 - seconds);
  if (passed < 60) return 'just now';
  if (passed < 3600) return RELATIVE.format(-Math.floor(passed / 60), 'minute');
  if (passed < 86400) return RELATIVE.format(-Math.floor(passed / 3600), 'hour');
  return RELATIVE.format(-Math.floor(passed / 86400), 'day');
}
export const time = (seconds) => h('time', {
  datetime: new Date(seconds * 1000).toISOString(),
  title: new Date(seconds * 1000).toLocaleString('en'),
}, ago(seconds));

/** Ask in a window of the page, true if the person agrees. */
export function ask(title, text, yes) {
  return new Promise((resolve) => {
    const window = h('dialog', { 'aria-labelledby': 'askTitle' },
      h('h2', { id: 'askTitle' }, title),
      h('p', {}, text),
      h('div', { class: 'row' },
        h('button', { class: 'big', onclick: () => window.close('yes') }, yes),
        h('button', { class: 'quiet', onclick: () => window.close() }, 'Cancel')));
    window.addEventListener('close', () => {
      window.remove();
      resolve(window.returnValue === 'yes');
    });
    document.body.append(window);
    window.showModal();
  });
}
