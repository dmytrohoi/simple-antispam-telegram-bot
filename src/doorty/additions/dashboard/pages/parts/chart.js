import { ApiError, explain } from './api.js';
import { count, h, s } from './dom.js';

// From the bottom of a column to its top. The colours are in style.css
const SERIES = [
  ['in', 'Came in', (x) => x.confirmed],
  ['left', 'Left', (x) => x.left],
  ['out', 'Shown out', (x) => x.removed + (x.banned ?? 0)],
];
const KEYS = ['joined', 'confirmed', 'left', 'removed', 'banned', 'failed'];
const DAY = 86_400_000;
const HEIGHT = 220;
const LEFT = 40;
const TOP = 12;
const BOTTOM = 26;
const GAP = 2;

const month = new Intl.DateTimeFormat('en', { month: 'short', timeZone: 'UTC' });
const format = new Intl.DateTimeFormat('en', { day: 'numeric', month: 'short', timeZone: 'UTC' });
const day = (x) => format.format(new Date(x));
const range = (from, to) => `${day(from)}–${month.format(new Date(from)) === month.format(new Date(to)) ? Number(to.slice(8)) : day(to)}`;

/** The server sends only days when something happened, the rest are zeros. */
export function fillDays(days, today, length) {
  const known = new Map(days.map((x) => [x.day, x]));
  const last = Date.parse(today);
  return Array.from({ length }, (_, i) => {
    const date = new Date(last - (length - 1 - i) * DAY).toISOString().slice(0, 10);
    const found = known.get(date);
    return Object.fromEntries([['day', date], ...KEYS.map((key) => [key, found?.[key] ?? 0])]);
  });
}

export function sum(days) {
  return Object.fromEntries(KEYS.map((key) => [key, days.reduce((n, x) => n + x[key], 0)]));
}

/** Ninety columns do not fit on a phone, so long periods are shown by weeks. */
function group(days) {
  const size = days.length > 31 ? 7 : 1;
  const columns = [];
  // From the end, so that the last week is a full one
  for (let end = days.length; end > 0; end -= size) {
    const part = days.slice(Math.max(0, end - size), end);
    const name = part.length > 1 ? range(part[0].day, part.at(-1).day) : day(part[0].day);
    columns.unshift({ ...sum(part), name, start: day(part[0].day) });
  }
  return columns;
}

function getTop(max) {
  if (max <= 4) return 4;
  const step = 10 ** Math.floor(Math.log10(max / 4));
  return [1, 2, 2.5, 5, 10].map((x) => Math.ceil(x * step) * 4).find((x) => x >= max);
}

function draw(columns, width) {
  const plot = HEIGHT - TOP - BOTTOM;
  const top = getTop(Math.max(...columns.map((x) => SERIES.reduce((n, [, , get]) => n + get(x), 0))));
  const step = (width - LEFT) / columns.length;
  const bar = Math.max(3, Math.min(24, step * 0.66));
  const y = (n) => TOP + plot * (1 - n / top);
  const every = Math.ceil(72 / step);

  return [
    [0, 1, 2, 3, 4].map((i) => [
      s('line', { x1: LEFT, x2: width, y1: y(top * i / 4), y2: y(top * i / 4), class: i ? 'grid' : 'grid base' }),
      s('text', { x: LEFT - 8, y: y(top * i / 4) + 4, 'text-anchor': 'end' }, (top * i / 4).toLocaleString('en')),
    ]),
    columns.map((column, i) => {
      const x = LEFT + step * i + (step - bar) / 2;
      const parts = SERIES.map(([name, , get]) => [name, get(column)]).filter(([, n]) => n);
      let bottom = 0;
      return s('g', { class: 'column', 'data-i': i },
        s('rect', { x: LEFT + step * i, y: TOP, width: step, height: plot, class: 'hit' }),
        parts.map(([name, n], j) => {
          const from = y(bottom) - (j ? GAP : 0);
          bottom += n;
          const to = Math.min(y(bottom), from - 1);
          const r = j === parts.length - 1 ? Math.min(4, bar / 2, from - to) : 0;
          return s('path', {
            class: name,
            d: `M${x} ${from}V${to + r}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}V${from}z`,
          });
        }),
        // Counted from the right, so that today always has its name
        (columns.length - 1 - i) % every === 0 && s('text', {
          x: i === columns.length - 1 && every > 1 ? width : x + bar / 2,
          y: HEIGHT - 6,
          'text-anchor': i === columns.length - 1 && every > 1 ? 'end' : 'middle',
        }, column.start));
    }),
  ];
}

/** Columns with people who came in, left and were shown out. */
export function chart(days) {
  const columns = group(days);
  const all = sum(days);
  const tip = h('div', { class: 'tip', role: 'status', hidden: true });
  const plot = s('svg', {
    height: HEIGHT, tabindex: 0, role: 'img',
    'aria-label': `${count(all.joined, 'person', 'people')} knocked, ${all.confirmed} came in, ${all.left} left, `
      + `${all.removed + all.banned} shown out. Use the arrow keys to read each column.`,
  });
  const box = h('div', { class: 'plot' }, plot, tip);

  let current = -1;
  const show = (i) => {
    plot.querySelector('.on')?.classList.remove('on');
    current = i;
    tip.hidden = i < 0;
    if (i < 0) return;
    const column = columns[i];
    const place = plot.querySelector(`[data-i="${i}"]`);
    place.classList.add('on');
    tip.replaceChildren(h('b', {}, column.name),
      h('span', {}, h('strong', {}, column.joined), ' knocked'),
      ...SERIES.map(([name, text, get]) => h('span', { class: name }, h('strong', {}, get(column)), ` ${text.toLowerCase()}`)));
    const { left, width } = place.querySelector('.hit').getBoundingClientRect();
    const frame = box.getBoundingClientRect();
    const middle = left + width / 2 - frame.left;
    tip.style.left = `${Math.max(0, Math.min(frame.width - tip.offsetWidth, middle - tip.offsetWidth / 2))}px`;
  };
  plot.addEventListener('pointermove', (event) => show(Number(event.target.closest('.column')?.dataset.i ?? -1)));
  plot.addEventListener('pointerleave', () => show(-1));
  plot.addEventListener('blur', () => show(-1));
  plot.addEventListener('keydown', (event) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (event.key === 'Escape') show(-1);
    if (!move) return;
    event.preventDefault();
    show(current < 0 ? columns.length - 1 : Math.max(0, Math.min(columns.length - 1, current + move)));
  });

  // The text of a stretched picture would change its size, so it is drawn again
  new ResizeObserver(([entry]) => {
    const width = Math.floor(entry.contentRect.width);
    if (!width || width === Number(plot.getAttribute('width'))) return;
    plot.setAttribute('width', width);
    plot.replaceChildren(...draw(columns, width).flat(3).filter(Boolean));
  }).observe(box);

  return h('figure', { class: 'chart' },
    h('ul', { class: 'legend' }, SERIES.map(([name, text]) => h('li', { class: name }, text))),
    box,
    h('details', {}, h('summary', {}, 'Show as a table'),
      h('div', { class: 'scroll' }, h('table', {},
        h('thead', {}, h('tr', {}, ['When', 'Knocked', ...SERIES.map(([, text]) => text)].map((x) => h('th', { scope: 'col' }, x)))),
        h('tbody', {}, columns.toReversed().map((column) => h('tr', {},
          h('th', { scope: 'row' }, column.name), h('td', {}, column.joined),
          SERIES.map(([, , get]) => h('td', {}, get(column))))))))));
}

/** Numbers of a period with the chart, the same for a group, a bot and the whole house. */
export function statistics({ days, today }, length) {
  const filled = fillDays(days, today, length);
  const all = sum(filled);
  const out = all.removed + all.banned;
  // Those who still wait at the door are not here
  const answered = all.confirmed + all.left + out;
  const tile = (label, value) => h('div', {}, h('dt', {}, label), h('dd', {}, value));
  return [
    h('dl', { class: 'tiles' },
      tile('Knocked', all.joined.toLocaleString('en')),
      tile('Came in', all.confirmed.toLocaleString('en')),
      tile('Left', all.left.toLocaleString('en')),
      tile('Shown out', out.toLocaleString('en')),
      tile('Pressed the button', answered ? `${Math.round(all.confirmed / answered * 100)}%` : '–')),
    all.joined || answered
      ? chart(filled)
      : h('p', { class: 'note' }, 'Nobody has knocked in this period. Numbers appear here after the first new member.'),
    all.failed > 0 && h('p', { class: 'bad' },
      `The bot could not remove ${count(all.failed, 'silent person', 'silent people')}. Check that it still can ban users.`),
  ];
}

/**
 * Numbers of the last days with a choice of the period.
 *
 * @param {object} first the answer for 30 days
 * @param {(days: number) => Promise<object>} load asks for another period
 */
export function numbers(first, load) {
  let length = 30;
  const place = h('div', { class: 'numbers', 'aria-live': 'polite' });
  const show = (answer) => place.replaceChildren(...statistics(answer, length).flat().filter(Boolean));
  show(first);
  const change = async (days) => {
    length = days;
    place.classList.add('old');
    try {
      const answer = await load(days);
      // Somebody could choose another period in the meantime
      if (length === days) show(answer);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      place.replaceChildren(h('p', { class: 'bad' }, explain(error)));
    } finally {
      place.classList.remove('old');
    }
  };
  return {
    show,
    getLength: () => length,
    element: h('section', { 'aria-labelledby': 'numbers' },
      h('div', { class: 'title' }, h('h2', { id: 'numbers' }, 'Who knocked'),
        h('div', { class: 'choices small', role: 'radiogroup', 'aria-label': 'Period' }, [7, 30, 90].map((x) => h('label', {},
          h('input', { type: 'radio', name: 'period', value: x, checked: x === 30, onchange: () => change(x) }), `${x} days`)))),
      h('div', { class: 'card' }, place)),
  };
}
