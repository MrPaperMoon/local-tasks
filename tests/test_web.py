import http.client
import json
import os
import shlex
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from local_tasks import Catalog
from tests import ROOT
from local_tasks.web import FILES, Handler, Server, same_board, serve


class WebTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.catalog = Catalog(Path(tmp.name))
        self.catalog.create("APP", "Service")
        self.db = self.catalog.open("APP", "dev")
        self.start(self.catalog)

    def start(self, source):
        server = Server(source, 0)
        self.server = server
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

    def http(self, path, args=None, *, headers=None, status=200):
        default = {"X-Local-Tasks":"1", "Content-Type":"application/json"}
        body = args if isinstance(args, bytes) else (None if args is None else json.dumps(args).encode())
        c = http.client.HTTPConnection(*self.server.server_address, timeout=4)
        try:
            c.request("GET" if body is None else "POST", path, body, {**default, **(headers or {})})
            resp = c.getresponse()
            data = resp.read()
            self.assertEqual(resp.status, status, data[:500])
            self.assertIn("frame-ancestors 'none'", resp.getheader("Content-Security-Policy"))
            self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
            self.assertEqual(resp.getheader("Cache-Control"), "no-store")
            if resp.getheader("Content-Type").startswith("application/json") and data:
                return json.loads(data)
            return data
        finally:
            c.close()

    def test_static_and_boundaries(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        for path, (file, _) in FILES.items():
            self.assertEqual(self.http(path),file.read_bytes())
        for path in ("/.data/tasks.sqlite3", "/../run.py", "/%2e%2e/tasks", "/api/../run.py"):
            self.http(path,status=404)
        for headers in ({"Host": "example.org"}, {"Origin": "http://example.org"}, {"X-Local-Tasks": ""}):
            self.http("/p/APP/api/board", headers=headers, status=403)
            self.http("/api/projects", {"key": "X", "name": "Test"}, headers=headers, status=403)
        self.http("/api/projects", b"not json", status=400)
        self.http("/api/projects", {}, headers={"Content-Type": "text/plain"}, status=415)
        self.http("/api/projects", {"key": "X", "name": "Test", "directory": "/"}, status=400)
        self.http("/p/APP/api/backup", {"destination": "/tmp/copy"}, status=404)
        self.http("/p/APP/api/_connect", {}, status=404)
        self.http("/api/board", status=404)
        self.assertEqual(self.db.board()["tasks"], [])

    def test_observer_and_download(self):
        config = self.http("/p/APP/api/config")
        self.assertIn(str(self.db.path), config["mcpServers"]["local-tasks"]["args"])
        self.db.create_task("APP", "Task")
        data = self.http("/p/APP/api/board")
        self.assertEqual(data["tasks"][0]["state"], "queue")
        cached = {"If-None-Match": f'"{data["revision"]}"'}
        self.http("/p/APP/api/board", headers=cached, status=304)
        self.assertEqual(self.http("/p/APP/api/board", headers={"X-Local-Revision": str(data["revision"])}),
                         {"unchanged": True})
        self.db.claim_task()
        for method in ("create_task", "claim_task", "update_task", "add_comment", "report_task",
                       "publish_artifact", "set_dependency", "set_relation", "release_task", "reopen_task"):
            self.http("/p/APP/api/" + method, {}, status=403)
        current = self.http("/p/APP/api/board", headers=cached)
        self.assertEqual(current["tasks"][0]["assignee"], "dev")
        asset = self.db.publish_bytes("APP-1", 2, "data.bin", b"\xff\0<script>")
        self.assertEqual(self.http("/p/APP/api/download", {"id": asset["id"]}), b"\xff\0<script>")
        self.assertEqual(self.http("/p/APP/api/get_context", {"key": "APP-1"})["artifacts"], [asset])
        self.assertEqual(self.http("/p/APP/api/list_artifacts", {})["artifacts"], [asset])
        self.http("/p/APP/api/download", {"id": asset["id"], "path": "/tmp"}, status=400)

    def test_project_views_read_link_context_and_notifications_without_actor_override(self):
        self.db.create_task("APP", "Root")
        self.db.create_task("APP", "Check", parent="APP-1", related_to=["APP-1"], depends_on=["APP-1"])
        self.db.claim_task(key="APP-1")
        root = self.http("/p/APP/api/get_context", {"key": "APP-1"})
        self.assertEqual([child["key"] for child in root["children"]], ["APP-2"])
        child = self.http("/p/APP/api/get_context", {"key": "APP-2"})
        self.assertEqual(child["parent"]["key"], "APP-1")
        self.assertEqual(child["related_to"][0]["key"], "APP-1")
        self.assertEqual(child["unavailable_actions"]["claim"]["blocked_by"], ["APP-1"])
        self.db.report_task("APP-1", 2, "Ready", "Checked")
        page = self.http("/p/APP/api/list_notifications", {"after": child["cursor"]})
        notice, = page["notifications"]
        self.assertEqual((notice["key"], notice["kind"], notice["recipient"]), ("APP-2", "ready", ""))
        self.assertEqual(page["next_after"], self.db.workspace()["cursor"])
        self.http("/p/APP/api/list_notifications", {"actor": "someone-else"}, status=400)
        self.http("/p/APP/api/get_context", {"key": "APP-2", "actor": "dev"}, status=400)
        self.catalog.create("LIB", "Library")
        self.assertEqual(self.http("/p/LIB/api/list_notifications", {})["notifications"], [])

    def test_catalog_and_isolation(self):
        project = self.http("/api/projects", {"key": "DOC", "name": "Articles"}, status=201)
        self.assertEqual(self.http("/api/projects")["projects"], [{"key": "APP", "name": "Service"}, project])
        other = self.catalog.open("DOC")
        other.create_task("DOC", "Reference")
        item = other.publish_artifact("DOC-1", 1, "note.txt", text="Private")
        self.http("/p/APP/api/download", {"id": item["id"]}, status=404)
        self.http("/p/APP/api/get_context", {"key": "DOC-1"}, status=404)
        self.http("/p/APP/api/list_events", {"project": "DOC"}, status=400)
        self.assertEqual(self.http("/p/APP/api/board")["tasks"], [])
        self.assertIn(b"app.js", self.http("/p/APP/"))
        self.start(self.db)
        self.assertEqual(self.http("/api/info")["mode"], "pinned")
        for path in ("/p/DOC/", "/p/APP/api/board", "/p/DOC/api/board", "/api/projects",
                     "/demo/", "/demo/api/board"):
            self.http(path, status=404)
        self.http("/api/projects", {"key": "NEW", "name": "New project"}, status=404)
        self.http("/api/get_artifact", {"id": item["id"]}, status=404)
        self.assertEqual(self.http("/api/board")["project"]["key"], "APP")

    def test_view_scope_precedes_revision_and_commands(self):
        self.db.create_task("APP", "Original")
        old = self.http("/p/APP/api/info")["instance"]
        catalog = self.http("/api/info")["instance"]
        headers = {"X-Local-Scope": old}
        original = self.http("/p/APP/api/board", headers=headers)
        poll = {**headers, "X-Local-Revision": str(original["revision"])}
        self.assertTrue(self.http("/p/APP/api/board", headers=poll)["unchanged"])

        other = Catalog(self.catalog.root / "other")
        other.create("APP", "Other workspace")
        other.open("APP").create_task("APP", "Other task")
        self.start(other)
        fresh = self.http("/p/APP/api/board")
        self.assertEqual(original["revision"], fresh["revision"])
        self.assertNotEqual(old, self.http("/p/APP/api/info")["instance"])
        self.assertEqual(self.http("/p/APP/api/board", headers=poll, status=409)["error"]["code"],
                         "scope_changed")
        self.http("/p/APP/api/config", headers=headers, status=409)
        self.http("/p/APP/api/get_context", {"key": "APP-1"}, headers=headers, status=409)
        self.http("/api/projects", {"key": "LEAK", "name": "X"},
                  headers={"X-Local-Scope": catalog}, status=409)
        self.assertEqual([p["key"] for p in other.list()["projects"]], ["APP"])

        # A file replacement at the same path also invalidates the view.
        self.start(self.catalog)
        self.assertEqual(self.http("/p/APP/api/info")["instance"], old)
        original_file = self.db.path
        original_file.parent.rename(original_file.parent.with_name(".old"))
        original_file.parent.mkdir()
        other.open("APP").backup(original_file)
        self.http("/p/APP/api/board", headers=poll, status=409)
        self.assertEqual(self.http("/p/APP/api/board")["tasks"][0]["title"], "Other task")

    def test_overwriting_contents_in_place_invalidates_pinned_view_and_commands(self):
        self.db.create_task("APP", "One")
        self.start(self.db)
        info = self.http("/api/info")
        original = self.http("/api/board")
        scope = {"X-Local-Scope": info["instance"]}
        headers = {**scope, "X-Local-Revision": str(original["revision"])}
        second = Catalog(self.catalog.root / "second")
        second.create("APP", "Other workspace")
        db = second.open("APP")
        db.create_task("APP", "Two")
        backup = self.catalog.root / "closed.db"
        db.backup(backup)
        file = self.db.path
        identity = file.stat()
        file.write_bytes(backup.read_bytes())
        self.assertTrue(os.path.samestat(identity, file.stat()))
        for path, args in [("board", None), ("config", None), ("get_context", {"key": "APP-1"})]:
            result = self.http("/api/" + path, args, headers=headers, status=404)
            self.assertEqual(result["error"]["code"], "wrong_project")
        self.start(self.catalog)
        self.http("/p/APP/api/board", headers=headers, status=409)
        self.assertEqual(self.http("/p/APP/api/board")["tasks"][0]["title"], "Two")
        if os.name != "nt":
            env = {k: v for k, v in os.environ.items() if not k.startswith("LOCAL_TASKS_")}
            result = subprocess.run([*shlex.split(original["command"]), "next"],
                                    cwd=ROOT, env=env, timeout=10, capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stderr)["error"]["code"], "wrong_project")
        self.assertEqual(self.catalog.open("APP").board()["revision"], original["revision"])

    def test_catalog_change_during_body_read_or_after_copying_init(self):
        info = self.http("/api/info")
        original = Handler.body

        def receive(handler):
            self.catalog.projects.rename(self.catalog.root / ".previous")
            self.catalog.create("NEW", "Other workspace")
            return original(handler)

        with patch.object(Handler, "body", receive):
            rejected = self.http("/api/projects", {"key": "LATE", "name": "Unwanted"},
                                 headers={"X-Local-Scope": info["instance"]}, status=409)
        self.assertEqual(rejected["error"]["code"], "scope_changed")
        if os.name != "nt":
            def run(command):
                return subprocess.run([*shlex.split(command), "init", "APP", "First"],
                                      cwd=ROOT, env={"PATH": os.environ["PATH"]},
                                      timeout=10, capture_output=True)
            stale = run(info["command"])
            self.assertEqual(stale.returncode, 1)
            self.assertEqual(json.loads(stale.stderr)["error"]["code"], "scope_changed")
            self.assertEqual([r["key"] for r in self.catalog.list()["projects"]], ["NEW"])
            current = run(self.http("/api/info")["command"])
            self.assertEqual(current.returncode, 0, current.stderr)
            self.assertEqual(json.loads(current.stdout)["key"], "APP")
        self.assertEqual(self.catalog.open("NEW").board()["revision"], 1)

    def test_catalog_replacement_rejects_stale_creation(self):
        # First creation in an absent root is legitimate and must work directly.
        path = self.catalog.root / "catalog"
        target = Catalog(path)
        self.start(target)
        initial = self.http("/api/info")["instance"]
        self.assertEqual(self.http("/api/projects")["projects"], [])
        self.http("/api/projects", {"key": "ORIG", "name": "One"},
                  headers={"X-Local-Scope": initial}, status=201)
        self.assertTrue(same_board(target, self.server.server_port))

        # Preserve the pathname, change either just projects/ or the whole root.
        for index, folder in enumerate((target.projects, target.root)):
            before = self.http("/api/info")["instance"]
            folder.rename(folder.with_name(".saved" + str(index)))
            target.create("NEW", "Other workspace")
            self.start(target)
            stale = {"X-Local-Scope": before}
            self.http("/api/projects", headers=stale, status=409)
            self.http("/api/projects", {"key": "WRONG", "name": "Unwanted"},
                      headers=stale, status=409)
            self.assertEqual([r["key"] for r in target.list()["projects"]], ["NEW"])

    def test_demo_isolation(self):
        self.catalog.create("WEB", "Live project")
        demo = self.http("/demo/api/board")
        self.assertEqual(demo["project"]["key"], "WEB")
        self.assertEqual(len(demo["tasks"]), 9)
        self.assertEqual(len(demo["dependencies"]), 10)
        self.http("/demo/api/create_task", {"title": "Change"}, status=403)
        self.assertEqual(self.http("/p/WEB/api/board")["tasks"], [])
        self.http("/demo/api/config", status=404)
        self.assertEqual(self.http("/api/info")["mode"], "catalog")

    def test_reopen_only_same_scope(self):
        port = self.server.server_port
        self.assertTrue(same_board(self.catalog, port))
        self.assertFalse(same_board(self.db, port))
        with patch("webbrowser.open") as launch:
            serve(self.catalog, port, open_browser=True)
            launch.assert_called_once_with(f"http://127.0.0.1:{port}/")
        self.start(self.db)
        port = self.server.server_port
        self.assertTrue(same_board(self.db, port))
        self.assertFalse(same_board(self.catalog, port))

    @unittest.skipIf(os.name == "nt", "This check executes the POSIX command shown by the board")
    def test_commands_resolve_current_database_and_catalog(self):
        wrong = Catalog(self.catalog.root / "other")
        wrong.create("APP", "Wrong area")
        wrong.open("APP").create_task("APP", "Never claim this one")
        scope = Catalog(self.catalog.root / "Café 'A' & test")
        scope.create("APP", "Correct area")
        right = scope.open("APP")
        right.create_task("APP", "Correct")
        self.start(scope)
        args = shlex.split(self.http("/api/info")["command"])
        self.assertEqual(args[-2:], ["--root", str(scope.root.resolve())])
        prefix = self.http("/p/APP/api/board")["command"]
        self.assertNotIn("command", self.http("/demo/api/board"))
        self.start(right)
        self.assertEqual(prefix, self.http("/api/board")["command"])
        env = {**os.environ, "LOCAL_TASKS_HOME": str(wrong.root)}
        env.pop("LOCAL_TASKS_DB", None)
        data = subprocess.check_output([*shlex.split(prefix), "next", "--actor", "worker"],
                                       cwd=ROOT, env=env, timeout=10)
        self.assertEqual(json.loads(data)["title"], "Correct")
        self.assertEqual(right.get_context("APP-1")["status"], "in_progress")
        self.assertEqual(wrong.open("APP").get_context("APP-1")["status"], "todo")
