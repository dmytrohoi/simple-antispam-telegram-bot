import { s } from './dom.js';

/**
 * The door from the logo. The guard looks out while the group is guarded.
 *
 * @param {'guarded' | 'empty' | 'open'} state
 * @param {string} colour the class with the colour of the door
 */
export function door(state, colour = 'teal') {
  const eye = (x) => [
    s('circle', { cx: x, cy: 31, r: 3.7, class: 'white' }),
    s('circle', { cx: x + 0.8, cy: 31.3, r: 1.7, class: 'night' }),
  ];
  return s('svg', { viewBox: '9 3 46 61', class: `door ${state} ${colour}`, 'aria-hidden': 'true' },
    s('path', { d: 'M13 64V13h34v51z', class: 'night' }),
    s('g', { class: 'eyes' }, eye(18), eye(26)),
    s('g', { class: 'leaf' },
      s('path', { d: 'M31 13 51 7v57H31z', class: 'wood' }),
      s('path', { d: 'M35 19l12-3.2V31l-12 1.5zM35 38l12-1v20H35z', class: 'panel' }),
      s('circle', { cx: 35, cy: 35.2, r: 2.3, class: 'knob' })));
}

/** Open the door for a moment, somebody has just knocked. */
export function knock(element) {
  element.classList.remove('knock');
  // Read the size, so that the animation starts again
  element.getBoundingClientRect();
  element.classList.add('knock');
}

const SIGNS = {
  ok: ['M7 12.5l3.3 3.3L17 9', 'Done'],
  bad: ['M12 6.5v7M12 17v.2', 'Problem'],
  wait: ['M7.5 12h.2M12 12h.2M16.500 12h.2', 'Waiting'],
};
export const sign = (state) => s('svg', { viewBox: '0 0 24 24', class: `sign ${state}`, role: 'img', 'aria-label': SIGNS[state][1] },
  s('circle', { cx: 12, cy: 12, r: 11 }),
  s('path', { d: SIGNS[state][0] }));
