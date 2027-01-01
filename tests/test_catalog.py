import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from local_tasks.catalog import Catalog
from local_tasks.store import Tracker, TrackerError
from tests import PLUGIN


SCHEMA = (PLUGIN / "local_tasks" / "schema.sql").read_text(encoding="utf-8")
AGENT = (PLUGIN / "local_tasks" / "agent.sql").read_text(encoding="utf-8")


class CatalogTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "Café workspaces #%"
        self.catalog = Catalog(self.root)
        self.projects = self.root / "projects"
        self.source = self.base / ("Résumé source #%.db" if os.name == "nt" else "Résumé source #?%.db")

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(TrackerError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_isolated_files_and_metadata_only(self):
        a = self.catalog.create("a", "First", actor="Zoë")
        b = self.catalog.create("b", "Second")
        first, second = self.catalog.open("a", actor="André"), self.catalog.open("b")
        self.assertEqual(first.path, (self.projects / "A" / "tasks.sqlite3").resolve())
        self.assertNotEqual(first.path, second.path)
        self.assertEqual(first.project, "A")
        self.assertEqual(first.create_task("A", "Internal work")["key"], "A-1")
        self.assertEqual(second.create_task("B", "Other work")["key"], "B-1")
        self.assertEqual([e["actor"] for e in first.list_events(after=0)["events"]],
                         ["Zoë", "André"])
        self.assertEqual([t["key"] for t in second.list_tasks()["tasks"]], ["B-1"])
        with self.assertRaises(TrackerError):
            second.get_task("A-1")
        self.assertEqual(self.catalog.list(), {"projects": [a, b], "matched_project": None})
        self.assertEqual(set(a), {"key", "name", "directory", "color", "archived",
                                  "version", "created_at", "updated_at"})
        self.assertEqual(list(self.root.iterdir()), [self.projects])

    def test_longest_active_binding_and_archive(self):
        path = str(self.base)
        nested = str(self.base / "src")
        self.catalog.create("A", "First", directory=path)
        self.catalog.create("B", "Second", directory=nested)
        self.assertEqual(self.catalog.list(nested + "/child")["matched_project"], "B")
        self.assertEqual(self.catalog.list(nested + "-old")["matched_project"], "A")
        self.assertIsNone(self.catalog.list(path + "-old")["matched_project"])
        self.error("invalid", self.catalog.list, "relative")
        self.error("invalid", self.catalog.list, include_archived=1)
        self.catalog.update("b", 1, archived=True, actor="Renée")
        self.assertEqual(self.catalog.open("B").list_events()["events"][0]["actor"], "Renée")
        self.assertEqual(self.catalog.list(nested, True)["matched_project"], "A")
        self.assertEqual([p["key"] for p in self.catalog.list()["projects"]], ["A"])
        self.error("conflict", self.catalog.create, "b", "Taken")
        self.error("conflict", self.catalog.create, "c", "Taken", directory=nested + "/.")
        self.error("conflict", self.catalog.update, "a", 1, directory=nested)
        self.error("conflict", self.catalog.update, "B", 1, archived=False)
        self.catalog.update("B", 2, archived=False)
        self.catalog.update("B", 3, directory="")
        self.assertEqual(self.catalog.update("A", 1, directory=nested)["directory"], nested)

    def test_no_implicit_creation_or_path_traversal(self):
        for key in ("..", "A/B", "a-1", "../X", str(self.base), "\u0410\u0411\u0412"):
            self.error("invalid", self.catalog.open, key)
            self.error("invalid", self.catalog.update, key, 1, name="Invalid")
            self.error("invalid", self.catalog.create, key, "Invalid")
        self.assertEqual(self.catalog.list()["projects"], [])
        self.error("not_found", self.catalog.open, "NEW")
        self.error("not_found", self.catalog.update, "NEW", 1, name="Missing")
        self.assertFalse(self.root.exists())
        self.error("invalid", self.catalog.create, "A", "")
        self.assertFalse((self.projects / "A").exists())

    def test_verify_before_constructing_tracker(self):
        folder = self.projects / "A"
        folder.mkdir(parents=True)
        path = folder / "tasks.sqlite3"
        with patch("local_tasks.catalog.Tracker") as constructor:
            self.error("not_found", self.catalog.open, "A")
            self.assertFalse(path.exists())
            path.touch()
            self.error("storage", self.catalog.open, "A")
            self.assertEqual(path.read_bytes(), b"")
            with closing(sqlite3.connect(path)) as db:
                db.executescript(SCHEMA)
                self.error("storage", self.catalog.open, "A")
                db.execute("PRAGMA user_version=2")
                self.error("storage", self.catalog.open, "A")
                db.executescript(AGENT)
                self.error("wrong_project", self.catalog.open, "A")
                db.execute("DROP INDEX only_project")
                for key in ("B", "A"):
                    db.execute("INSERT INTO projects VALUES(?,'Project',NULL,'blue',0,1,'','')",
                               (key,))
                    db.commit()
                    self.error("wrong_project", self.catalog.open, "A")
            constructor.assert_not_called()

    @unittest.skipIf(os.name == "nt", "Symbolic link creation requires privileges on Windows")
    def test_reject_links_at_each_level_and_sqlite_sidecars(self):
        self.catalog.create("A", "First")
        folder = self.projects / "A"
        db = folder / "tasks.sqlite3"
        for path in (self.root, self.projects, folder, db):
            with self.subTest(path=path):
                original = path.rename(self.base / "other")
                path.symlink_to(original)
                self.error("storage", self.catalog.open, "A")
                self.error("storage", self.catalog.list)
                path.unlink()
                original.rename(path)
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = folder / (db.name + suffix)
            if sidecar.exists():
                sidecar.rename(self.base / sidecar.name)
            sidecar.symlink_to(self.base / "missing")
            self.error("storage", self.catalog.open, "A")
            sidecar.unlink()
        os.link(db, self.base / "alias")
        self.error("storage", self.catalog.open, "A")

    def test_concurrent_key_and_binding_conflicts(self):
        def race(fn):
            def run(n):
                try:
                    fn(Catalog(self.root), n)
                    return True
                except TrackerError as exc:
                    self.assertEqual(exc.code, "conflict")
                    return False
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(sum(pool.map(run, range(8))), 1)

        race(lambda c, n: c.create("A", str(n)))
        race(lambda c, n: c.create(f"B{n}", "B", directory=str(self.base)))
        for n in range(8):
            self.catalog.create(f"C{n}", "C")
        race(lambda c, n: c.update(f"C{n}", 1, directory=str(self.base / "nested")))
        self.assertEqual(len(self.catalog.list()["projects"]), 10)

    def legacy(self, path=None):
        db = sqlite3.connect(path or self.source)
        self.addCleanup(db.close)
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        for key, archived in (("A", 0), ("B", 1)):
            db.execute("INSERT INTO projects VALUES(?,?,?,'blue',?,3,'t1','t2')",
                       (key, f"Project {key}", str(self.base / key), archived))
            db.execute("""INSERT INTO tasks VALUES(?,?,4,?,?,'done','high','Zoë','[]','',
                          'André',?,7,'t3','t4')""",
                       (f"{key}-4", key, f"Task {key}", f"secret-{key}", archived))
        db.executemany("INSERT INTO events VALUES(?,?,?,'André',?,?,'t5')", [
            (1, "A", None, "project_created", "{}"),
            (4, "B", None, "project_created", "{}"),
            (7, "B", "B-4", "task_created", "{}"),
            (13, "A", "A-4", "task_created", "{}"),
            (42, "B", "B-4", "comment", '{"text":"Private note B"}'),
        ])
        db.commit()
        return db

    def test_migration_preserves_rows_ids_and_active_wal(self):
        legacy = self.legacy()
        legacy.execute("ANALYZE")
        wal = Path(str(self.source) + "-wal")
        before = self.source.read_bytes(), wal.read_bytes()
        self.assertEqual(self.catalog.migrate(self.source),
                         {"projects": ["A", "B"], "tasks": 2, "events": 5})
        self.assertEqual(before, (self.source.read_bytes(), wal.read_bytes()))
        for key, other in (("A", "B"), ("B", "A")):
            tracker = self.catalog.open(key)
            with closing(sqlite3.connect(tracker.path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
                for table in ("projects", "tasks", "events"):
                    field = "key" if table == "projects" else "project"
                    old = legacy.execute(f"SELECT * FROM {table} WHERE {field}=? ORDER BY rowid",
                                         (key,)).fetchall()
                    new = db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                    self.assertEqual(new, old)
            for file in tracker.path.parent.iterdir():
                self.assertNotIn(f"secret-{other}".encode(), file.read_bytes())
        self.assertEqual(self.catalog.open("A").create_task("A", "Next")["key"], "A-5")
        self.assertEqual(self.catalog.open("B").get_task("B-4")["comments"], 1)
        self.error("conflict", self.catalog.migrate, self.source)

    def test_migration_uses_one_snapshot_across_projects(self):
        db = self.legacy()

        def open_while_writing(path):
            if path.parent.name == "B":
                db.execute("UPDATE tasks SET title='New title' WHERE project='B'")
                db.commit()
            return Tracker(path)

        with patch("local_tasks.catalog.Tracker", side_effect=open_while_writing):
            self.catalog.migrate(self.source)
        self.assertEqual(self.catalog.open("B").get_task("B-4")["title"], "Task B")
        written = db.execute("SELECT title FROM tasks WHERE project='B'").fetchone()[0]
        self.assertEqual(written, "New title")

    def test_migration_rejects_corrupt_sources(self):
        self.error("not_found", self.catalog.migrate, self.source)
        self.assertFalse(self.source.exists())
        for n, sql in enumerate((
            "PRAGMA user_version=2",
            "ALTER TABLE events ADD COLUMN hidden TEXT",
            "UPDATE projects SET key='../X' WHERE key='A'",
            "UPDATE tasks SET number=5",
            "UPDATE tasks SET version=0",
            "UPDATE projects SET version=-1 WHERE key='B'",
            "UPDATE events SET id=0 WHERE id=7",
            "UPDATE tasks SET tags='42'",
            "UPDATE tasks SET tags='[1]'",
            "UPDATE events SET data='{'",
            "UPDATE events SET data='[]'",
            "UPDATE tasks SET project='B', key='B-7', number=7 WHERE project='A'",
            "DELETE FROM projects WHERE key='A'",
            "UPDATE events SET project='B' WHERE task='A-4'",
            "UPDATE events SET task='B-99' WHERE task='B-4'",
            "UPDATE events SET project='C' WHERE task IS NULL",
        )):
            with self.subTest(sql=sql):
                path = self.base / f"legacy-{n}.sqlite3"
                db = self.legacy(path)
                db.execute(sql)
                db.commit()
                with self.assertRaises(TrackerError):
                    self.catalog.migrate(path)
                self.assertEqual(self.catalog.list(include_archived=True)["projects"], [])

    def test_no_partial_migration_on_conflicts_or_publish_failure(self):
        self.legacy()
        self.catalog.create("C", "Existing project", directory=str(self.base / "B"))
        self.catalog.update("C", 1, archived=True)
        self.error("conflict", self.catalog.migrate, self.source)
        self.assertFalse((self.projects / "A").exists())
        self.catalog.update("C", 2, archived=False)
        self.catalog.update("C", 3, directory="")
        rename = Path.rename

        def fail_second(path, target):
            if path.name == "B":
                self.assertTrue((self.projects / "A").is_dir())
                raise OSError("Failed to publish project")
            return rename(path, target)

        with patch.object(Path, "rename", fail_second):
            self.error("storage", self.catalog.migrate, self.source)
        self.assertEqual([p.name for p in self.projects.iterdir() if p.is_dir()], ["C"])
        self.catalog.create("B", "Another project")
        self.error("conflict", self.catalog.migrate, self.source)
        self.assertFalse((self.projects / "A").exists())
        self.assertEqual(self.catalog.open("B").list_tasks()["total"], 0)
