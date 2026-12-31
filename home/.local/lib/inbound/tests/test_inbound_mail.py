"""The mail feed: classification parity with the notification feed's notices.py, what a message becomes in
the log, late-indexed mail, the 14-day prune, and a sub's backoff. Synthetic senders, subjects and ids only."""
from contextlib import closing
import json
import unittest
from unittest.mock import patch

from support import T, WHO, StateCase, core, engine, mail_page, mail_row
from inbound import graph, legacy, notices, readapi
from inbound.adapters import mail
from inbound.core import Unknown

old_notices = legacy.borrow("notices")
CONV = "AAQkADAwATM0MDAAMS1hZmE="

CASES = [
    ("becim@microsoft.com", "RE: [PPE] Sev 25: ID 930898184: Synthetic title", "icm"),
    ("BECIM@microsoft.com", "Incident transfer: [PROD] Sev 3: ID 123456: T", "icm"),
    ("gautosa1@microsoft.com", "Ticket ID: 1234567 x", "icm"),
    ("azuredevops@microsoft.com", "PR - fix: a - b... - aks-rp 18445753 (Some One)", "ado"),
    ("azuredevops@microsoft.com", "[Build failed] deployer (infra build) - aks-rp:master - Project - b80e2dc9", "ado"),
    ("azuredevops@microsoft.com", "[Production Readiness check pending] x", "ado"),
    ("apprsvc@microsoft.com", "Approval Service Request Pending - [Managed SDP] Thing", "approval"),
    ("safefly-notification@microsoft.com", "Safefly #1.5 - Svc has been approved", "approval"),
    ("azure-noreply@microsoft.com", "Rollout Progress Notification for: toggles, Prod, microsoft.aks.toggles, C:\\a", "ev2"),
    ("azure-noreply@microsoft.com", "Stage Promotion Notification", "ev2"),
    ("azure-noreply@microsoft.com", 'Certificate "x" was renewed', "other"),
    ("MSSecurity-noreply@microsoft.com", "Alert", "security"),
    ("someone@microsoft.com", "Re: hello", "human"),
    ("spacesa@microsoft.com", "x", "other"),
    ("noreply@engage.mail.microsoft", "Digest", "other"),
    ("", "", "other"),
]


class ClassifyTest(unittest.TestCase):
    def test_every_kind_matches_the_old_classifier(self):
        for sender, subject, kind in CASES:
            with self.subTest(subject=subject):
                self.assertEqual(notices.classify(sender, subject), old_notices.classify(sender, subject))
                self.assertEqual(notices.classify(sender, subject)[0], kind)
        self.assertEqual({kind for *_, kind in CASES}, set(notices.KINDS) - {"mention"})
        self.assertEqual(notices.KINDS, old_notices.KINDS)


class MailFeed(StateCase):
    def setUp(self):
        super().setUp()
        core.ADAPTERS["mail"] = mail
        core.FEEDS[:] = ["mail"]
        self.mailbox, self.fail = [], None
        self.enterContext(patch.object(graph, "amcp", self.amcp))

    def amcp(self, server, tool, args):
        if self.fail:
            raise Unknown(self.fail)
        return mail_page(self.mailbox, args)

    def deliver(self, n, at, sender="becim@microsoft.com", subject="[PROD] Sev 3: ID 1234567: T", conversation=CONV):
        self.mailbox.append(mail_row(n, conversation, at, sender, subject))

    def run_tick(self, now):
        return engine.tick(now=now, who=WHO)["checked"].get("feed:mail")

    def rows(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM events WHERE cls IS NOT NULL ORDER BY seq")]

    def test_a_message_becomes_a_classified_event_on_its_conversation(self):
        self.deliver(1, T - 30)
        self.deliver(2, T - 20, "reader@example.test", "Re: hello")
        self.deliver(3, T - 10, "apprsvc@microsoft.com", "Approval Service Request Pending - X")
        self.assertEqual(self.run_tick(T), "ok:3 events")
        first, second, third = self.rows()
        self.assertEqual((first["subject"], first["id"], first["cls"], first["actor"], first["mine"]),
                         (f"mail:{CONV}", "AAMkAGI2THVSAAA000001=", "icm", "becim@microsoft.com", 0))
        self.assertEqual(json.loads(first["facts"]), {"class": "icm", "incident": "1234567", "sev": "3", "env": "PROD",
                                                       "is_update": False, "is_transfer": False, "title": "T"})
        self.assertEqual((second["cls"], second["mine"], second["attention"]), ("other", 1, "normal"))
        self.assertEqual((third["cls"], json.loads(third["facts"])["state"]), ("approval", "pending"))
        # A feed only logs: no subject or card appears for a conversation nobody watches.
        self.assertEqual(self.db.execute("SELECT count(*) FROM subjects").fetchone()[0], 0)
        self.assertEqual(self.upserts, [])

    def test_late_indexed_mail_is_delivered_once_after_the_ones_before_it(self):
        self.deliver(1, T - 30)
        self.run_tick(T)
        # Indexed after the first run, but received before the checkpoint: the overlap still finds it.
        self.deliver(2, T - 500)
        self.deliver(3, T + 100)
        self.run_tick(T + 300)
        self.run_tick(T + 600)
        rows = self.rows()
        self.assertEqual([r["id"][-7:] for r in rows], ["000001=", "000002=", "000003="])
        self.assertEqual([r["at"] for r in rows], [T - 30, T - 500, T + 100])  # arrival order, not time order
        self.assertEqual(self.db.execute("SELECT count(*) FROM events").fetchone()[0], 3)
        with closing(readapi.reader()) as db:
            self.assertEqual(readapi.read(db, T + 700, after=rows[0]["seq"])["items"][0]["time"], core.utc(T - 500))

    def test_the_cursor_walks_a_long_gap_in_windows(self):
        self.run_tick(T)
        self.deliver(1, T + 100)
        self.deliver(2, T + 3 * 3600)
        report = engine.tick(now=T + 5 * 3600, who=WHO)["checked"]["feed:mail"]
        self.assertEqual(report, "ok:1 events+more")  # SPAN is two hours: the rest is due at once
        self.assertEqual(engine.tick(now=T + 5 * 3600, who=WHO)["checked"]["feed:mail"], "ok:1 events+more")
        self.assertEqual(engine.tick(now=T + 5 * 3600, who=WHO)["checked"]["feed:mail"], "ok:0 events")
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(json.loads(self.db.execute("SELECT cursor FROM subs").fetchone()[0]), {"through": T + 5 * 3600})

    def test_prune_drops_feed_rows_after_14_days_like_the_feed(self):
        self.deliver(1, T - 30)
        self.run_tick(T)
        self.assertEqual(engine.prune(self.db, T + 14 * 86400 - 31), [])
        self.assertEqual(len(self.rows()), 1)
        engine.prune(self.db, T + 14 * 86400)
        self.assertEqual(self.rows(), [])

    def test_a_throttle_backs_the_sub_and_its_lane_off_for_five_minutes(self):
        self.fail = "throttled"
        self.assertEqual(self.run_tick(T), "unknown:throttled")
        sub = dict(self.db.execute("SELECT * FROM subs").fetchone())
        self.assertEqual((sub["error"], sub["strikes"], sub["next_due"]), ("throttled", 1, T + 300))
        self.assertEqual(json.loads(self.db.execute("SELECT value FROM meta WHERE name='lane:mail'").fetchone()[0])["until"], T + 300)
        self.assertIsNone(self.run_tick(T + 100))  # not due, not read
        self.fail = None
        self.deliver(1, T + 200)
        self.assertEqual(self.run_tick(T + 301), "ok:1 events")
        sub = dict(self.db.execute("SELECT * FROM subs").fetchone())
        self.assertEqual((sub["error"], sub["strikes"]), (None, 0))

    def test_an_empty_or_malformed_page_is_not_quiet(self):
        self.fail = "malformed"
        self.assertEqual(self.run_tick(T), "unknown:malformed")
        self.assertEqual(self.db.execute("SELECT error FROM subs").fetchone()[0], "malformed")

    def test_my_own_aliases_mark_my_mail(self):
        self.deliver(1, T - 5, "Reader@Example.test", "Re: x")
        self.run_tick(T)
        self.assertEqual([(r["actor"], r["mine"]) for r in self.rows()], [("reader@example.test", 1)])

    def test_claim_only_takes_mail_conversation_refs(self):
        self.assertEqual(mail.claim(f"see mail:{CONV}, not mail:short"),
                         [{"key": f"mail:{CONV}", "root": CONV, "url": ""}])


if __name__ == "__main__":
    unittest.main()
