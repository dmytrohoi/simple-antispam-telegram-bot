import { ApiError, call, explain } from './api.js';
import { h } from './dom.js';

/** Settings of a group. Every change is saved right away. */
export function rules(group, onSignedOut) {
  const { settings } = group;
  const path = `groups/${group.bot_id}/${group.chat_id}`;
  const output = h('output', { for: 'time' });
  const time = h('input', { id: 'time', type: 'range', name: 'remove_user_after', min: 1, max: 60, value: settings.remove_user_after });
  const showTime = () => { output.textContent = `${time.value} ${time.value === '1' ? 'minute' : 'minutes'}`; };
  const saved = h('p', { class: 'note', role: 'status' }, 'Changes are saved right away.');
  const choice = (name, title, options) => h('fieldset', {}, h('legend', {}, title), h('div', { class: 'choices' },
    options.map(([value, text]) => h('label', {}, h('input', { type: 'radio', name, value, checked: settings[name] === value }), text))));

  const form = h('form', { class: 'rules', onsubmit: (event) => event.preventDefault() },
    h('div', {}, h('label', { for: 'time' }, 'Time to press the button: ', output), time),
    choice('timeout_action', 'If they stay silent', [['remove', 'Remove, can come back'], ['ban', 'Ban forever']]),
    choice('language', 'The bot speaks', [['en', 'English'], ['uk', 'Українська']]),
    saved);
  time.addEventListener('input', showTime);
  showTime();

  const fill = (x) => {
    for (const [name, value] of Object.entries(x)) if (form.elements[name]) form.elements[name].value = value;
    showTime();
  };
  // One request at a time, so that an old answer can't replace a new choice
  let queue = Promise.resolve();
  let waiting = 0;
  form.addEventListener('change', ({ target }) => {
    const change = { [target.name]: target === time ? Number(time.value) : target.value };
    waiting += 1;
    saved.className = 'note';
    saved.textContent = 'Saving…';
    queue = queue.then(async () => {
      let error;
      try {
        Object.assign(settings, (await call('PATCH', path, change)).settings);
      } catch (e) {
        if (!(e instanceof ApiError)) throw e;
        if (e.status === 401) return onSignedOut();
        error = e;
      }
      waiting -= 1;
      if (waiting) return undefined;
      fill(settings);
      saved.className = error ? 'bad' : 'note';
      saved.textContent = error ? `Not saved. ${explain(error)}` : 'Saved. The next person who knocks gets the new rules.';
      return undefined;
    });
  });
  return form;
}
