CREATE TABLE IF NOT EXISTS card_decks (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  revision TEXT NOT NULL,
  content TEXT NOT NULL
);
