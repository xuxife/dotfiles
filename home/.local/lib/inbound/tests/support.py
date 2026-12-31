"""Shared fixtures for the inbound tests. Everything here is synthetic: no real names, ids or text."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(LIB))
from inbound import core, engine, legacy, store
from inbound.core import Batch, Event

T = 1800000000
TEAM = "e121dbfd-0ec1-40ea-8af5-26075f6a731b"
SPACE = "19:813211c8a8f74e1c922c4fa932435933@thread.skype"
LINK = (f"https://teams.microsoft.com/l/message/{SPACE}/1797960206040?tenantId=t&groupId={TEAM}"
        "&parentMessageId=1797960206040")
KEY = f"teams:{SPACE}:1797960206040"
WHO = ({"reader"}, {"reader"})


def teams_ref():
    from inbound.adapters import _teams
    return _teams.parse(LINK)


def ev(id, author, at, mention=False, key=KEY):
    return Event(id=id, subject=key, at=at, actor=author, mine=author == "Reader",
                 kind="mention" if mention else "message", attention="direct" if mention else "normal",
                 text=f"text {id}")


def mail_row(n, conversation, at, sender, subject):
    return {"id": f"AAMkAGI2THVSAAA{n:06d}=", "conversationId": conversation, "receivedDateTime": core.utc(at),
            "from": {"emailAddress": {"address": sender}}, "subject": subject}


def mail_page(rows, args):
    """What the Graph `mail` server answers for a SearchMessagesQueryParameters call over these rows."""
    lo, hi = (core.epoch(x) for x in re.search(r"ge (\S+) and receivedDateTime lt (\S+) and", args["queryParameters"]).groups())
    keep = [r for r in rows if lo <= core.epoch(r["receivedDateTime"]) < hi]
    return {"rawResponse": json.dumps({"value": keep}), "nextLink": None, "hasMoreResults": False}


def fake(name, read=None, lane="teams", cadence=300, **extra):
    """An adapter module as a namespace; read(ref, ctx) -> Batch."""
    module = SimpleNamespace(NAME=name, LANE=lane, CADENCE=cadence, LABEL=extra.pop("LABEL", "Teams 帖子"), **extra)
    if read:
        module.read = read
    return module


class StateCase(unittest.TestCase):
    """A temp store, a fake Teams thread adapter whose events the test controls, and no real session logs."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        env = {"INBOUND_STATE": self.dir.name, "COPILOT_HOME": self.dir.name, "INBOUND_BARK": "off"}
        self.enterContext(patch.dict(os.environ, env))
        self.enterContext(patch.object(legacy.borrow("sources"), "host_map", return_value=None))
        # A test that calls core.load() must not leave the real feeds or a board write behind.
        self.enterContext(patch.object(core, "FEEDS", []))
        self.enterContext(patch.object(core, "CADENCE", {}))
        self.upserts = []
        self.enterContext(patch.object(engine, "upsert", lambda card, mode="upsert": self.upserts.append((mode, card)) or {"prev": None}))
        self.seen = []
        self.adapter = fake("teams-thread", lambda ref, ctx: Batch(list(self.seen), cursor=len(self.seen) or None))
        self.enterContext(patch.dict(core.ADAPTERS, {"teams-thread": self.adapter}, clear=True))
        self.db = store.connect()
        self.addCleanup(self.db.close)
        self.addCleanup(self.dir.cleanup)

    def row(self, key=KEY):
        return dict(self.db.execute("SELECT * FROM subjects WHERE key=?", (key,)).fetchone())

    def watch(self, key=KEY, session="s1", **kw):
        ref = {**teams_ref(), "key": key}
        engine.add(self.db, "teams-thread", ref, session, **kw)

    def tick(self, now, *events):
        self.seen += events
        return engine.tick(now=now, who=WHO)["checked"].get(KEY)
