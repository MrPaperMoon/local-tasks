from contextlib import closing
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from local_tasks import Tracker, TrackerError


class StoreTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.path = self.root / "Café projects" / "tasks.sqlite3"
        self.t = Tracker(self.path, actor="Zoë")
        self.t.create_project("WEB", "Website", directory=str(self.root))

    def test_project_boundaries(self):
        self.assertEqual(self.t.list_projects(str(self.root / "server/v1"))["matched_project"], "WEB")
        self.assertIsNone(self.t.list_projects(str(self.root)+"-copy")["matched_project"])
        with self.assertRaises(TrackerError):
            self.t.create_project("MOB", "Another project")
        with self.assertRaises(TrackerError):
            self.t.create_task("API", "New task")
        self.assertEqual(self.t.create_task("web", "New task")["key"], "WEB-1")
        self.assertEqual(Tracker(self.path).list_tasks()["total"], 1)

    def test_archive_is_reversible(self):
        self.t.create_task("web", "Keep the history")
        self.t.update_task("WEB-1", 1, archived=True)
        self.assertEqual(self.t.list_tasks()["total"], 0)
        self.assertEqual(self.t.list_tasks(archived=True)["total"], 1)
        with self.assertRaises(TrackerError):
            self.t.add_comment("WEB-1", "fail")
        self.assertEqual(self.t.create_task("web", "Second")["key"], "WEB-2")
        self.t.update_project("web", 1, archived=True)
        self.assertFalse(self.t.get_context("WEB-2")["ready"])
        self.assertTrue(self.t.get_context("WEB-2")["project_archived"])
        self.assertFalse(self.t.workspace()["ready"])
        self.assertEqual(self.t.list_tasks()["total"], 0)
        self.assertEqual(len(self.t.list_projects()["projects"]), 0)
        with self.assertRaises(TrackerError):
            self.t.create_task("web", "Invalid")
        with self.assertRaises(TrackerError):
            self.t.update_task("WEB-2", 1, priority="high")
        self.t.update_project("web", 2, archived=False)
        self.t.update_task("WEB-1", 2, archived=False)
        self.assertEqual(self.t.list_tasks()["total"], 2)

    def test_search_and_pagination(self):
        self.t.create_task("web", "Check the café", tags=["Résumé", "résumé"], description="Naïve search",
                           priority="high", assignee="André", due="2028-02-29")
        self.t.create_task("web", "Check search")
        for match in ({"query":"CaFÉ"}, {"query":"nAÏvE"}, {"tag":"RÉSUMÉ"}, {"assignee":"andré"},
                      {"priority":"high"}, {"assignee":""}, {"ready": True, "assignee": ""}, {"query":"Web-2"}):
            self.assertEqual(self.t.list_tasks(**match)["total"], 1)
        self.assertEqual(self.t.get_task("web-1")["tags"], ["Résumé"])
        page = self.t.list_tasks(limit=1)
        self.assertEqual(page["next_offset"], 1)
        self.assertIsNone(self.t.list_tasks(limit=1, offset=1)["next_offset"])
        self.assertEqual(self.t.list_tasks(query="%_'")["total"], 0)

    def test_invalid_values_are_not_written(self):
        for field, value in [("priority", "critical"), ("status", "lost"), ("tags", "tag"),
                             ("tags", ["tag,tag"]), ("assignee", "x\ny"), ("due", "2027-02-29")]:
            with self.assertRaises(TrackerError):
                self.t.create_task("WEB", "Invalid", **{field: value})
        for key in ["", "BAD-KEY", "1", "Café", "A"*13, "A\x00B"]:
            with self.assertRaises(TrackerError):
                self.t.create_project(key, "Name")
        task = self.t.create_task("web", "Valid")
        self.assertEqual(task["key"], "WEB-1")
        for field, value in [("created_by","x"), ("archived", 1), ("status", None), ("title", "")]:
            with self.assertRaises(TrackerError):
                self.t.update_task("WEB-1", 1, **{field: value})
        self.assertEqual(self.t.board()["revision"], 2)

    def test_changes_and_backup(self):
        self.t.create_task("web", "Compare responses")
        rev = self.t.board()["revision"]
        self.t.add_comment("web-1", "Start", actor="tester")
        self.t.update_task("WEB-1", 1, priority="high", actor="coder")
        self.t.update_task("WEB-1", 2, priority="high")
        with self.assertRaisesRegex(TrackerError, "newer version"):
            self.t.update_task("web-1", 1, title="Lost update")
        task = self.t.get_task("web-1")
        self.assertEqual([task["title"], task["comments"], task["version"]], ["Compare responses",1,2])
        self.assertEqual(task["history"][0]["data"]["changes"], {"priority":["normal","high"]})
        changes = self.t.list_events(after=rev)["events"]
        self.assertEqual([e["actor"] for e in changes], ["tester","coder"])
        self.assertEqual(self.t.list_events(before=changes[-1]["id"],limit=1)["events"], changes[:1])
        self.assertIsNone(self.t.board(str(rev+2)))
        backup = self.root / "résumé.sqlite3"
        self.t.backup(backup)
        restored = Tracker(backup)
        self.assertNotEqual(self.t.area_id, restored.area_id)
        self.assertEqual(restored.get_task("WEB-1"), task)
        self.assertEqual(os.stat(backup).st_mode & 0o077, 0)
        with self.assertRaises(TrackerError):
            self.t.backup(backup)

    def test_queue(self):
        for priority, assignee, due in [("urgent","other",""), ("normal","",""), ("high","",""),
                                       ("high","","2027-06-20"), ("high","","2027-06-18")]:
            self.t.create_task("web", "Test", priority=priority, assignee=assignee, due=due)
        for number in (5,4,3,2):
            self.assertEqual(self.t.claim_task(project="web")["number"], number)
        with self.assertRaises(TrackerError):
            self.t.claim_task(project="web")
        with self.assertRaises(TrackerError):
            self.t.claim_task(key="WEB-1")
        self.assertEqual(self.t.claim_task(key="WEB-1", actor="other")["status"], "in_progress")

    def test_concurrency(self):
        def race(fn, count=20):
            def run(n):
                worker = Tracker(self.path, actor=f"agent-{n}")
                try:
                    return fn(worker, n)
                except TrackerError as e:
                    if e.code != "conflict":
                        raise
            with ThreadPoolExecutor(max_workers=12) as pool:
                return [r for r in pool.map(run, range(count)) if r is not None]

        created = race(lambda w,n: w.create_task("web", str(n)))
        self.assertEqual(sorted(t["number"] for t in created), list(range(1,21)))
        claimed = race(lambda w,n: w.claim_task(key="WEB-1"))
        self.assertEqual(len(claimed), 1)
        edited = race(lambda w,n: w.update_task("WEB-1", 2, description=str(n), actor=claimed[0]["assignee"]))
        self.assertEqual(len(edited), 1)
        self.assertEqual(len(race(lambda w,n: w.add_comment("WEB-1", str(n)))), 20)
        self.assertEqual(self.t.get_task("WEB-1")["comments"], 20)
        queued = race(lambda w,n: w.claim_task(project="web"), 19)
        self.assertEqual(len(set(t["key"] for t in queued)), 19)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_failed_event_rolls_back_both_tables(self):
        revision = self.t.board()["revision"]
        with patch.object(self.t, "_event", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                self.t.create_task("web", "Rollback test")
        self.assertEqual(self.t.board()["revision"], revision)
        self.assertEqual(self.t.list_tasks()["total"], 0)
        self.assertEqual(self.t.create_task("web", "After failure")["key"], "WEB-1")

    def test_foreign_database_is_not_modified(self):
        for version in (0, 1, 2):
            path = self.root / f"other-{version}.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE other (k PRIMARY KEY)")
                db.execute(f"PRAGMA user_version={version}")
            original = path.read_bytes()
            with self.assertRaises(TrackerError):
                Tracker(path)
            self.assertEqual(original, path.read_bytes())

    def test_event_cursor_and_older_history(self):
        self.t.create_task("web", "History")
        for n in range(35):
            self.t.add_comment("WEB-1", f"Report {n}")
        recent = self.t.get_task("WEB-1")["history"]
        self.assertEqual(len(recent), 30)
        rest = self.t.list_events(key="WEB-1", before=recent[-1]["id"])
        self.assertFalse(rest["has_more"])
        self.assertEqual(len(rest["events"]), 6)
        ids = []
        while True:
            chunk = self.t.list_events(key="WEB-1", after=ids[-1] if ids else 0, limit=7)
            ids.extend(e["id"] for e in chunk["events"])
            if not chunk["has_more"]:
                break
        self.assertEqual(ids, [e["id"] for e in reversed(recent + rest["events"])])
