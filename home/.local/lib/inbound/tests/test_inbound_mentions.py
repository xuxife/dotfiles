"""Teams @-mention feed: what counts as a mention, and the property it exists for: a slow backfill advances
its cursor every tick and never starves the other Teams subjects. Synthetic names and ids only."""
import json
import re
import unittest
from unittest.mock import patch

from support import KEY, SPACE, T, TEAM, WHO, StateCase, core, engine
from inbound import graph
from inbound.adapters import teams_mentions
from inbound.core import Unknown

DM = "19:a1_b2@unq.gbl.spaces"
ROOT = "1797960206040"
SEARCH = "SearchTeamMessagesQueryParameters"


def message(id, at, author="Ann", tag=None):
    body = f'<p><at id="0">{tag}</at> hello</p>' if tag else "<p>hello</p>"
    return {"id": str(id), "createdDateTime": core.utc(at), "from": {"user": {"displayName": author}},
            "body": {"content": body}}


class World:
    """A fake Graph `teams` server: search, chats, a channel's roots and replies. Every call costs `cost`
    seconds of a fake monotonic clock, which is what a feed's time slice is measured in."""

    def __init__(self):
        self.chat, self.channel_roots, self.replies, self.hits = {}, [], {}, []
        self.fail, self.calls, self.clock, self.cost = {}, [], 1000.0, {}

    def hit(self, space, id, at, team=None):
        row = {"chatId": space, "id": str(id), "createdDateTime": core.utc(at)}
        if team:
            row["channelIdentity"] = {"channelId": space, "teamId": team}
        self.hits.append(row)

    def __call__(self, server, tool, args):
        self.calls.append(tool)
        self.clock += self.cost.get(tool, 1)
        if tool in self.fail:
            raise Unknown(self.fail[tool])
        if tool == SEARCH:
            lo, hi = (core.epoch(x) for x in re.search(r"sent>=(\S+) AND sent<(\S+)", args["queryString"]).groups())
            rows = [r for r in self.hits if lo <= core.epoch(r["createdDateTime"]) < hi] if not args["from"] else []
            container = {"moreResultsAvailable": False, "total": len(rows), "hits": [{"resource": r} for r in rows]}
            return {"rawResponse": json.dumps({"value": [{"hitsContainers": [container]}]})}
        if tool == "GetChatMessage":
            return self.chat[args["messageId"]]
        if tool == "ListChatMessages":
            return {"messages": sorted(self.chat.values(), key=lambda r: r["createdDateTime"], reverse=True), "hasMoreResults": False}
        if tool == "ListChannelMessages":
            return {"messages": self.channel_roots, "hasMoreResults": False}
        return {"replies": self.replies.get(args["messageId"], []), "hasMoreResults": False}


class Mentions(StateCase):
    def setUp(self):
        super().setUp()
        core.ADAPTERS["teams-mentions"] = teams_mentions
        core.FEEDS[:] = ["teams-mentions"]
        self.world = World()
        self.enterContext(patch.object(graph, "amcp", self.world))
        self.enterContext(patch("time.monotonic", lambda: self.world.clock))

    def run_tick(self, now):
        return engine.tick(now=now, who=WHO)

    def mentions(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM events WHERE cls='mention' ORDER BY seq")]

    def state(self):
        return json.loads(self.db.execute("SELECT cursor FROM subs WHERE key='teams-mentions'").fetchone()[0])

    def test_only_a_tag_of_me_from_someone_else_is_a_mention_and_only_ids_are_kept(self):
        w = self.world
        w.chat = {"101": message(101, T - 100, tag="Reader"), "102": message(102, T - 90),
                  "103": message(103, T - 80, author="Reader", tag="Reader"), "104": message(104, T - 70, tag="Someone Else")}
        for id, at in ((101, T - 100), (102, T - 90), (103, T - 80), (104, T - 70)):
            w.hit(DM, id, at)
        self.assertEqual(self.run_tick(T)["checked"]["feed:teams-mentions"], "ok:1 events")
        (event,) = self.mentions()
        self.assertEqual((event["subject"], event["id"], event["actor"], event["text"], event["attention"], event["mine"]),
                         (f"chat:{DM}", "101", "", "", "direct", 0))
        self.assertEqual(json.loads(event["facts"]), {"class": "mention"})
        self.assertEqual((self.state()["pending"], self.state()["lost"], self.state()["through"]), ([], 0, T))
        self.assertEqual(self.db.execute("SELECT count(*) FROM subjects").fetchone()[0], 0)

    def test_a_channel_reply_is_found_under_its_root_and_carries_the_team(self):
        w = self.world
        w.channel_roots = [message(ROOT, T - 500, "Ann")]
        w.replies[ROOT] = [message(7001, T - 100, tag="Reader")]
        w.hit(SPACE, 7001, T - 100, TEAM)
        self.run_tick(T)
        (event,) = self.mentions()
        self.assertEqual((event["subject"], event["id"]), (f"teams:{SPACE}:{ROOT}", "7001"))
        self.assertEqual(json.loads(event["facts"]), {"class": "mention", "team": TEAM})

    def test_a_slow_backfill_advances_every_tick_and_never_starves_a_thread_read(self):
        w = self.world
        roots = [f"1797960206{n:03d}" for n in range(8)]
        w.channel_roots = [message(r, T - 3000 + n, "Ann") for n, r in enumerate(roots)]
        w.replies[roots[-1]] = [message(7001, T - 100, tag="Reader")]
        w.hit(SPACE, 7001, T - 100, TEAM)
        w.cost["ListChannelMessageReplies"] = 20  # three of these fill the 45 s slice
        self.watch(now=T)
        self.db.execute("UPDATE subjects SET next_due=1 WHERE key=?", (KEY,))  # the feed goes first
        self.db.commit()
        through = []
        for n in range(3):
            report = self.run_tick(T + n * 10)
            if not n:
                self.assertIn(KEY, report["checked"])  # the thread was read in the same tick as the cut feed
            through.append(self.state()["through"])
            if n < 2:
                self.assertEqual(len(self.state()["scanned"][f"{TEAM}|{SPACE}"]), 3 * (n + 1))
                self.assertEqual(self.db.execute("SELECT next_due FROM subs").fetchone()[0], T + n * 10)  # due again at once
        self.assertEqual(through, [T, T + 10, T + 20])
        (event,) = self.mentions()
        self.assertEqual((event["subject"], event["id"]), (f"teams:{SPACE}:{roots[-1]}", "7001"))
        self.assertEqual((self.state()["pending"], self.state()["lost"]), ([], 0))

    def test_a_hit_that_cannot_be_found_is_counted_lost_not_retried_forever(self):
        w = self.world
        w.channel_roots = [message(ROOT, T + 50, "Ann")]  # newer than the hit: it cannot be the parent
        w.hit(SPACE, 7001, T - 100, TEAM)
        self.run_tick(T)
        self.assertEqual((self.mentions(), self.state()["pending"], self.state()["lost"]), ([], [], 1))

    def test_a_throttled_search_keeps_the_cursor_and_blocks_the_lane(self):
        self.watch(now=T)
        self.db.execute("UPDATE subjects SET next_due=1 WHERE key=?", (KEY,))
        self.db.commit()
        self.world.fail[SEARCH] = "throttled"
        report = self.run_tick(T)
        self.assertEqual((report["checked"]["feed:teams-mentions"], report["deferred"]), ("unknown:throttled", 1))
        sub = dict(self.db.execute("SELECT * FROM subs").fetchone())
        self.assertEqual((sub["error"], sub["strikes"], sub["next_due"]), ("throttled", 1, T + 300))
        self.assertEqual(self.run_tick(T + 100)["checked"], {})
        del self.world.fail[SEARCH]
        report = self.run_tick(T + 301)
        self.assertEqual(report["checked"]["feed:teams-mentions"], "ok:0 events")
        self.assertIn(KEY, report["checked"])  # the lane is open again for the thread

    def test_a_search_cut_by_the_time_slice_narrows_the_window_and_stays_due(self):
        self.world.fail[SEARCH] = "time-budget"
        self.run_tick(T)
        state = self.state()
        self.assertEqual((state["span"], state["through"]), (3600, T - 3600))
        self.assertEqual(tuple(self.db.execute("SELECT next_due, error FROM subs").fetchone()), (T, None))


if __name__ == "__main__":
    unittest.main()
