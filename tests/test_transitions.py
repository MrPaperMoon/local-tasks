"""A transition preview describes the current caller. It never grants permission."""
from pathlib import Path
import tempfile
import unittest

from local_tasks import Catalog, TrackerError


class TransitionsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.catalog = Catalog(Path(temp.name))
        self.catalog.create("APP", "Agent tools")
        self.db = self.catalog.open("APP", "operator")

    def check(self, key, actor, *expected):
        ctx = self.db.get_context(key, actor=actor)
        self.assertEqual(set(ctx["allowed_actions"]), set(expected))
        self.assertEqual(set(ctx["unavailable_actions"]),
                         {"claim", "release", "handoff", "review", "done", "reopen"} - set(expected))
        return ctx

    def fails_as_previewed(self, ctx, action, operation, *args, **kwargs):
        before = self.db.workspace()["cursor"]
        with self.assertRaises(TrackerError) as error:
            operation(*args, **kwargs)
        self.assertEqual(ctx["unavailable_actions"][action], error.exception.as_dict())
        self.assertEqual(self.db.workspace()["cursor"], before)

    def test_reservation_precedes_blockers_and_directed_review_is_active(self):
        parent = self.db.create_task("APP", "Check output")["key"]
        child = self.db.create_task("APP", "Review", assignee="qa", depends_on=[parent])["key"]
        owner = self.check(child, "qa", "release")
        stranger = self.check(child, "other")
        self.assertEqual(owner["unavailable_actions"]["claim"]["blocked_by"], [parent])
        self.assertEqual(stranger["unavailable_actions"]["claim"]["code"], "conflict")
        self.fails_as_previewed(owner, "claim", self.db.claim_task, key=child, actor="qa")
        self.fails_as_previewed(stranger, "claim", self.db.claim_task, key=child, actor="other")
        self.fails_as_previewed(stranger, "release", self.db.release_task, child, 1, "Stop", actor="other")
        self.db.claim_task(key=parent, actor="worker")
        self.db.report_task(parent, 2, "Ready", "Checked", outcome="review", to_agent="qa",
                            next_step="Verify", actor="worker")
        self.check(parent, "qa", "release", "done", "review", "handoff")
        self.check(parent, "worker")
        self.check(child, "qa", "release")
        self.db.report_task(parent, 3, "OK", "Verified", actor="qa")
        self.check(child, "qa", "claim", "release")
        self.check(parent, "anyone", "reopen")

    def test_required_fields_follow_actual_transitions(self):
        key = self.db.create_task("APP", "Transfer")["key"]
        fresh = self.check(key, "worker", "claim")
        self.assertEqual(fresh["allowed_actions"]["claim"], {"tool": "claim_task", "required": ["key"]})
        self.assertIn("Claim", fresh["unavailable_actions"]["done"]["message"])
        active = self.db.claim_task(key=key, actor="worker")
        self.assertEqual(active["allowed_actions"], self.db.get_context(key, actor="worker")["allowed_actions"])
        common = ["key", "version", "summary", "verification"]
        for outcome, extra in (("done", []), ("review", ["outcome", "next_step"]),
                               ("handoff", ["outcome", "next_step", "to_agent"])):
            spec = active["allowed_actions"][outcome]
            self.assertEqual((spec["tool"], spec["outcome"]), ("report_task", outcome))
            self.assertEqual(spec["required"], common + extra)
            for field in ["summary", "verification", *extra]:
                args = {name: "test" for name in spec["required"]}
                args.update(key=key, version=active["version"], outcome=outcome, actor="worker")
                args[field] = " "
                with self.subTest(outcome=outcome, field=field), self.assertRaises(TrackerError):
                    self.db.report_task(**args)
        self.assertEqual(active["allowed_actions"]["release"]["required"], ["key", "version", "reason"])
        self.assertEqual(active["cursor"], self.db.workspace()["cursor"])
        handoff = self.db.report_task(key, 2, "Ready", "Passed", actor="worker", outcome="handoff",
                                      to_agent="tester", next_step="Recheck")
        self.assertEqual(handoff["allowed_actions"], {})
        self.check(key, "tester", "claim", "release")
        self.check(key, "worker")
        self.db.claim_task(key=key, actor="tester")
        with self.assertRaises(TrackerError) as error:
            self.db.report_task(key, 2, "Stale", "Stale", actor="worker")
        self.assertEqual(error.exception.code, "conflict")
        self.assertEqual(self.db.get_context(key)["assignee"], "tester")

    def test_protected_reopen_even_while_handoff_is_pending(self):
        a = self.db.create_task("APP", "Input")["key"]
        b = self.db.create_task("APP", "Output", depends_on=[a])["key"]
        self.db.claim_task(key=a)
        result = self.db.report_task(a, 2, "Done", "Checked")
        self.assertEqual(result["allowed_actions"]["reopen"]["required"], ["key", "version", "reason"])
        self.db.claim_task(key=b)
        self.db.report_task(b, 2, "Hand off", "Checked", outcome="handoff", to_agent="qa", next_step="Verify")
        locked = self.check(a, "qa")
        self.assertEqual(locked["unavailable_actions"]["reopen"]["dependents"], [b])
        self.fails_as_previewed(locked, "reopen", self.db.reopen_task, a, 3, "Changed", actor="qa")
        self.db.release_task(b, 3, "Declined", actor="qa")
        self.check(a, "qa", "reopen")
        self.db.reopen_task(a, 3, "Changed", actor="qa")
        self.check(a, "qa", "claim")

    def test_archived_task_and_archived_project(self):
        key = self.db.create_task("APP", "Work")["key"]
        self.db.update_task(key, 1, archived=True)
        archived = self.check(key, "operator")
        self.fails_as_previewed(archived, "claim", self.db.claim_task, key=key)
        self.fails_as_previewed(archived, "done", self.db.report_task, key, 2, "Done", "OK")
        self.db.update_task(key, 2, archived=False)
        self.db.claim_task(key=key)
        self.db.update_project("APP", 1, archived=True)
        project = self.check(key, "operator")
        self.fails_as_previewed(project, "release", self.db.release_task, key, 4, "Return")
        self.fails_as_previewed(project, "review", self.db.report_task, key, 4, "Ready", "OK",
                                outcome="review", next_step="Test")
        self.db.update_project("APP", 2, archived=False)
        self.check(key, "operator", "release", "done", "review", "handoff")
