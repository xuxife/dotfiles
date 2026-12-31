"""One SQLite file for all of inbound: $INBOUND_STATE (a directory) or
~/.local/state/inbound/inbound.sqlite3 (WAL).

events    the log (14-day prune); `seq` is the cursor agents and bound chats resume from. `cls` is set
          on what feeds log (mail kind icm|ado|..., mention) and is what `inbound read` shows
subjects  one row per thing watched; owner auto (found by a feed) or pinned (added by a person)
bindings  chat <-> subject: when the chat last prompted, and the last event it was shown
subs      standing feeds (adapter.discover): cursor (JSON), next_due, strikes, last ok
sessions, meta  session id mapping (local, AHP, chat) and small key-value state
"""
import os
from pathlib import Path
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT, id TEXT, at REAL, actor TEXT, mine INTEGER,
    kind TEXT, attention TEXT, text TEXT, links TEXT, facts TEXT, cls TEXT, UNIQUE(subject, id));
CREATE INDEX IF NOT EXISTS events_cls ON events(cls, seq);
CREATE TABLE IF NOT EXISTS subjects(
    key TEXT PRIMARY KEY, adapter TEXT, owner TEXT DEFAULT 'pinned', ref TEXT, url TEXT, title TEXT,
    added REAL, baseline REAL, ok REAL, cursor, waiting INTEGER, activity REAL, facts TEXT,
    until REAL, note TEXT, checked REAL, error TEXT, strikes INTEGER DEFAULT 0,
    next_due REAL DEFAULT 0, bark REAL DEFAULT 0, ended REAL);
CREATE TABLE IF NOT EXISTS bindings(
    subject TEXT, session TEXT, prompted REAL, seen INTEGER DEFAULT 0, PRIMARY KEY(subject, session));
CREATE TABLE IF NOT EXISTS subs(
    key TEXT PRIMARY KEY, added REAL, cursor, ok REAL, checked REAL, error TEXT,
    strikes INTEGER DEFAULT 0, next_due REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(local TEXT PRIMARY KEY, ahp TEXT, chat TEXT);
CREATE TABLE IF NOT EXISTS meta(name TEXT PRIMARY KEY, value TEXT);
"""


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(os.environ.get("INBOUND_STATE") or Path(base) / "inbound")


def connect(timeout=15):
    path = state_dir() / "inbound.sqlite3"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=timeout)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db
