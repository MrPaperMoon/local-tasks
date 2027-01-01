import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

from scripts.package_plugin import build
from tests import PLUGIN, ROOT


class Client:
    def __init__(self, spec, cwd, env):
        self.proc = subprocess.Popen([spec["command"], *spec["args"]], cwd=cwd, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8")
        self.seq = 0

    def write(self, payload):
        self.proc.stdin.write(payload + "\n")
        self.proc.stdin.flush()

    def request(self, method, params=None):
        self.seq += 1
        self.write(json.dumps(dict(jsonrpc="2.0", id=self.seq, method=method, params=params or {})))
        data = json.loads(self.proc.stdout.readline())
        assert data.get("id") == self.seq
        return data

    def start(self, version="2025-11-25"):
        info = self.request("initialize", {"protocolVersion": version, "capabilities": {},
                                           "clientInfo":{"name":"worker", "version":"1.0"}})
        self.write(json.dumps(dict(jsonrpc="2.0", method="notifications/initialized")))
        return info["result"]

    def call(self, tool_name, **args):
        result = self.request("tools/call", {"name":tool_name, "arguments":args})["result"]
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        return result["structuredContent"]

    def close(self):
        out, err = self.proc.communicate(timeout=10)
        assert self.proc.returncode == 0 and not out and not err, (self.proc.returncode,out,err)


class ClientsTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory(prefix="Café client tests ")
        self.addCleanup(root.cleanup)
        self.cwd = Path(root.name).resolve()
        self.path = self.cwd / "data" / "projects" / "APP" / "tasks.sqlite3"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("LOCAL_TASKS_")}
        self.env.update(LOCAL_TASKS_HOME=str(self.cwd/"data"), PYTHONDONTWRITEBYTECODE="1")

    def cli(self, *args, success=True):
        r = subprocess.run([sys.executable, str(ROOT/"tasks"), *args, "--json"], cwd=self.cwd,
                           env=self.env, encoding="utf-8", timeout=20, capture_output=True)
        self.assertEqual(r.returncode, 0 if success else 1, r.stderr)
        return json.loads(r.stdout if success else r.stderr)

    def client(self, spec):
        client = Client(spec, self.cwd, self.env)
        self.addCleanup(client.close)
        return client

    def agent(self, actor, project="APP"):
        spec = self.cli("config", project, "--actor", actor)["mcpServers"]["local-tasks"]
        client = self.client(spec)
        client.start()
        return client

    def test_codex_snippet_matches_json_and_launches_the_same_project(self):
        self.cli("init", "APP", "App")
        for actor in ('Builder "alpha" \\ 🧩', "-qa", "--help", "--"):
            with self.subTest(actor=actor):
                self.check_config_launch(actor)

    def check_config_launch(self, actor):
        before = set(self.cwd.iterdir())
        result = subprocess.check_output(
            [sys.executable, str(ROOT/"tasks"), "config", "APP", f"--actor={actor}", "--format", "codex"],
            cwd=self.cwd, env=self.env, encoding="utf-8", timeout=10)
        self.assertEqual(set(self.cwd.iterdir()), before)
        if sys.version_info >= (3, 11):
            import tomllib
            spec = tomllib.loads(result)["mcp_servers"]["local-tasks"]
        else:
            header, *lines = result.splitlines()
            self.assertEqual(header, "[mcp_servers.local-tasks]")
            spec = {k: json.loads(v) for k, v in (line.split(" = ", 1) for line in lines)}
        expected = self.cli("config", "APP", f"--actor={actor}")["mcpServers"]["local-tasks"]
        self.assertEqual(spec, expected)
        client = self.client(spec)
        client.start()
        snapshot = client.call("workspace")
        self.assertEqual((snapshot["project"], snapshot["actor"]), ("APP", actor))

    def test_cli_rejects_multiple_parents_or_request_ids_before_creating(self):
        self.cli("init", "APP", "App")
        self.cli("add", "APP", "Root")
        self.cli("add", "APP", "Other")
        before = self.cli("workspace", "APP")["cursor"]
        for field, first, second in (("--parent", "APP-1", "APP-2"), ("--request-id", "a", "b")):
            error = self.cli("add", "APP", "Child", field, first, field, second, success=False)["error"]
            self.assertEqual(error["code"], "invalid")
            self.assertIn(field, error["message"])
        self.assertEqual(self.cli("workspace", "APP")["cursor"], before)
        child = self.cli("add", "APP", "Child", "--parent", "APP-1", "--request-id", "a")
        self.assertEqual((child["key"], child["replayed"]), ("APP-3", False))

    def test_literal_double_dash_actor_and_request_id_survive_transport_change(self):
        self.cli("init", "APP", "App")
        self.env["LOCAL_TASKS_ACTOR"] = "--"
        spec = self.cli("config", "APP")["mcpServers"]["local-tasks"]
        client = self.client(spec)
        client.start()
        self.assertEqual(client.call("workspace")["actor"], "--")
        created = client.call("create_task", title="Check", request_id="--")
        del self.env["LOCAL_TASKS_ACTOR"]
        replay = self.cli("add", "APP", "Check", "--actor=--", "--request-id=--")
        self.assertEqual(replay, {**created, "replayed": True})
        self.assertEqual(client.call("list_tasks")["total"], 1)

    def test_retry_across_cli_and_mcp_with_all_three_link_types(self):
        self.cli("init", "APP", "App")
        self.cli("add", "APP", "Root")
        self.cli("add", "APP", "Other")
        first = self.agent("planner")
        request = dict(title="Test", parent="APP-1", depends_on=["APP-2"],
                       related_to=["APP-1"], request_id="same-request")
        created = first.call("create_task", **request)
        self.assertFalse(created["replayed"])
        before = first.call("workspace")["cursor"]
        again = self.cli("add", "APP", "Test", "--actor", "planner", "--parent", "app-1",
                         "--related-to", "APP-1", "--depends-on", "app-2", "--request-id", "same-request")
        self.assertTrue(again["replayed"])
        self.assertEqual(again["key"], created["key"])
        second = self.agent("planner")
        self.assertTrue(second.call("create_task", **request)["replayed"])
        request["title"] = "Changed"
        self.assertEqual(second.call("create_task", **request)["error"]["code"], "conflict")
        self.assertEqual(first.call("workspace")["cursor"], before)
        self.assertEqual(second.call("list_tasks")["total"], 3)
        self.assertEqual(second.call("get_context", key="APP-1")["children"][0]["key"], "APP-3")
        self.cli("unlink", "APP-3", "APP-1", "--type", "parent", "--version", "1")
        second.call("set_relation", key="APP-3", target="APP-1", relation="parent", version=2)
        self.cli("unlink", "APP-3", "APP-1", "--type", "related_to", "--version", "3")
        self.cli("link", "APP-3", "APP-1", "--type", "related_to", "--version", "4")
        self.cli("unlink", "APP-3", "APP-2", "--version", "5")
        ctx = first.call("get_context", key="APP-3")
        self.assertEqual(ctx["parent"]["key"], "APP-1")
        self.assertEqual(ctx["related_to"][0]["key"], "APP-1")
        self.assertEqual(ctx["inputs"], [])
        self.assertIn("claim", ctx["allowed_actions"])
        self.assertEqual(first.call("list_notifications", after=before)["notifications"][0]["key"], "APP-3")

    def test_inbox_delivers_to_the_bound_recipient_on_both_transports(self):
        self.cli("init", "APP", "App")
        self.cli("init", "LIB", "Library")
        writer, qa, other = self.agent("builder"), self.agent("qa"), self.agent("qa", "LIB")
        listed = {item["name"]: item for item in qa.request("tools/list")["result"]["tools"]}
        self.assertTrue(listed["list_notifications"]["annotations"]["readOnlyHint"])
        self.assertFalse(listed["set_relation"]["annotations"]["readOnlyHint"])
        self.assertIn("request_id", listed["create_task"]["inputSchema"]["properties"])
        writer.call("create_task", title="A")
        writer.call("claim_task", key="APP-1")
        start = qa.call("workspace")["cursor"]
        writer.call("add_comment", key="APP-1", text="Ready")
        writer.call("report_task", key="APP-1", version=2, summary="Result", verification="Test passed",
                    outcome="review", to_agent="qa", next_step="Check the results")
        page = qa.call("list_notifications", after=start, limit=1)
        self.assertEqual(page["notifications"], [])
        self.assertTrue(page["has_more"])
        review = qa.call("list_notifications", after=page["next_after"], kind="review")
        self.assertEqual(review["notifications"][0]["next_step"], "Check the results")
        self.assertEqual(review, self.cli("inbox", "APP", "--after", str(page["next_after"]),
                                          "--actor", "qa", "--kind", "review"))
        self.assertEqual(writer.call("list_notifications")["notifications"], [])
        self.assertEqual(other.call("list_notifications")["notifications"], [])
        self.assertIn("done", qa.call("get_context", key="APP-1")["allowed_actions"])
        self.assertNotIn("done", writer.call("get_context", key="APP-1")["allowed_actions"])
        for name, args in [("list_notifications", {"actor": "qa"}), ("list_notifications", {"after": -1}),
                           ("list_notifications", {"kind": "comment"}), ("list_notifications", {"project": "APP"}),
                           ("get_context", {"key": "APP-1", "actor": "qa"}),
                           ("create_task", {"title": "Task", "request_id": False}),
                           ("create_task", {"title": "Task", "related_to": [1]}),
                           ("set_relation", {"key": "APP-1", "version": 3, "target": "APP-2", "relation": "other"})]:
            self.assertEqual(writer.call(name, **args)["error"]["code"], "invalid")

    def test_packaged_entrypoint(self):
        manifest = json.loads((PLUGIN/"plugin.json").read_text())
        name = manifest["name"]
        self.assertEqual(name, PLUGIN.name)
        interface = manifest["extensions"]["com.openai"]["interface"]
        self.assertLessEqual(len(interface["shortDescription"]), 30)
        self.assertTrue((PLUGIN/interface["logo"]).is_file())
        entry = json.loads((ROOT/".agents/plugins/marketplace.json").read_text())["plugins"][0]
        self.assertEqual(ROOT/entry["source"]["path"], PLUGIN)
        self.cli("init", "APP", "My project")
        self.env["LOCAL_TASKS_PROJECT"] = "APP"
        config = json.loads((PLUGIN/"mcp.json").read_text().replace("${PLUGIN_ROOT}", str(PLUGIN)))
        c = self.client(config["mcpServers"][name])
        c.write("{")
        self.assertEqual(json.loads(c.proc.stdout.readline())["error"]["code"], -32700)
        c.write("x" * (1024*1024 + 4))
        self.assertEqual(json.loads(c.proc.stdout.readline())["error"]["code"], -32600)
        self.assertEqual(c.request("tools/list")["error"]["code"], -32002)
        info = c.start()
        self.assertEqual(info["serverInfo"]["version"], manifest["version"])
        self.assertEqual(c.request("ping")["result"], {})
        self.assertIn("error", c.request("initialize"))
        tools = c.request("tools/list")["result"]["tools"]
        self.assertTrue(all(t["inputSchema"]["additionalProperties"] is False for t in tools))
        for t in tools:
            for field in ("project", "db", "path", "root", "actor", "recover"):
                self.assertNotIn(field, t["inputSchema"]["properties"])
        self.assertEqual(c.call("workspace")["project"], "APP")
        for op in ("backup", "list_projects", "create_project", "recover", "_db"):
            self.assertEqual(c.request("tools/call", {"name": op})["error"]["code"], -32602)
        for name, args in [
            ("get_context", {}), ("workspace", {"limit": True}),
            ("list_tasks", {"project": "DOC"}), ("claim_task", {"actor": "peer"}),
            ("create_task", {"title": "x", "depends_on": [{}]}),
            ("release_task", {"key": "APP-1", "version": 1, "reason": "r", "recover": True}),
        ]:
            self.assertEqual(c.call(name, **args)["error"]["code"], "invalid")
        self.assertEqual(c.call("list_tasks")["total"], 0)

    def test_area_id_rejects_in_place_overwrite_in_live_and_restarted_clients(self):
        self.cli("init", "APP", "First")
        self.cli("add", "APP", "Original result")
        spec = self.cli("config", "APP", "--actor", "worker")["mcpServers"]["local-tasks"]
        worker = self.client(spec)
        worker.start()
        self.assertEqual(worker.call("workspace")["ready"][0]["title"], "Original result")
        other = str(self.cwd / "another")
        self.cli("--root", other, "init", "APP", "Other")
        self.cli("--root", other, "add", "APP", "Other result")
        copy = self.cwd / "copy.sqlite3"
        self.cli("--root", other, "backup", str(copy), "--project", "APP")

        original = self.path.stat()
        self.path.write_bytes(copy.read_bytes())
        self.assertTrue(os.path.samestat(original, self.path.stat()))
        for name, args in [("workspace", {}), ("get_context", {"key": "APP-1"}),
                           ("claim_task", {}), ("create_task", {"title": "Invalid"})]:
            self.assertEqual(worker.call(name, **args)["error"]["code"], "wrong_project")

        failed = subprocess.run([spec["command"], *spec["args"]], cwd=self.cwd, env=self.env,
                                input="", text=True, capture_output=True, timeout=8)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(json.loads(failed.stderr)["error"]["code"], "wrong_project")
        self.assertEqual(failed.stdout, "")
        fresh = self.agent("worker").call("workspace")
        self.assertEqual(fresh["cursor"], 2)
        self.assertEqual([row["title"] for row in fresh["ready"]], ["Other result"])
        self.assertEqual(self.cli("--area-id", "x", "list", "APP", success=False)["error"]["code"],
                         "invalid")

    def test_independent_agents(self):
        self.cli("init", "APP", "Work", "--dir", ".")
        spec = self.cli("config")["mcpServers"]["local-tasks"]
        cs = [self.client(spec) for _ in range(8)]
        with ThreadPoolExecutor(max_workers=len(cs)) as pool:
            infos = list(pool.map(lambda c: c.start("2025-06-18"), cs))
            self.assertTrue(all(i["protocolVersion"] == "2025-06-18" for i in infos))
            created = list(pool.map(lambda c: c.call("create_task", title="Task"), cs))
            self.assertEqual(len({t["key"] for t in created}), len(cs))
            self.assertEqual(len({t["created_by"] for t in created}), len(cs))
            results = list(pool.map(lambda c: c.call("claim_task", key="APP-1"), cs))
            winners = [c for c, r in zip(cs, results) if r.get("status") == "in_progress"]
            self.assertEqual(len(winners), 1)
            self.assertEqual(sum("error" in r for r in results), len(cs)-1)
            comments = list(pool.map(lambda c: c.call("add_comment", key="APP-1", text="Done"), cs))
            self.assertEqual(len({r["id"] for r in comments}), len(cs))
        self.assertEqual(self.cli("show", "APP-1")["comments"], len(cs))
        done = winners[0].call("report_task", key="APP-1", version=2, summary="OK", verification="Test")
        self.assertEqual(done["version"], 3)
        stale = cs[1].call("update_task", key="APP-1", version=2, title="Do not write")
        self.assertEqual(stale["error"]["current_version"], 3)
        self.assertEqual(cs[2].call("get_context", key="APP-1")["status"], "done")
        self.assertTrue(cs[0].call("list_events", after=1, limit=2)["has_more"])
        self.assertEqual(self.cli("add", "In the linked directory")["key"], "APP-9")
        self.assertEqual(cs[1].call("list_tasks", query="Linked")["total"], 1)

    def test_agent_flow_across_processes(self):
        self.cli("init", "APP", "Development")
        self.cli("init", "DOC", "Isolated work")
        a, b, c = self.agent("analyst"), self.agent("checker"), self.agent("developer")
        doc = self.agent("analyst", "DOC")
        doc.call("create_task", title="private data")
        other = doc.call("publish_artifact", key="DOC-1", version=1, name="api", text="private data")
        a.call("create_task", title="API")
        a.call("create_task", title="Schema")
        a.call("create_task", title="Client", depends_on=["APP-1", "APP-2"], priority="urgent")
        self.assertEqual(a.call("claim_task")["key"], "APP-1")
        data = "Line 1: café\nLine 2: résumé\n"
        rev = a.call("publish_artifact", key="APP-1", version=2, name="api", text=data)
        a.call("publish_artifact", key="APP-1", version=2, name="api", text="draft", expected_revision=1)
        args = dict(key="APP-1", version=2, summary="v1", verification="lint")
        self.assertEqual(b.call("report_task", **args)["error"]["code"], "not_owner")
        self.assertEqual(a.call("report_task", **args, artifact_ids=[other["id"]])["error"]["code"],
                         "not_found")
        a.call("report_task", **args, artifact_ids=[rev["id"]])
        a.call("claim_task", key="APP-2")
        a.call("report_task", key="APP-2", version=2, summary="Done", verification="pytest",
               outcome="review", next_step="Verify", to_agent="checker")
        self.assertEqual(c.call("workspace")["blocked"][0]["blocked_by"], ["APP-2"])
        self.assertEqual(c.call("claim_task", key="APP-3")["error"]["code"], "blocked")
        self.assertEqual(c.call("claim_task")["error"]["code"], "empty_queue")
        self.assertEqual(b.call("workspace")["active"][0]["status"], "review")
        b.call("report_task", key="APP-2", version=3, summary="OK", verification="Verified")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda agent: agent.call("claim_task"), [a, c]))
        self.assertEqual(sum("key" in t for t in results), 1)
        claimed = next(t for t in results if "key" in t)
        self.assertEqual(claimed["key"], "APP-3")
        self.assertEqual(claimed["inputs"][0]["report"]["artifacts"], [rev])
        self.assertEqual(c.call("get_artifact", id=rev["id"])["text"], data)
        cursor = c.call("workspace")["cursor"]
        for op, fields in [
            ("get_artifact", {"id": other["id"]}), ("list_artifacts", {"key": "DOC-1"}),
            ("get_context", {"key": "DOC-1"}), ("list_events", {"key": "DOC-1"}),
            ("create_task", {"title": "hack", "depends_on": ["DOC-1"]}),
            ("set_dependency", {"key": "APP-3", "requires": "DOC-1", "version": 2}),
        ]:
            self.assertEqual(c.call(op, **fields)["error"]["code"], "not_found")
        self.assertEqual(c.call("workspace")["cursor"], cursor)
        self.assertNotIn("private data", json.dumps(c.call("list_events"), ensure_ascii=False))
        self.assertEqual(doc.call("list_tasks")["total"], 1)

    def test_cli_workflow(self):
        self.assertEqual(self.cli("mcp", success=False)["error"]["code"], "unbound")
        self.cli("init", "DOC", "Documentation", "--dir", ".")
        self.assertEqual(self.cli("projects")["matched_project"], "DOC")
        self.cli("add", "DOC", "Guide", "--tags", "cli,example", "-p", "high")
        self.assertEqual(self.cli("--actor", "cli", "next")["assignee"], "cli")
        self.assertEqual(self.cli("next", success=False)["error"]["code"], "empty_queue")
        self.cli("comment", "DOC-1", "Example")
        self.cli("edit", "DOC-1", "--actor", "cli", "--version", "2", "--tags", "")
        self.cli("publish", "DOC-1", "--actor", "cli", "--version", "3", "--name", "a", "--text", "ok")
        src = self.cwd / "résumé.dat"
        src.write_bytes(b"\0abc\xff\n")
        asset = self.cli("publish", "DOC-1", str(src), "--version", "3", "--actor", "cli")
        self.cli("read", asset["id"], "--out", str(src), success=False)
        self.cli("read", asset["id"], "--out", "out")
        self.assertEqual((self.cwd / "out").read_bytes(), src.read_bytes())
        self.cli("handoff", "DOC-1", "--version", "3", "--actor", "cli", "--summary", "Text",
                 "--verification", "Verified", "--next-step", "Finish", "--to", "bot")
        self.assertEqual(self.cli("next", "--actor", "bot")["last_report"]["next_step"], "Finish")
        self.cli("recover", "DOC-1", "--version", "5", "--reason", "Process stopped")
        self.cli("claim", "DOC-1")
        self.cli("done", "DOC-1", "--version", "7", "--verification", "ok", "--summary", "Done")
        self.assertEqual(self.cli("list")["tasks"][0]["tags"], [])
        self.cli("archive", "DOC-1", "--version", "8")
        self.assertEqual(self.cli("list")["total"], 0)
        self.cli("restore", "DOC-1", "--version", "9")
        events = self.cli("log", "DOC-1")["events"]
        self.assertEqual([e["kind"] for e in reversed(events)], [
            "task_created", "task_claimed", "comment", "task_updated", "artifact_published",
            "artifact_published", "task_handed_off", "task_claimed", "task_recovered",
            "task_claimed", "task_finished", "task_updated", "task_updated",
        ])
        self.cli("project", "DOC", "--name", "Documents", "--dir", "", "--version", "1")
        self.assertIsNone(self.cli("projects")["matched_project"])

    def test_pinned_cli(self):
        self.cli("init", "DOC", "Documentation")
        self.cli("init", "APP", "Work")
        self.cli("add", "DOC", "Hidden")
        self.env["LOCAL_TASKS_PROJECT"] = "APP"
        for cmd in [["context", "DOC-1"], ["workspace", "DOC"], ["log", "DOC"], ["add", "DOC", "X"]]:
            self.assertEqual(self.cli(*cmd, success=False)["error"]["code"], "wrong_project")
        self.assertEqual([r["key"] for r in self.cli("projects")["projects"]], ["APP"])
        self.assertEqual(self.cli("config")["mcpServers"]["local-tasks"]["args"][-2:], ["APP", "mcp"])

    def test_portable_package_and_source_paths(self):
        self.cli("init", "APP", "Local")
        self.assertIn(str(self.path), self.cli("config", "APP")["mcpServers"]["local-tasks"]["args"])
        copy = self.cwd / "standalone" / "local-tasks"
        with ZipFile(build(self.cwd)) as package:
            for member in package.namelist():
                self.assertEqual(package.getinfo(member).date_time, (1980, 1, 1, 0, 0, 0))
                self.assertTrue(member.startswith("local-tasks/"))
                self.assertNotIn("..", Path(member).parts)
                self.assertNotIn(".sqlite", member)
                self.assertNotIn("__pycache__", member)
                self.assertNotIn(".codex-agents", member)
            package.extractall(copy.parent)
        env = {**self.env, "HOME": str(self.cwd)}
        del env["LOCAL_TASKS_HOME"]
        def run(*args):
            raw = subprocess.check_output([sys.executable, str(copy/"run.py"), *args],
                                          env=env, cwd=self.cwd, timeout=10)
            return json.loads(raw)
        run("init", "S", "Standalone")
        spec = run("config", "S")["mcpServers"]["local-tasks"]
        self.assertIn(str(self.cwd/".local-tasks/projects/S/tasks.sqlite3"), spec["args"])
        client = self.client(spec)
        client.start()
        self.assertEqual(client.call("create_task", title="Task")["key"], "S-1")
        self.assertEqual(self.cli("list", "APP")["total"], 0)

    def test_explicit_database_never_initialized_on_read(self):
        import sqlite3
        from contextlib import closing
        empty = self.cwd / "empty file"
        foreign = self.cwd / "other.sqlite3"
        empty.touch()
        with closing(sqlite3.connect(foreign)) as db:
            db.execute("PRAGMA application_id=1234")
        for file in (empty, foreign):
            data = file.read_bytes()
            for command in ("workspace", "config", "mcp", "projects"):
                self.cli("--db", str(file), command, success=False)
                self.assertEqual(file.read_bytes(), data)
            self.env["LOCAL_TASKS_DB"] = str(file)
            self.cli("list", success=False)
            del self.env["LOCAL_TASKS_DB"]
            self.assertEqual(file.read_bytes(), data)

    def test_cli_utf8_after_commit_and_on_error(self):
        self.env["PYTHONIOENCODING"] = "cp1252"
        self.cli("init", "APP", "Example")
        title = "Design 🧩"
        task = self.cli("add", "APP", title, "--pretty")
        self.assertEqual(task["title"], title)
        self.assertEqual(self.cli("list", "APP")["total"], 1)
        asset = self.cli("publish", task["key"], "--version", str(task["version"]),
                         "--name", "example.txt", "--text", title)
        missing = self.cwd / "🧩" / "copy.txt"
        result = self.cli("read", asset["id"], "--project", "APP", "--out", str(missing), success=False)
        self.assertEqual(result["error"]["code"], "storage")
        self.assertIn("🧩", result["error"]["message"])

    def test_cli_utf8_office_exports(self):
        self.env["PYTHONIOENCODING"] = "ascii"
        snapshot = self.cli("office", "--demo")
        output = subprocess.check_output([sys.executable, str(ROOT/"tasks"), "office", "--demo", "--markdown"],
                                         cwd=self.cwd, env=self.env, encoding="utf-8", timeout=20)
        lines = output.splitlines()
        self.assertEqual((lines[0], lines[-1]), ("```team-dashboard", "```"))
        self.assertEqual(json.loads("\n".join(lines[1:-1]))["links"], snapshot["links"])
        self.assertEqual(len(snapshot["links"]), 10)

    def test_office_demo_has_no_access_to_real_web(self):
        self.cli("init", "WEB", "Live project")
        self.cli("add", "WEB", "Internal task")
        sample = self.cli("office", "--demo")
        self.assertEqual(sample["project"], "Order checkout")
        self.assertEqual(len(sample["tasks"]), 9)
        self.assertEqual(len(sample["links"]), 10)
        actual = self.cli("office", "WEB")
        self.assertEqual([t["title"] for t in actual["tasks"]], ["Internal task"])
        self.assertEqual(self.cli("office", "WEB", "--demo", success=False)["error"]["code"], "invalid")

    def test_replaced_area_with_pending_wal_is_not_checkpointed_by_old_agent(self):
        self.cli("init", "APP", "First")
        self.cli("add", "APP", "Original")
        old = self.agent("worker")
        self.assertEqual(old.call("workspace")["cursor"], 2)
        self.cli("backup", "copy.db", "--project", "APP")
        self.path.write_bytes((self.cwd / "copy.db").read_bytes())
        script = """
import sqlite3, os, sys
db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA journal_mode=WAL")
db.execute("UPDATE tasks SET title='After replacement'")
db.commit()
os._exit(0)
"""
        subprocess.run([sys.executable, "-B", "-c", script, str(self.path)], env=self.env,
                       cwd=self.cwd, check=True, timeout=10)
        wal = Path(str(self.path) + "-wal")
        before = self.path.read_bytes(), wal.read_bytes()
        self.assertGreater(len(before[1]), 32)
        for method in ("workspace", "claim_task"):
            self.assertEqual(old.call(method)["error"]["code"], "wrong_project")
            self.assertEqual((self.path.read_bytes(), wal.read_bytes()), before)
        self.assertEqual(self.cli("workspace", "APP")["ready"][0]["title"], "After replacement")

    def test_refused_database_with_pending_wal_is_not_checkpointed(self):
        """Abrupt exit leaves committed frames that a read-write open would flush on close."""
        script = """
import os, sqlite3, sys
from pathlib import Path
file, mode, source = sys.argv[1:]
db = sqlite3.connect(file)
db.execute("PRAGMA journal_mode=WAL")
if mode == "foreign":
    db.execute("CREATE TABLE other(x)")
    db.execute("INSERT INTO other VALUES(1)")
else:
    db.executescript((Path(source) / "schema.sql").read_text(encoding="utf-8"))
    if mode == "wrong":
        db.executescript((Path(source) / "agent.sql").read_text(encoding="utf-8"))
    db.execute("INSERT INTO projects VALUES('B','Other',NULL,'blue',0,1,'t','t')")
db.commit()
os._exit(0)
"""
        for mode, code in (("foreign", "storage"), ("old", "migration_required"), ("wrong", "wrong_project")):
            with self.subTest(mode=mode):
                file = self.cwd / (mode + ".sqlite3")
                subprocess.run([sys.executable, "-B", "-c", script, str(file), mode, str(PLUGIN/"local_tasks")],
                               env=self.env, check=True, timeout=10)
                wal = Path(str(file) + "-wal")
                before = file.read_bytes(), wal.read_bytes()
                self.assertGreater(len(before[1]), 32)
                response = self.cli("--db", str(file), "--project", "A", "workspace", success=False)
                self.assertEqual(response["error"]["code"], code)
                self.assertEqual((file.read_bytes(), wal.read_bytes()), before)
