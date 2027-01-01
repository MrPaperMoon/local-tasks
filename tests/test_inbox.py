"""The inbox is a recipient-specific projection of the immutable project log."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_tasks import Catalog, TrackerError


class InboxTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.catalog = Catalog(Path(temp.name))
        self.catalog.create("APP", "App")
        self.db = self.catalog.open("APP", "writer")

    def task(self, *dependencies, **kwargs):
        return self.db.create_task("APP", "Task", depends_on=list(dependencies), **kwargs)["key"]

    def notices(self, actor, **kwargs):
        return self.db.list_notifications(actor=actor, **kwargs)["notifications"]

    def test_last_blocker_only_and_no_retroactive_reassignment(self):
        a, b = self.task(), self.task()
        child = self.task(a, b, assignee="qa")
        self.db.claim_task(key=a)
        self.db.claim_task(key=b)
        self.db.report_task(a, 2, "Result", "Checked")
        self.db.report_task(b, 2, "Review", "Tested", outcome="review", next_step="Verify")
        self.assertEqual(self.notices("qa"), [])
        self.db.report_task(b, 3, "Result", "Checked")
        notice, = self.notices("qa")
        self.assertEqual((notice["kind"], notice["key"], notice["requires"]), ("ready", child, b))
        self.assertEqual((notice["actor"], notice["recipient"]), ("writer", "qa"))
        self.assertEqual(self.notices("other"), [])
        self.db.reopen_task(a, 3, "Missing evidence")
        self.assertNotIn("claim", self.db.get_context(child, actor="qa")["allowed_actions"])
        self.db.release_task(child, 1, "Available to all", actor="qa")
        self.assertEqual(self.notices("qa", kind="ready"), [notice])
        self.db.claim_task(key=a)
        self.db.report_task(a, 5, "Fixed", "Retested")
        shared, = self.notices("other", kind="ready")
        self.assertEqual((shared["recipient"], shared["key"]), ("", child))
        self.assertGreater(shared["id"], notice["id"])
        self.db.claim_task(key=child, actor="other")
        self.assertEqual(self.notices("qa", kind="ready"), [notice, shared])
        with self.assertRaises(TrackerError) as err:
            self.db.claim_task(key=child, actor="qa")
        self.assertEqual(err.exception.code, "conflict")

    def test_remove_only_the_final_blocker(self):
        a, b, done = self.task(), self.task(), self.task()
        self.db.claim_task(key=done)
        self.db.report_task(done, 2, "Done", "Checked")
        child = self.task(a, b, done, parent=a, related_to=[a], assignee="qa")
        self.db.set_relation(child, a, "related_to", 1, action="remove", actor="qa")
        self.db.set_dependency(child, a, 2, action="remove", actor="qa")
        self.assertEqual(self.notices("qa"), [])
        self.db.set_dependency(child, b, 3, action="remove", actor="qa", reason="Independent")
        self.db.set_dependency(child, done, 4, action="remove", actor="qa")
        self.db.set_relation(child, a, "parent", 5, action="remove", actor="qa")
        item, = self.notices("qa")
        self.assertEqual((item["event"], item["kind"]), ("dependency_removed", "ready"))
        self.assertEqual((item["requires"], item["reason"], item["version"]), (b, "Independent", 4))
        self.assertEqual(self.notices("writer"), [])

    def test_handoff_review_returns_and_restart(self):
        key = self.task()
        self.db.claim_task()
        self.db.report_task(key, 2, "Ready", "Unit tests", outcome="handoff",
                            to_agent="second", next_step="Run checks")
        self.db.claim_task(key=key, actor="second")
        self.db.report_task(key, 4, "Done", "Checks", outcome="review", next_step="Review", actor="second",
                            to_agent="reviewer")
        self.db.release_task(key, 5, "Worker stopped", actor="operator", recover=True)
        self.db.claim_task(key=key, actor="last")
        self.db.report_task(key, 7, "Done", "Verified", actor="last")
        self.db.reopen_task(key, 8, "Changed requirements", actor="planner")
        self.db.claim_task(key=key, actor="another")
        self.db.release_task(key, 10, "Reassigned", actor="another")
        self.db = self.catalog.open("APP", "second")
        handoff, = self.db.list_notifications()["notifications"]
        self.assertEqual((handoff["kind"], handoff["next_step"]), ("handoff", "Run checks"))
        reviewed, returned = self.notices("reviewer")
        self.assertEqual((reviewed["kind"], reviewed["actor"]), ("review", "second"))
        self.assertEqual((returned["kind"], returned["actor"], returned["reason"]),
                         ("returned", "operator", "Worker stopped"))
        self.assertEqual(self.notices("last")[0]["event"], "task_reopened")
        self.assertEqual(self.notices("another")[0]["event"], "task_released")
        self.assertEqual(self.notices("writer"), [])
        self.assertEqual(self.notices("operator"), [])
        self.catalog.create("LIB", "Another project")
        self.assertEqual(self.catalog.open("LIB", "reviewer").list_notifications()["notifications"], [])

    def test_advance_across_empty_pages_and_replay_without_side_effects(self):
        key = self.task()
        self.db.claim_task()
        start = self.db.workspace()["cursor"]
        for i in range(101):
            self.db.add_comment(key, f"Comment {i}")
        self.db.report_task(key, 2, "Ready", "Checked", outcome="review", next_step="Self review")
        cursor = self.db.workspace()["cursor"]
        first = self.db.list_notifications(after=start)
        second = self.db.list_notifications(after=first["next_after"])
        for page in (first, second):
            self.assertEqual(page["notifications"], [])
            self.assertTrue(page["has_more"])
        self.assertEqual(second["next_after"], start + 100)
        last = self.db.list_notifications(after=second["next_after"])
        self.assertFalse(last["has_more"])
        self.assertEqual(last["next_after"], cursor)
        self.assertEqual(last["notifications"][0]["recipient"], "writer")
        self.assertEqual(last, self.db.list_notifications(after=second["next_after"]))
        empty = self.db.list_notifications(after=cursor)
        self.assertEqual((empty["notifications"], empty["next_after"], empty["has_more"]), ([], cursor, False))
        filtered = self.db.list_notifications(after=start, limit=200, kind="handoff")
        self.assertEqual((filtered["notifications"], filtered["next_after"]), ([], cursor))
        self.assertEqual(self.db.workspace()["cursor"], cursor)
        for invalid in ({"after": -1}, {"after": True}, {"limit": 0}, {"limit": 201}, {"kind": "unknown"}):
            with self.subTest(params=invalid), self.assertRaises(TrackerError):
                self.db.list_notifications(**invalid)

    def test_failed_fanout_never_delivers_partial_updates(self):
        key = self.task()
        self.task(key)
        last = self.task(key)
        self.db.claim_task(key=key)
        before = self.db.workspace()["cursor"]
        record_event = self.db._event

        def fail(db, project, task, *args):
            if task == last:
                raise RuntimeError("Interrupted")
            return record_event(db, project, task, *args)

        with patch.object(self.db, "_event", side_effect=fail), self.assertRaises(RuntimeError):
            self.db.report_task(key, 2, "Ready", "Checked")
        self.assertEqual(self.notices("qa"), [])
        self.assertEqual(self.db.workspace()["cursor"], before)
        self.assertEqual(self.db.get_context(key)["status"], "in_progress")
        self.db.report_task(key, 2, "Ready", "Checked")
        self.assertEqual(len(self.notices("qa")), 2)
