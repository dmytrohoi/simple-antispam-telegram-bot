-- Settings of groups. Empty values mean that the group uses the default ones
CREATE TABLE groups (
  bot_id INTEGER NOT NULL,
  chat_id INTEGER NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  remove_user_after INTEGER,
  timeout_action TEXT,
  language TEXT,
  PRIMARY KEY (bot_id, chat_id)
);
