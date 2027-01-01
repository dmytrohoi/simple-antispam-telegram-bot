export class ApiError extends Error {
  constructor(status, reason, details = {}) {
    super(reason ?? 'offline');
    this.status = status;
    this.details = details;
  }
}

// Only for a page inside Telegram, an empty one means that it is signed out
let session = null;

/** Sign in with the data of Telegram. From now on the cookie is not used. */
export async function signInWith(launch) {
  session = '';
  ({ session } = await call('POST', 'telegram', { launch }));
}

export async function call(method, path, body) {
  let response;
  try {
    response = await fetch(`/api/${path}`, {
      method,
      headers: {
        ...(body && { 'Content-Type': 'application/json' }),
        ...(session !== null && { Authorization: `Bearer ${session}` }),
      },
      body: body && JSON.stringify(body),
      signal: AbortSignal.timeout(30_000),
    });
  } catch {
    throw new ApiError(0);
  }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, answer.error, answer);
  return answer;
}

/** The server looks at a few groups at a time, because it asks Telegram about each. */
export async function getGroups() {
  const groups = [];
  for (let from = 0; from !== null;) {
    const page = await call('GET', `groups?from=${from}`);
    groups.push(...page.groups);
    from = page.next;
  }
  return groups;
}

const REASONS = {
  not_found: 'It is not here any more, or you can no longer change it.',
  not_admin: 'Only administrators of the group who can ban users can do this.',
  too_often: 'Too many attempts. Try again in a minute.',
  sign_in_again: 'To protect your bots, they can be changed only within 10 minutes after you sign in.',
  telegram: "Telegram doesn't answer right now. Try again in a minute.",
  offline: "The dashboard doesn't answer. Check your connection and try again.",
};
export const explain = (error) => REASONS[error.message] ?? "It didn't work. Try again in a minute.";

export const addLink = (bot) => `https://t.me/${bot.username}?startgroup&admin=restrict_members`;
export const startLink = (bot) => `https://t.me/${bot.username}?start`;
