"""A create request can be retried after a lost response, restart or backup."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from local_tasks import Catalog, Tracker, TrackerError


class CreateRetryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.catalog = Catalog(self.root)
        self.catalog.create("APP", "Application")
        self.t = self.catalog.open("APP", "worker")

    def fails(self, code, title="Work", **fields):
        with self.assertRaises(TrackerError) as error:
            self.t.create_task("APP", title, **fields)
        self.assertEqual(error.exception.code, code, str(error.exception))

    def test_normalized_retry_returns_current_fields_without_touching_history(self):
        first = self.t.create_task("APP", "First")
        self.assertNotIn("replayed", first)
        self.t.create_task("APP", "Second")
        created = self.t.create_task(" app ", " Work ", description=" Verify ", request_id=" client:42 ",
                                     tags=[" Café ", "CAFÉ", "API"], depends_on=["app-2", "app-1"],
                                     parent=" app-1 ", related_to=["app-2", "app-1"])
        self.assertIs(created["replayed"], False)
        self.assertEqual(created["version"], 1)
        self.assertEqual(created["blocked_by"], ["APP-1", "APP-2"])
        self.t.update_task("APP-3", 1, title="Revised", priority="urgent")
        before = self.t.list_events()
        request = dict(description="Verify", tags=["Café", "API"], request_id="client:42",
                       depends_on=["APP-1", "APP-2"], parent="APP-1", related_to=["APP-1", "APP-2"])
        current = self.t.create_task("APP", "Work", **request)
        self.assertIs(current["replayed"], True)
        self.assertEqual((current["title"], current["version"], current["priority"]), ("Revised", 2, "urgent"))
        self.assertEqual(self.t.list_events(), before)
        self.assertEqual(self.t.create_task("APP", "Next")["key"], "APP-4")
        self.t.update_task("APP-3", 2, archived=True)
        self.t.update_project("APP", 1, archived=True)
        replay = self.t.create_task("APP", "Work", **request)
        self.assertTrue(replay["archived"] and replay["project_archived"] and replay["replayed"])
        self.fails("archived", request_id="new")

    def test_payload_conflicts_and_request_validation(self):
        for value in ("", "   ", "x\ny", 7, True, "x" * 129):
            with self.subTest(request_id=value):
                self.fails("invalid", request_id=value)
        self.t.create_task("APP", "Reference")
        token = "é" * 128
        original = self.t.create_task("APP", "Work", request_id=token)
        before = self.t.list_events()
        for change in ({"title": "Different"}, {"description": "Explanation"}, {"priority": "high"},
                       {"assignee": "owner"}, {"tags": ["test"]}, {"due": "2030-01-01"},
                       {"depends_on": ["APP-1"]}, {"parent": "APP-1"}, {"related_to": ["APP-1"]}):
            with self.subTest(change=change):
                self.fails("conflict", request_id=token, **change)
        repeat = self.t.create_task("APP", "Work", request_id=token, depends_on=[], related_to=[], tags=[])
        self.assertEqual(repeat, {**original, "replayed": True})
        self.assertEqual(self.t.list_events(), before)

    def test_actor_and_project_are_part_of_the_scope(self):
        self.catalog.create("DOC", "Documentation")
        other = self.catalog.open("DOC", "worker")
        self.t.create_task("APP", "Work", request_id="same")
        doc = other.create_task("DOC", "Docs", request_id="same")
        peer = self.t.create_task("APP", "Peer task", actor="peer", request_id="same")
        self.assertEqual((doc["key"], peer["key"]), ("DOC-1", "APP-2"))
        self.assertFalse(doc["replayed"] or peer["replayed"])
        fresh = self.catalog.open("APP", "peer")
        self.assertEqual(fresh.create_task("APP", "Peer task", request_id="same"), {**peer, "replayed": True})
        with self.assertRaises(TrackerError) as error:
            self.t.create_task("DOC", "Docs", request_id="same")
        self.assertEqual(error.exception.code, "not_found")

    def test_racing_creators_share_one_commit(self):
        self.t.create_task("APP", "Reference")
        workers = [self.catalog.open("APP", "worker") for _ in range(8)]
        cursor = self.t.workspace()["cursor"]

        def create(n):
            try:
                return workers[n].create_task("APP", "A" if n % 2 else "B", request_id="job",
                                              parent="APP-1", related_to=["APP-1"], depends_on=["APP-1"])
            except TrackerError as error:
                self.assertEqual(error.code, "conflict")

        with ThreadPoolExecutor(max_workers=len(workers)) as pool:
            accepted = [result for result in pool.map(create, range(len(workers))) if result]
        self.assertEqual(len(accepted), 4)
        self.assertEqual(sum(item["replayed"] for item in accepted), 3)
        self.assertEqual({item["key"] for item in accepted}, {"APP-2"})
        self.assertEqual(len({item["title"] for item in accepted}), 1)
        events = self.t.list_events(after=cursor)["events"]
        self.assertEqual([e["kind"] for e in events],
                         ["task_created", "dependency_added", "relation_added", "relation_added"])
        self.assertEqual(self.t.create_task("APP", "Next")["key"], "APP-3")

    def test_late_failure_rolls_back_request_task_links_and_events(self):
        self.t.create_task("APP", "Reference")
        before = self.t.list_events()
        real_event = self.t._event

        def fail_last(db, project, task, actor, kind, data, stamp):
            if kind == "relation_added" and data["relation"] == "related_to":
                raise RuntimeError("Write failed")
            return real_event(db, project, task, actor, kind, data, stamp)

        with patch.object(self.t, "_event", side_effect=fail_last):
            with self.assertRaises(RuntimeError):
                self.t.create_task("APP", "Work", request_id="job", parent="APP-1",
                                   related_to=["APP-1"], depends_on=["APP-1"])
        self.assertEqual(self.t.list_events(), before)
        self.assertEqual(self.t.board()["dependencies"], [])
        with self.t._db() as db:
            self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name IN "
                                        "('task_creations','task_relations')").fetchall())
        retry = self.t.create_task("APP", "Changed", request_id="job")
        self.assertEqual((retry["key"], retry["replayed"]), ("APP-2", False))
        self.fails("not_found", request_id="another", related_to=["APP-1", "APP-999"])
        self.assertEqual(self.t.create_task("APP", "Retry", request_id="another")["key"], "APP-3")

    def test_restart_and_backup_keep_original_request_and_live_task(self):
        self.t.create_task("APP", "Parent")
        args = dict(request_id="split", parent="APP-1", related_to=["APP-1"])
        self.t.create_task("APP", "Work", **args)
        self.t.claim_task(key="APP-2")
        self.t.add_comment("APP-2", "Started")
        dest = self.root / "copy.sqlite3"
        self.t.backup(dest)
        before = self.t.list_events()
        for fresh in (self.catalog.open("APP", "worker"), Tracker(dest, "worker", project="APP")):
            item = fresh.create_task("APP", "Work", **args)
            self.assertIs(item["replayed"], True)
            self.assertEqual((item["status"], item["version"], item["comments"]), ("in_progress", 2, 1))
            self.assertEqual(fresh.list_events(), before)
            context = fresh.get_context(item["key"])
            self.assertEqual(context["parent"]["key"], "APP-1")
            self.assertEqual(context["related_to"][0]["key"], "APP-1")
