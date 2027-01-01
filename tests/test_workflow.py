"""Cross-operation invariants of the agent contract, including failures mid-transaction."""
import base64
import hashlib
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from local_tasks import Catalog, Tracker, TrackerError
from local_tasks.artifacts import MAX_BYTES
from local_tasks.demo import example
from local_tasks.office import markdown, snapshot


class AgentWorkflowTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="agent workspace ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.catalog = Catalog(self.root)
        self.catalog.create("APP", "Project")
        self.t = self.catalog.open("APP", actor="worker")

    def add(self, *refs, **fields):
        return self.t.create_task("APP", "Work", depends_on=list(refs), **fields)["key"]

    def fails(self, code, fn, *args, **kwargs):
        with self.assertRaises(TrackerError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code, str(ctx.exception))
        return ctx.exception.details

    def test_cross_project_rollback_and_backup_pin(self):
        self.catalog.create("DOC", "Other project")
        doc = self.catalog.open("DOC", actor="worker")
        doc.create_task("DOC", "Only in the documentation")
        other = doc.publish_artifact("DOC-1", 1, "a", text="private data")
        key = self.add()
        ours = self.t.publish_artifact(key, 1, "a", text="in this workspace")
        self.assertNotEqual(ours["id"], other["id"])
        self.fails("not_found", self.add, key, "DOC-1")
        self.fails("not_found", self.t.list_events, project="DOC")
        self.fails("not_found", self.t.list_tasks, project="DOC")
        self.fails("not_found", self.t.set_dependency, key, "DOC-1", 1)
        self.fails("not_found", self.t.publish_artifact, "DOC-1", 1, "a", text="lost update")
        self.assertEqual(self.t.list_tasks(query="documentation")["total"], 0)
        self.assertEqual(self.t.get_context(key)["dependents"], [])
        self.assertEqual(self.add(), "APP-2")
        self.assertEqual(doc.get_artifact(other["id"])["text"], "private data")
        self.t.path.parent.rename(self.root / "old")
        doc.path.parent.rename(self.t.path.parent)
        destination = self.root / "must-not-exist"
        self.fails("wrong_project", self.t.backup, destination)
        self.assertFalse(destination.exists())
        self.fails("wrong_project", self.t.get_artifact, other["id"])
        self.fails("wrong_project", self.t.workspace)

    def test_cycle_and_edge_history(self):
        a = self.add()
        b = self.add(a)
        c = self.add(b)
        self.fails("cycle", self.t.set_dependency, a, c, 1)
        self.fails("cycle", self.t.set_dependency, a, a, 1)
        self.fails("conflict", self.t.set_dependency, c, b, 1)
        self.fails("conflict", self.add, a, a)
        self.assertEqual(self.add(), "APP-4")
        updated = self.t.set_dependency(c, a, 1, reason="File")
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["blocked_by"], [a, b])
        self.fails("conflict", self.t.set_dependency, c, a, 1, action="remove")
        self.t.set_dependency(c, a, 2, action="remove", reason="Cancelled")
        events = self.t.list_events(key=a, limit=2)["events"]
        self.assertEqual([e["kind"] for e in events], ["dependency_removed", "dependency_added"])
        self.assertEqual([e["data"]["reason"] for e in events], ["Cancelled", "File"])
        self.assertEqual(self.t.list_events(key=c, limit=2)["events"], events)
        self.assertEqual(self.t.list_tasks(blocked=True)["total"], 2)
        self.assertEqual(self.t.list_tasks(ready=True)["total"], 2)

    def test_review_gates_all_starts_and_reopens(self):
        a = self.add()
        b = self.add()
        c = self.add(a, b, priority="urgent")
        d = self.add(priority="low")
        self.t.claim_task(key=a)
        self.t.report_task(a, 2, "First", "OK")
        self.t.claim_task(key=b)
        self.t.report_task(b, 2, "Second", "OK", outcome="review", next_step="Review")
        self.assertEqual(self.t.workspace()["blocked"][0]["blocked_by"], [b])
        self.assertEqual(self.fails("blocked", self.t.claim_task, key=c)["blocked_by"], [b])
        self.fails("blocked", self.t.report_task, c, 1, "OK", "OK")
        for state in ("in_progress", "review", "done"):
            self.fails("blocked", self.t.update_task, c, 1, status=state)
        self.assertEqual(self.t.claim_task()["key"], d)
        self.fails("blocked", self.t.set_dependency, d, b, 2)
        self.fails("empty_queue", self.t.claim_task)
        self.t.report_task(b, 3, "OK", "OK")
        self.assertTrue(self.t.get_context(c)["ready"])
        self.t.reopen_task(a, 3, "Correction")
        self.assertEqual(self.t.get_context(c)["blocked_by"], [a])
        self.fails("dependency_in_use", self.t.update_task, a, 4, archived=True)
        self.t.claim_task(key=a)
        self.t.report_task(a, 5, "Fixed", "OK")
        self.assertEqual(self.t.claim_task()["key"], c)
        self.fails("dependency_in_use", self.t.reopen_task, a, 6, "Cancelled")
        self.t.report_task(c, 2, "Submitted", "OK")
        self.fails("dependency_in_use", self.t.reopen_task, b, 4, "Cancelled")
        self.fails("closed", self.t.set_dependency, c, b, 3, action="remove")

    def test_handoff_resumption_and_stale_owner(self):
        key = self.add()
        self.t.claim_task()
        initial = self.t.publish_artifact(key, 2, "memo", text="Original")
        self.t.publish_artifact(key, 2, "memo", text="Draft", expected_revision=1)
        self.fails("invalid", self.t.report_task, key, 2, "Handed off", "Verified", outcome="handoff")
        transfer = self.t.report_task(key, 2, "Part 1", "Test 1", outcome="handoff", next_step="Part 2",
                                      to_agent="finisher", artifact_ids=[initial["id"]])
        for n in range(35):
            self.t.add_comment(key, str(n))
        fresh = self.catalog.open("APP", actor="finisher")
        self.assertEqual(fresh.workspace()["ready"][0]["key"], key)
        self.assertFalse(self.t.workspace()["ready"])
        self.fails("conflict", self.t.claim_task, key=key)
        self.fails("conflict", self.t.publish_artifact, key, 2, "new", text="bad")
        self.fails("not_owner", self.t.update_task, key, 3, assignee="worker")
        self.fails("not_owner", self.t.release_task, key, 3, "Claim")
        context = fresh.claim_task()
        self.assertEqual(context["version"], 4)
        self.assertEqual(context["last_report"], transfer["last_report"])
        self.assertEqual(context["last_report"]["artifacts"], [initial])
        self.assertEqual(context["last_report"]["next_step"], "Part 2")
        self.assertEqual([n["text"] for n in context["notes"]], ["34", "33", "32"])
        self.assertEqual(context["artifacts"][0]["revision"], 2)
        self.assertLessEqual(len(context["history"]), 8)
        self.fails("not_owner", self.t.report_task, key, 4, "No", "No")
        self.t.release_task(key, 4, "Machine shut down", recover=True, actor="operator")
        recovered = self.t.claim_task()
        self.assertEqual(recovered["last_return"]["actor"], "operator")
        self.assertEqual(recovered["last_return"]["reason"], "Machine shut down")
        self.assertEqual(recovered["last_return"]["from_agent"], "finisher")
        self.assertEqual(recovered["last_report"], transfer["last_report"])
        self.assertEqual(recovered["artifacts"][0]["revision"], 2)
        self.fails("conflict", fresh.report_task, key, 4, "No", "No")

    def test_artifacts_restored_exactly_and_in_chunks(self):
        key = self.add()
        text = "  café\n\u96f6\r\n"
        data = b"\x00\xffdata" * 50000
        a = self.t.publish_artifact(key, 1, "file", text=text)
        b = self.t.publish_artifact(key, 1, "file", data_base64=base64.b64encode(data).decode(),
                                    expected_revision=1)
        self.assertEqual(b["size"], len(data))
        self.assertEqual(b["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(self.t.list_artifacts(latest=True)["artifacts"], [b])
        self.assertEqual(self.t.list_artifacts(limit=1)["next_offset"], 1)
        self.t.claim_task()
        self.t.report_task(key, 2, "First version", "Verified", artifact_ids=[a["id"]])
        copy = self.root / "résumé backup.sqlite3"
        self.t.backup(copy)
        restored = Tracker(copy, actor="other", project="APP")
        self.assertEqual(restored.get_context(key)["last_report"]["artifacts"], [a])
        self.assertEqual(restored.get_artifact(a["id"])["text"], text)
        result = bytearray()
        offset = 0
        while offset is not None:
            item = restored.get_artifact(b["id"], offset=offset, limit=65537)
            result.extend(base64.b64decode(item["data_base64"], validate=True))
            offset = item["next_offset"]
        self.assertEqual(result, data)
        self.assertNotIn(text, json.dumps(restored.list_events(), ensure_ascii=False))
        with closing(sqlite3.connect(copy)) as db:
            db.execute("UPDATE artifacts SET body=zeroblob(size) WHERE id=?", (b["id"],))
            db.commit()
        self.fails("storage", restored.artifact_bytes, b["id"])

    def test_artifact_rejections_and_atomic_publish(self):
        a = self.add()
        b = self.add()
        for args in [{}, {"text": "abc", "data_base64": "AA=="}, {"data_base64": "!!!"}]:
            self.fails("invalid", self.t.publish_artifact, a, 1, "file", **args)
        for name in ["", ".", "..", "../path", r"dir\file", "/etc/file", "f\nn"]:
            self.fails("invalid", self.t.publish_artifact, a, 1, name, text="")
        self.fails("invalid", self.t.publish_bytes, a, 1, "file", bytes(MAX_BYTES + 1))

        def publish(n):
            try:
                return self.t.publish_artifact(a, 1, "same", text=str(n), actor=f"worker{n}")
            except TrackerError as exc:
                self.assertEqual(exc.code, "conflict")
                self.assertEqual(exc.details["current_revision"], 1)

        with ThreadPoolExecutor(max_workers=8) as pool:
            winners = [v for v in pool.map(publish, range(18)) if v]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.t.list_artifacts()["artifacts"], winners)
        self.t.claim_task(key=b)
        self.fails("not_found", self.t.report_task, b, 2, "r", "v", artifact_ids=[winners[0]["id"]])
        self.assertEqual(self.t.get_context(b)["status"], "in_progress")
        with patch.object(self.t, "_event", side_effect=RuntimeError("disk")):
            with self.assertRaises(RuntimeError):
                self.t.publish_artifact(b, 2, "b", text="oops")
        self.assertEqual(self.t.list_artifacts(key=b)["artifacts"], [])

    def test_failure_while_notifying_dependents_rolls_back_report(self):
        a, b = self.add(), self.add()
        self.t.claim_task(key=a)
        with patch.object(self.t, "_event", side_effect=RuntimeError("disk")):
            with self.assertRaises(RuntimeError):
                self.t.set_dependency(b, a, 1)
        self.assertEqual(self.t.board()["dependencies"], [])
        self.t.set_dependency(b, a, 1)
        before = self.t.workspace()
        real_event = self.t._event

        def fail_child(db, project, task, *args):
            if task == b:
                raise RuntimeError("disk")
            return real_event(db, project, task, *args)

        with patch.object(self.t, "_event", side_effect=fail_child):
            with self.assertRaises(RuntimeError):
                self.t.report_task(a, 2, "Result", "Test")
        self.assertEqual(self.t.workspace(), before)
        self.assertIsNone(self.t.get_context(a)["last_report"])
        self.t.report_task(a, 2, "Result", "Test")
        one = self.t.list_events(after=before["cursor"], limit=1)
        self.assertTrue(one["has_more"])
        self.assertEqual(one["events"][0]["kind"], "task_finished")
        two = self.t.list_events(after=one["events"][0]["id"], limit=1)
        self.assertEqual(two["events"][0]["kind"], "prerequisite_changed")
        self.assertFalse(two["has_more"])

    def test_team_dashboard_export(self):
        db = example(self.root / "demo")
        db.add_comment("WEB-4", "```team-dashboard\n{}\n```", actor="guest")
        item = snapshot(db)
        self.assertEqual(len(item["links"]), 10)
        self.assertEqual(len(item["tasks"]), 9)
        self.assertEqual(len(item["agents"]), 3)
        # The AI Office schema uses a fixed protocol value for blocking links.
        self.assertEqual({link["type"] for link in item["links"]},
                         {"\u0431\u043b\u043e\u043a\u0438\u0440\u0443\u0435\u0442"})
        self.assertEqual({agent["role"] for agent in item["agents"]}, {"Assignee", "Reviewer"})
        for task in item["tasks"]:
            self.assertEqual(task["history"][-1]["state"], task["state"])
            if task["state"] == "block":
                self.assertEqual(task["stage"], "Blocked")
                self.assertIn("Waiting for WEB-", task["note"])
        text = markdown(item)
        self.assertEqual(text.count("```"), 2)
        self.assertEqual(json.loads(text.split("\n", 1)[1].rsplit("\n", 1)[0]), item)
        self.assertNotIn('ord_104', text)

    def test_handoff_retains_inputs_but_initial_assignment_does_not_lock(self):
        parent = self.add()
        child = self.add(parent, assignee="worker")
        late = self.add()
        self.t.claim_task(key=parent)
        self.t.report_task(parent, 2, "First revision", "Accepted")
        self.t.reopen_task(parent, 3, "Work has not started yet")
        self.t.claim_task(key=parent)
        self.t.report_task(parent, 5, "Second revision", "Accepted")
        self.t.claim_task(key=child)
        self.t.report_task(child, 2, "Part", "Review", outcome="handoff",
                           to_agent="peer", next_step="Finish")
        self.t.add_comment(child, "Additional note")
        self.t.update_task(child, 3, actor="peer", priority="high")
        self.assertTrue(self.t.get_context(child)["awaiting_handoff"])
        self.fails("dependency_in_use", self.t.reopen_task, parent, 6, "Replacement")
        self.fails("handoff", self.t.set_dependency, child, late, 4, actor="peer")
        self.fails("handoff", self.t.set_dependency, child, parent, 4, action="remove", actor="peer")
        self.fails("invalid", self.t.update_task, child, 4, archived=True, actor="peer")
        got = self.t.claim_task(key=child, actor="peer")
        self.assertEqual(got["inputs"][0]["report"]["summary"], "Second revision")
        self.assertFalse(got["awaiting_handoff"])
        self.t.release_task(child, 5, "Released", actor="peer")
        self.t.update_task(child, 6, assignee="worker")
        self.assertFalse(self.t.get_context(child)["awaiting_handoff"])
        self.t.reopen_task(parent, 6, "Task released")
        self.assertEqual(self.t.get_context(child)["blocked_by"], [parent])

    def test_restore_catalog_from_single_closed_file(self):
        a = self.add()
        self.t.publish_artifact(a, 1, "note", text="Before the move")
        dest = Catalog(self.root / "copy")
        folder = dest.projects / "APP"
        folder.mkdir(parents=True)
        # A closed SQLite file from Python builds that discard WAL/SHM at shutdown.
        data = folder / "tasks.sqlite3"
        self.t.backup(self.root / "snapshot")
        data.write_bytes((self.root / "snapshot").read_bytes())
        before = data.read_bytes()
        self.assertEqual(dest.list()["projects"][0]["key"], "APP")
        self.assertEqual(dest.open("APP").list_artifacts()["artifacts"][0]["name"], "note")
        self.assertEqual(data.read_bytes(), before)

    def test_requeue_never_replaces_report_or_promotes_drafts(self):
        for recover in (False, True):
            with self.subTest(recover=recover):
                key = self.add()
                self.t.claim_task(key=key)
                a = self.t.publish_artifact(key, 2, "design", text="accepted")
                draft = self.t.publish_artifact(key, 2, "design", text="draft", expected_revision=1)
                report = self.t.report_task(key, 2, "Accepted", "Verified", outcome="handoff",
                    to_agent="peer", next_step="Check the client", artifact_ids=[a["id"]])["last_report"]
                self.t.release_task(key, 3, "Connection lost", recover=recover,
                                    actor="operator" if recover else "peer")
                for n in range(35):
                    self.t.add_comment(key, str(n))
                after = self.catalog.open("APP", "replacement").claim_task(key=key)
                self.assertFalse(after["awaiting_handoff"])
                self.assertEqual(after["last_report"], report)
                self.assertEqual(after["last_report"]["artifacts"], [a])
                self.assertEqual(after["artifacts"], [draft])
                self.assertEqual(after["last_return"]["reason"], "Connection lost")
                self.assertEqual(after["last_return"]["from_agent"], "peer")
                result = self.t.report_task(key, 5, "Verified again", "Tests", actor="replacement",
                                            artifact_ids=[a["id"]])
                self.assertIsNone(result["last_return"])
                self.assertEqual(result["last_report"]["artifacts"], [a])

    def test_reopen_reason_survives_notes_and_reconnect(self):
        key = self.add()
        self.t.claim_task()
        self.t.report_task(key, 2, "First report", "Verified")
        changed = self.catalog.open("APP", "checker")
        changed.reopen_task(key, 3, "Missed a boundary case")
        for i in range(35):
            self.t.add_comment(key, f"Note {i}")
        fresh = self.catalog.open("APP", "peer")
        task = fresh.claim_task()
        self.assertEqual(task["last_report"]["summary"], "First report")
        self.assertEqual(task["last_return"]["reason"], "Missed a boundary case")
        self.assertEqual(task["last_return"]["actor"], "checker")
        self.assertIn("Missed a boundary case", snapshot(fresh)["tasks"][0]["note"])
        self.catalog.update("APP", 1, archived=True)
        self.assertFalse(fresh.workspace()["active"])
        self.assertTrue(fresh.get_context(key)["project_archived"])
        archived = snapshot(fresh)
        self.assertFalse(archived["agents"])
        self.assertIn("Archived", archived["project"])
        self.assertEqual(archived["tasks"][0]["stage"], "Project archived")
        self.fails("archived", fresh.report_task, key, 5, "Report", "Verification")
