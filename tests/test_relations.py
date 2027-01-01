"""Hierarchy and references appear on both timelines without becoming prerequisites."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from local_tasks import Catalog, TrackerError


class RelationsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.catalog = Catalog(Path(folder.name))
        self.catalog.create("APP", "Application")
        self.t = self.catalog.open("APP", "worker")
        self.a, self.b = self.add("First"), self.add("Second")

    def add(self, title, **kwargs):
        return self.t.create_task("APP", title, **kwargs)["key"]

    def fails(self, code, fn, *args, **kwargs):
        with self.assertRaises(TrackerError) as error:
            fn(*args, **kwargs)
        self.assertEqual(error.exception.code, code, str(error.exception))

    def test_old_v2_context_reads_do_not_provision_tables(self):
        def schema():
            with self.t._db() as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
                return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

        before = schema()
        self.assertFalse({"task_creations", "task_relations"} & before)
        fresh = self.catalog.open("APP", "reader").get_context(self.a)
        self.assertIsNone(fresh["parent"])
        self.assertEqual(fresh["children"], [])
        self.assertEqual(fresh["related_to"], [])
        self.assertEqual(schema(), before)
        self.t.set_relation(self.b, self.a, "parent", 1)
        self.assertEqual(schema() - before, {"task_relations"})

    def test_initial_links_do_not_gate_claim_completion_or_reopening(self):
        c = self.add("Child", parent=self.a, related_to=[self.b], priority="urgent")
        self.assertEqual(self.t.list_tasks(ready=True)["total"], 3)
        self.assertFalse(self.t.workspace()["blocked"])
        self.assertFalse(self.t.board()["dependencies"])
        child = self.t.claim_task()
        self.assertEqual((child["key"], child["version"]), (c, 2))
        self.assertEqual(child["parent"], {"key": self.a, "title": "First", "status": "todo", "reason": ""})
        self.assertEqual(child["related_to"][0]["key"], self.b)
        self.assertFalse(child["inputs"])
        parent = self.t.get_context(self.a)
        self.assertEqual(parent["children"][0]["status"], "in_progress")
        self.assertFalse(parent["dependents"])
        self.assertEqual(self.t.get_context(self.b)["related_to"][0]["key"], c)
        self.t.report_task(c, 2, "Complete", "Checked")
        self.t.claim_task(key=self.a)
        self.t.reopen_task(c, 3, "Revise")
        self.assertEqual(self.t.get_context(self.a)["children"][0]["status"], "todo")
        self.assertTrue(self.t.get_context(c)["ready"])

    def test_parent_hierarchy_cycle_rejection_and_reparenting(self):
        a, b = self.a, self.b
        c = self.add("Grandchild", parent=b)
        result = self.t.set_relation(b.lower(), a, "parent", 1, reason=" Split work ")
        self.assertEqual((result["version"], result["parent"]["reason"]), (2, "Split work"))
        self.assertEqual(self.t.get_context(a)["version"], 1)
        self.fails("cycle", self.t.set_relation, a, c, "parent", 1)
        self.fails("cycle", self.t.set_relation, a, a, "parent", 1)
        self.fails("conflict", self.t.set_relation, c, a, "parent", 1)
        self.fails("not_found", self.t.set_relation, a, b, "parent", 1, action="remove")
        self.fails("conflict", self.t.set_relation, b, a, "parent", 1, action="remove")
        detached = self.t.set_relation(c, b, "parent", 1, action="remove", reason="Reorganize")
        self.assertIsNone(detached["parent"])
        self.t.set_relation(c, a, "parent", 2)
        self.assertEqual([child["key"] for child in self.t.get_context(a)["children"]], [b, c])
        self.assertEqual(self.t.get_context(b)["children"], [])

    def test_symmetric_links_preserve_edit_direction_and_both_histories(self):
        a, b = self.a, self.b
        cursor = self.t.workspace()["cursor"]
        linked = self.t.set_relation(b, a, "related_to", 1, reason="Compare examples")
        self.assertEqual(linked["version"], 2)
        self.assertEqual(linked["related_to"][0]["key"], a)
        reverse = self.t.get_context(a)
        self.assertEqual(reverse["version"], 1)
        self.assertEqual(reverse["related_to"][0]["reason"], "Compare examples")
        self.fails("conflict", self.t.set_relation, a, b, "related_to", 1)
        self.fails("cycle", self.t.set_relation, a, a, "related_to", 1)
        removed = self.t.set_relation(a, b, "related_to", 1, action="remove", reason="Obsolete", actor="peer")
        self.assertEqual((removed["version"], removed["related_to"]), (2, []))
        self.assertEqual(self.t.get_context(b)["related_to"], [])
        events = self.t.list_events(after=cursor)["events"]
        for key in (a, b):
            self.assertEqual(self.t.list_events(key=key, after=cursor)["events"], events)
        self.assertEqual([(e["task"], e["kind"], e["actor"], e["data"]["target"],
                           e["data"]["reason"]) for e in events],
                         [(b, "relation_added", "worker", a, "Compare examples"),
                          (a, "relation_removed", "peer", b, "Obsolete")])
        for event in events:
            self.assertEqual(event["data"]["version"], 2)
            self.assertEqual(event["data"]["relation"], "related_to")
            self.assertEqual(event["data"]["state"], "queue")

    def test_source_guards_and_archived_targets(self):
        a, b = self.a, self.b
        self.t.claim_task(key=a)
        self.fails("not_owner", self.t.set_relation, a, b, "parent", 2, actor="peer")
        self.t.set_relation(a, b, "parent", 2)
        self.t.report_task(a, 3, "Partial", "Checked", outcome="handoff", to_agent="peer", next_step="Finish")
        self.fails("handoff", self.t.set_relation, a, b, "parent", 4, action="remove", actor="peer")
        self.t.claim_task(key=a, actor="peer")
        self.t.update_task(b, 1, archived=True)
        self.fails("archived", self.t.set_relation, a, b, "related_to", 5, actor="peer")
        self.fails("archived", self.t.set_relation, b, a, "related_to", 2)
        self.t.set_relation(a, b, "parent", 5, action="remove", actor="peer")
        self.t.report_task(a, 6, "Done", "Passed", actor="peer")
        self.fails("closed", self.t.set_relation, a, b, "parent", 7, actor="peer")
        self.t.update_project("APP", 1, archived=True)
        self.fails("archived", self.t.set_relation, a, b, "parent", 7, actor="peer")

    def test_invalid_foreign_or_interrupted_links_change_nothing(self):
        self.catalog.create("DOC", "Documentation")
        doc = self.catalog.open("DOC", "worker")
        doc.create_task("DOC", "Private")
        a, b = self.a, self.b
        before = self.t.list_events()
        self.fails("not_found", self.t.set_relation, a, "DOC-1", "parent", 1)
        self.fails("not_found", self.t.set_relation, "DOC-1", a, "related_to", 1)
        self.fails("not_found", self.add, "New", parent="DOC-1")
        self.fails("not_found", self.add, "New", related_to=[b, "DOC-1"])
        self.fails("conflict", self.add, "New", related_to=[b, b.lower()])
        self.fails("invalid", self.add, "New", related_to=b)
        self.fails("invalid", self.add, "New", parent=[a])
        self.fails("invalid", self.t.set_relation, a, b, "blocks", 1)
        self.fails("invalid", self.t.set_relation, a, b, "parent", 1, action="rename")
        self.fails("invalid", self.t.set_relation, a, b, "parent", 1, reason="r" * 1001)
        with patch.object(self.t, "_event", side_effect=RuntimeError("Write failed")):
            with self.assertRaises(RuntimeError):
                self.t.set_relation(a, b, "parent", 1)
        self.assertEqual(self.t.list_events(), before)
        self.assertIsNone(self.t.get_context(a)["parent"])
        self.assertEqual(self.t.get_context(a)["version"], 1)
        self.assertFalse(doc.get_context("DOC-1")["children"])
        self.assertEqual(self.add("Next"), "APP-3")

    def test_concurrent_reverse_adds_keep_one_link(self):
        def link(pair):
            try:
                self.t.set_relation(*pair, "related_to", 1)
                return "added"
            except TrackerError as error:
                return error.code

        pair = self.a, self.b
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(link, (pair, pair[::-1])))
        self.assertCountEqual(results, ["added", "conflict"])
        for source, target in (pair, pair[::-1]):
            self.assertEqual([r["key"] for r in self.t.get_context(source)["related_to"]], [target])
