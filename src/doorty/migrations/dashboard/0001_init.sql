CREATE TABLE sessions (
  -- SHA-256 of the cookie, the cookie itself is not stored
  id_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  user_name TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX sessions_user ON sessions (user_id);

-- People who signed in, only to count them
CREATE TABLE users (
  user_id INTEGER PRIMARY KEY,
  created_at INTEGER NOT NULL,
  last_login_at INTEGER NOT NULL
);

-- Only helps to find groups of a person, rights are always checked in Telegram
CREATE TABLE group_admins (
  bot_id INTEGER NOT NULL,
  chat_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  PRIMARY KEY (bot_id, chat_id, user_id)
);
CREATE INDEX group_admins_user ON group_admins (user_id);

-- What the dashboard knows about a group besides its settings
CREATE TABLE group_state (
  bot_id INTEGER NOT NULL,
  chat_id INTEGER NOT NULL,
  -- Can the bot remove people there? Empty for groups that were there before
  -- the dashboard, until the timer asks Telegram about them
  is_ready INTEGER,
  -- When was the group told that the bot can't?
  reminded_at INTEGER,
  -- Newcomers of a short time, many of them look like a raid
  raid_since INTEGER NOT NULL DEFAULT 0,
  raid_joins INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (bot_id, chat_id)
);

-- What the dashboard knows about a bot
CREATE TABLE bot_state (
  bot_id INTEGER PRIMARY KEY,
  -- When somebody pressed Start in a private chat
  started_at INTEGER,
  -- Exact to 10 minutes, see stats.py
  last_update_at INTEGER
);

-- How many times something happened in a day (UTC), for each bot. Bot 0 has
-- requests of pages and numbers of bots that are not here any more. Its row
-- with an empty day has the sums of all time
CREATE TABLE stats (
  day TEXT NOT NULL,
  bot_id INTEGER NOT NULL,
  joined INTEGER NOT NULL DEFAULT 0,
  confirmed INTEGER NOT NULL DEFAULT 0,
  "left" INTEGER NOT NULL DEFAULT 0,
  removed INTEGER NOT NULL DEFAULT 0,
  banned INTEGER NOT NULL DEFAULT 0,
  -- A silent person could not be removed
  failed INTEGER NOT NULL DEFAULT 0,
  group_added INTEGER NOT NULL DEFAULT 0,
  group_removed INTEGER NOT NULL DEFAULT 0,
  -- An estimate, see stats.py
  requests INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (day, bot_id)
);

-- The same for each group, it is deleted with the group
CREATE TABLE group_stats (
  bot_id INTEGER NOT NULL,
  chat_id INTEGER NOT NULL,
  day TEXT NOT NULL,
  joined INTEGER NOT NULL DEFAULT 0,
  confirmed INTEGER NOT NULL DEFAULT 0,
  "left" INTEGER NOT NULL DEFAULT 0,
  removed INTEGER NOT NULL DEFAULT 0,
  banned INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  requests INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (bot_id, chat_id, day)
);

-- What happened in the last days, without people
CREATE TABLE events (
  id INTEGER PRIMARY KEY,
  time INTEGER NOT NULL,
  bot_id INTEGER NOT NULL,
  chat_id INTEGER NOT NULL,
  name TEXT NOT NULL
);
CREATE INDEX events_group ON events (bot_id, chat_id);

-- Groups and bots that the owner of the service refused
CREATE TABLE blocks (
  kind TEXT NOT NULL,
  id INTEGER NOT NULL,
  label TEXT NOT NULL,
  -- The owner of a blocked bot can't connect other bots
  owner_id INTEGER,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (kind, id)
);

-- When a message was sent to the owner of the service, to not repeat it
CREATE TABLE alerts (
  name TEXT PRIMARY KEY,
  sent_at INTEGER NOT NULL
);
