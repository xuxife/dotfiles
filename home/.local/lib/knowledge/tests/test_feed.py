"""Notification parsers and feed cursor semantics; offline, synthetic data."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feed
import intake
import notices
sys.path.pop(0)


NOW = 1800000000


class ClassifyTest(unittest.TestCase):
    def test_subject_shapes(self):
        cases = [
            ("becim@microsoft.com", "RE: [PPE] Sev 25: ID 930898184: Synthetic title",
             "icm", {"incident": "930898184", "sev": "2.5", "env": "PPE", "is_update": True,
                     "is_transfer": False, "title": "Synthetic title"}),
            ("BECIM@microsoft.com", "Incident transfer: [PROD] Sev 3: ID 123456: T",
             "icm", {"incident": "123456", "sev": "3", "env": "PROD", "is_update": False,
                     "is_transfer": True, "title": "T"}),
            ("gautosa1@microsoft.com", "Ticket ID: 1234567 x", "icm", {"incident": "1234567"}),
            ("azuredevops@microsoft.com", "PR - fix: a - b... - aks-rp 18445753 (Some One)",
             "ado", {"type": "pr", "pr": "18445753", "repo": "aks-rp", "author": "Some One",
                     "title": "fix: a - b..."}),
            ("azuredevops@microsoft.com",
             "[Build failed] deployer (infra build) - aks-rp:master - Project - b80e2dc9",
             "ado", {"type": "build", "result": "failed", "pipeline": "deployer (infra build)",
                     "repo": "aks-rp", "branch": "master"}),
            ("azuredevops@microsoft.com", "[Production Readiness check pending] x",
             "ado", {"type": "check", "state": "Production Readiness check pending"}),
            ("apprsvc@microsoft.com", "Approval Service Request Pending - [Managed SDP] Thing",
             "approval", {"state": "pending", "name": "[Managed SDP] Thing"}),
            ("azure-noreply@microsoft.com",
             "Rollout Progress Notification for: toggles, Prod, microsoft.aks.toggles, C:\\a",
             "ev2", {"type": "rollout", "service": "toggles", "env": "Prod",
                     "serviceGroup": "microsoft.aks.toggles"}),
            ("azure-noreply@microsoft.com", "Stage Promotion Notification",
             "ev2", {"type": "stage", "stage": None}),
            ("azure-noreply@microsoft.com", 'Certificate "x" was renewed', "other", {}),
            ("MSSecurity-noreply@microsoft.com", "Alert", "security", {}),
            ("someone@microsoft.com", "Re: hello", "human", {}),
            ("safefly-notification@microsoft.com", "Safefly #1.5 - Svc has been approved",
             "approval", {"safefly": "1.5", "name": "Svc", "state": "approved"}),
            ("spacesa@microsoft.com", "x", "other", {}),
            ("prodcatd@microsoft.com", "x", "other", {}),
            ("icmcal04@microsoft.com", "x", "icm", {}),
            ("noreply@engage.mail.microsoft", "Digest", "other", {}),
            ("", "", "other", {}),
        ]
        for sender, subject, kind, fields in cases:
            with self.subTest(subject=subject):
                self.assertEqual(notices.classify(sender, subject), (kind, fields))


def mail(ref, seconds, sender="becim@microsoft.com",
         subject="[PROD] Sev 3: ID 1234567: T"):
    return ("mail", "", "", "C" * 32, ref * 32, NOW + seconds, sender, subject)


class CursorTest(unittest.TestCase):
    def setUp(self):
        self.db = intake.connect()
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute("INSERT INTO progress VALUES ('mail', 0, ?, 'ok')", (NOW,))
            intake.notify(self.db, NOW, [mail("A", -30), mail("B", -20, "apprsvc@microsoft.com",
                                                             "Approval Service Request Pending - X")])
            # A late-indexed message arrives with an older time but a newer cursor.
            intake.notify(self.db, NOW, [mail("A", -30), mail("C", -500),
                                         ("teams", "", "19:x@thread.v2", "r", "9", NOW - 5, "", None)])

    def test_resume_by_cursor_sees_late_rows_once(self):
        first = feed.read(self.db, NOW, limit=2, after=0)
        self.assertEqual([x["message_id"][0] for x in first["items"]], ["A", "B"])
        rest = feed.read(self.db, NOW, after=first["next_cursor"])
        self.assertEqual([(x["kind"], x["message_id"][0]) for x in rest["items"]],
                         [("icm", "C"), ("mention", "9")])
        empty = feed.read(self.db, NOW, after=rest["next_cursor"])
        self.assertEqual((empty["items"], empty["next_cursor"]), ([], rest["next_cursor"]))

    def test_kind_since_and_newest(self):
        icm = feed.read(self.db, NOW, kind="icm", after=0)
        self.assertEqual([x["fields"]["incident"] for x in icm["items"]], ["1234567"] * 2)
        self.assertEqual(icm["next_cursor"], feed.status(self.db, NOW)["cursor"])
        recent = feed.read(self.db, NOW, start=NOW - 100)
        self.assertEqual([x["message_id"][0] for x in recent["items"]], ["A", "B", "9"])
        newest = feed.read(self.db, NOW, limit=1)
        self.assertEqual(newest["items"][0]["kind"], "mention")

    def test_stale_is_reported_not_hidden(self):
        result = feed.read(self.db, NOW + feed.FRESH + 1)
        self.assertEqual(result["stale"], ["mail", "teams-mentions"])
        self.assertEqual(feed.read(self.db, NOW)["stale"], ["teams-mentions"])

    def test_refresh_skips_fresh_and_backs_off_after_throttle(self):
        with self.db:
            self.db.execute("INSERT INTO progress VALUES ('teams-mentions', 0, ?, 'ok')", (NOW,))
        calls = []
        self.assertEqual(feed.refresh(self.db, NOW + 10, calls.append, 120), {"skipped": "fresh"})

        def throttled(*args):
            raise intake.Degraded("throttled")

        registry = '{"me": {"displayNames": ["Reader"]}}'
        with patch.object(intake.time, "sleep"), patch.object(intake.time, "time", return_value=NOW + 200), \
                patch.object(intake, "REGISTRY") as path:
            path.read_text.return_value = registry
            report = feed.refresh(self.db, NOW + 200, throttled, 120)
        self.assertEqual(report["health"], {"mail": "throttled", "teams-mentions": "throttled"})
        self.assertEqual(feed.refresh(self.db, NOW + 300, calls.append, 120)["skipped"], "backoff")
        self.assertFalse(calls)


if __name__ == "__main__":
    unittest.main()
