-- Bots that people connected by token
CREATE TABLE own_bots (
  bot_id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL,
  username TEXT NOT NULL,
  name TEXT NOT NULL,
  -- Encrypted, see additions/multi_bots/tokens.py
  token TEXT NOT NULL,
  -- 0 after Telegram refused the token
  is_working INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL
);
CREATE INDEX own_bots_owner ON own_bots (owner_id);
