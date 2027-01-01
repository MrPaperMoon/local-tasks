"""The project boundary is checked in every read and write transaction."""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .model import (EVENTS, NOT_READY, PRIORITIES, PROJECT_FIELDS, V2_TABLES,
                    PROJECTS, STATUSES, TASK_FIELDS, TASKS, TrackerError, boolean, choice,
                    default_root, directory_path, encode, identifier, integer, invalid,
                    now, record, string, validate)
from .artifacts import Artifacts
from .relations import Relations
from .storage import database_file, inspect_database
from .workflow import HISTORY, Workflow, state_of


def _task_keys(values):
    if values is None:
        return []
    if not isinstance(values, list):
        invalid("Provide a list of task keys.")
    return [identifier(ref, task=True) for ref in values]


def _creation_request(db, scope, fields, dependencies, parent, related):
    """Compare the original inputs, never a task's mutable current fields."""
    db.execute("""CREATE TABLE IF NOT EXISTS task_creations (
        project TEXT NOT NULL REFERENCES projects(key),
        actor TEXT NOT NULL,
        request_id TEXT NOT NULL,
        fingerprint BLOB NOT NULL,
        task TEXT NOT NULL REFERENCES tasks(key),
        PRIMARY KEY (project, actor, request_id)
    )""")
    # Link order does not matter. Tags keep their display order after normalization.
    payload = dict(fields, depends_on=sorted(dependencies), parent=parent, related_to=sorted(related))
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                            separators=(",", ":")).encode("utf-8")).digest()
    match = db.execute("""SELECT fingerprint,task FROM task_creations
                          WHERE project=? AND actor=? AND request_id=?""", scope).fetchone()
    if match and match["fingerprint"] != fingerprint:
        raise TrackerError("conflict", "This request ID was already used with different task details.")
    return fingerprint, match["task"] if match else None


class Tracker(Workflow, Artifacts, Relations):
    def __init__(self, path=None, actor=None, *, project=None, create=True):
        self.project = identifier(project) if project is not None else None
        if path is None:
            create = False
            path = os.environ.get("LOCAL_TASKS_DB")
            if not path:
                key = self.project or os.environ.get("LOCAL_TASKS_PROJECT")
                if not key:
                    raise TrackerError("unbound", "Select a project or a project database file.")
                self.project = identifier(key)
                path = default_root() / "projects" / self.project / "tasks.sqlite3"
        file = Path(path).expanduser().absolute()
        if file.is_symlink():
            raise TrackerError("storage", "Use a project database file that is not a symbolic link.")
        if (self.project or not create) and not file.is_file():
            raise TrackerError("not_found", "Project file not found.")
        self.path = file.parent.resolve() / file.name
        self.actor = string(actor or os.environ.get("LOCAL_TASKS_ACTOR") or getpass.getuser(),
                            "Author", 80)
        new_file = False
        if create and not self.project:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                self.path.touch(mode=0o600, exist_ok=False)
                new_file = True
            except FileExistsError:
                pass
        self._identity = database_file(self.path)
        self.area_id = None
        if new_file:
            self._initialize()
        else:
            with inspect_database(self.path) as (db, version):
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if version == 1 and {"projects", "tasks", "events"} <= tables:
                    raise TrackerError("migration_required", "This is a v1 database. Run tasks migrate first.")
                if version != 2 or not V2_TABLES <= tables:
                    raise TrackerError("storage", "Unrecognized database schema.")
                self._check_project(db)

    def _check_file(self):
        """Identity stays stable across edits, but changes if the file is replaced."""
        if self.path.resolve() != self.path or not os.path.samestat(
                self._identity, database_file(self.path)):
            raise TrackerError("wrong_project", "The database file was replaced. Reopen the project.")

    def storage_identity(self):
        """Check the file and the area before serving even metadata-only HTTP requests."""
        self._check_file()
        with inspect_database(self.path) as (db, _):
            self._check_project(db)
        return self._identity.st_dev, self._identity.st_ino, self.area_id

    def _connect(self):
        # Even closing a read-write connection can flush another area's WAL
        # after an in-place restore. Keep the in-transaction check as well.
        if self.area_id and self.path.with_name(self.path.name + "-wal").exists():
            self.storage_identity()
        else:
            self._check_file()
        conn = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True,
                               timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.create_function("fold", 1, str.casefold, deterministic=True)
        conn.create_function("has_tag", 2, lambda text, tag: any(
            item.casefold() == tag for item in json.loads(text)), deterministic=True)
        return conn

    def _check_project(self, db):
        area = db.execute("SELECT hex(identity) FROM area WHERE singleton=1").fetchone()
        if not area or len(area[0]) != 32 or (self.area_id and area[0] != self.area_id):
            raise TrackerError("wrong_project", "The workspace has changed. Reopen the project.")
        self.area_id = area[0]
        rows = db.execute("SELECT key FROM projects LIMIT 2").fetchall()
        if len(rows) > 1 or (self.project and (not rows or rows[0][0] != self.project)):
            raise TrackerError("wrong_project", "The file does not match the selected project.")
        if rows and not self.project:
            self.project = identifier(rows[0][0])

    def _initialize(self):
        """Only the process that exclusively created the file may initialize it."""
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            for filename in ("schema.sql", "agent.sql"):
                sql = Path(__file__).with_name(filename).read_text(encoding="utf-8")
                # executescript would commit the transaction between the two schemas.
                for statement in sql.split(";"):
                    if statement.strip():
                        db.execute(statement)
            self._check_project(db)
            db.commit()

    @contextmanager
    def _db(self, write=False):
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._check_project(db)
            yield db
            db.commit()
        except sqlite3.IntegrityError as exc:
            if "projects.directory" in str(exc):
                raise TrackerError("conflict", "This directory is already linked to a project.") from exc
            if "projects.key" in str(exc):
                raise TrackerError("conflict", "A project with this key already exists.") from exc
            raise
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):
                raise TrackerError("busy", "The database is busy. Try again.") from exc
            raise
        finally:
            db.close()  # rolls back any unfinished transaction

    def _actor(self, actor):
        return self.actor if actor is None else string(actor, "Author", 80)

    @staticmethod
    def _get(db, key, task=False):
        query = TASKS + " WHERE t.key=?" if task else "SELECT * FROM projects WHERE key=?"
        row = db.execute(query, (key,)).fetchone()
        if not row:
            raise TrackerError("not_found", f"Key {key} not found.")
        return record(row)

    def _active_project(self, db, key):
        project = self._get(db, key)
        if project["archived"]:
            raise TrackerError("archived", f"Restore project {key} from the archive first.")
        return project

    @staticmethod
    def _event(db, project, task, actor, kind, data, timestamp):
        if task:
            snapshot = db.execute("SELECT t.status, t.version, " + NOT_READY +
                                  " AS blocked_by FROM tasks t WHERE t.key=?", (task,)).fetchone()
            data = {**data, "version": snapshot["version"], "state": state_of(snapshot)}
        cursor = db.execute(
            "INSERT INTO events(project,task,actor,kind,data,created_at) VALUES(?,?,?,?,?,?)",
            (project, task, actor, kind, encode(data), timestamp))
        return cursor.lastrowid

    def create_project(self, key, name, *, directory="", color="violet", actor=None):
        key, actor = identifier(key), self._actor(actor)
        fields = validate(dict(name=name, directory=directory, color=color), PROJECT_FIELDS)
        with self._db(write=True) as db:
            if self.project is not None or db.execute("SELECT 1 FROM projects").fetchone():
                raise TrackerError("conflict", "This workspace already has a project. Create a separate workspace.")
            stamp = now()
            db.execute("""INSERT INTO projects(key,name,directory,color,created_at,updated_at)
                          VALUES(:key,:name,:directory,:color,:stamp,:stamp)""",
                       dict(fields, key=key, stamp=stamp))
            self._event(db, key, None, actor, "project_created", {"name": fields["name"]}, stamp)
            item = self._get(db, key)
        self.project = key
        return item

    @staticmethod
    def _projects(db, include_archived):
        where = "" if include_archived else " WHERE p.archived=0"
        return [record(row) for row in db.execute(
            PROJECTS + where + " GROUP BY p.key ORDER BY p.rowid")]

    def list_projects(self, directory="", include_archived=False):
        directory = directory_path(directory)
        with self._db() as db:
            projects = self._projects(db, boolean(include_archived))
        result = {"projects": projects}
        if directory:
            matches = [p for p in projects if p["directory"] and not p["archived"]
                       and os.path.commonpath([p["directory"], directory]) == p["directory"]]
            best = max(matches, key=lambda p: len(p["directory"]), default=None)
            result["matched_project"] = best["key"] if best else None
        return result

    def create_task(self, project, title, *, description="", status="todo", priority="normal",
                    assignee="", tags=None, due="", depends_on=None, request_id=None,
                    parent=None, related_to=None, actor=None):
        project, actor = identifier(project), self._actor(actor)
        if status != "todo":
            invalid("New tasks start in the queue. Use claim_task to start work.")
        dependencies = _task_keys(depends_on)
        parent = identifier(parent, task=True) if parent is not None else None
        related = _task_keys(related_to)
        if request_id is not None:
            request_id = string(request_id, "Request ID", 128)
        fields = validate(dict(title=title, description=description, status=status, priority=priority,
                               assignee=assignee, tags=[] if tags is None else tags, due=due), TASK_FIELDS)
        with self._db(write=True) as db:
            if request_id is not None:
                scope = project, actor, request_id
                fingerprint, original = _creation_request(db, scope, fields, dependencies, parent, related)
                if original:
                    return {**self._get(db, original, True), "replayed": True}
            self._active_project(db, project)
            # Numbers are never recycled. Archiving does not remove rows.
            number = db.execute("SELECT coalesce(max(number),0)+1 FROM tasks WHERE project=?",
                                (project,)).fetchone()[0]
            key, stamp = f"{project}-{number}", now()
            db.execute("""INSERT INTO tasks(key,project,number,title,description,status,priority,
                         assignee,tags,due,created_by,created_at,updated_at)
                         VALUES(:key,:project,:number,:title,:description,:status,:priority,
                         :assignee,:tags,:due,:actor,:stamp,:stamp)""",
                       dict(fields, key=key, project=project, number=number, tags=encode(fields["tags"]),
                            actor=actor, stamp=stamp))
            if request_id is not None:
                db.execute("""INSERT INTO task_creations(project,actor,request_id,fingerprint,task)
                              VALUES(?,?,?,?,?)""", (*scope, fingerprint, key))
            item = self._get(db, key, True)
            for ref in dependencies:
                self._add_edge(db, item, ref, "", actor, stamp)
            self._event(db, project, key, actor, "task_created", fields, stamp)
            for ref in dependencies:
                self._edge_event(db, item, ref, "", actor, stamp, "dependency_added")
            self._initial_relations(db, item, parent, related, actor, stamp)
            result = self._get(db, key, True)
            if request_id is not None:
                result["replayed"] = False
            return result

    def _update(self, db, current, version, fields, actor, kind, details=None):
        # Called under BEGIN IMMEDIATE, so the checked version cannot change mid-edit.
        task = "project" in current
        key = current["key"]
        self._check_version(current, version)
        if current["archived"] and fields != {"archived": False}:
            raise TrackerError("archived", f"Restore {key} from the archive first.")
        changed = {k: v for k, v in fields.items() if current[k] != v}
        if not changed and not details:
            return current
        # Column names come exclusively from PROJECT_FIELDS or TASK_FIELDS.
        columns = "".join(f"{k}=?, " for k in changed)
        values = [encode(v) if k == "tags" else v for k, v in changed.items()]
        stamp = now()
        table = "tasks" if task else "projects"
        db.execute(f"UPDATE {table} SET {columns}version=version+1, updated_at=? WHERE key=?",
                   (*values, stamp, key))
        changes = {k: [current[k], v] for k, v in changed.items()}
        self._event(db, current.get("project", key), key if task else None, actor,
                    kind, {"changes": changes, **(details or {})}, stamp)
        return self._get(db, key, task)

    def update_project(self, key, version, *, actor=None, **fields):
        key = identifier(key)
        fields = validate(fields, PROJECT_FIELDS)
        with self._db(write=True) as db:
            return self._update(db, self._get(db, key), version, fields,
                                self._actor(actor), "project_updated")

    def update_task(self, key, version, *, actor=None, **fields):
        key, actor = identifier(key, task=True), self._actor(actor)
        fields = validate(fields, TASK_FIELDS)
        with self._db(write=True) as db:
            task = self._get(db, key, True)
            self._active_project(db, task["project"])
            self._check_version(task, version)
            if "status" in fields and fields["status"] != task["status"]:
                self._unblocked(task)
                invalid("Use claim_task, report_task, release_task or reopen_task to change the task status.")
            self._owner(task, actor)
            if "assignee" in fields and task["assignee"] != fields["assignee"]:
                if task["status"] != "todo" or task["assignee"]:
                    invalid("Use report_task or release_task to transfer work.")
            if fields.get("archived") and (task["status"] in ("in_progress", "review")
                                           or task["awaiting_handoff"]):
                invalid("Finish or release the task first.")
            self._guard_parent(db, task, fields)
            return self._update(db, task, version, fields, actor, "task_updated")

    def reopen_task(self, key, version, reason, *, actor=None):
        key, actor = identifier(key, task=True), self._actor(actor)
        reason = string(reason, "Reason", 2000, multiline=True)
        with self._db(write=True) as db:
            task = self._writable(db, key, version)
            self._check_reopen(db, task)
            fields = {"status": "todo", "assignee": ""}
            item = self._update(db, task, version, fields, actor, "task_reopened", {"reason": reason})
            self._notify_dependents(db, item, actor, item["updated_at"])
            return item

    def add_comment(self, key, text, *, actor=None):
        key, actor = identifier(key, task=True), self._actor(actor)
        text = string(text, "Comment", 8000, multiline=True)
        with self._db(write=True) as db:
            task = self._get(db, key, True)
            self._active_project(db, task["project"])
            if task["archived"]:
                raise TrackerError("archived", "This task is archived.")
            stamp = now()
            # Appends do not invalidate concurrent edits to task fields.
            event_id = self._event(db, task["project"], key, actor, "comment", {"text": text}, stamp)
            db.execute("UPDATE tasks SET updated_at=? WHERE key=?", (stamp, key))
            return record(db.execute(EVENTS + " WHERE e.id=?", (event_id,)).fetchone())

    def get_task(self, key):
        return self.get_context(key, limit=30)

    def list_tasks(self, project=None, *, status=None, priority=None, assignee=None,
                   tag=None, query=None, archived=False, ready=None, blocked=None, limit=50, offset=0):
        integer(limit, "limit", 1, 200)
        integer(offset, "offset", 0)
        tests, args = ["t.archived=?"], [boolean(archived)]
        if project is not None:
            project = identifier(project)
            tests.append("t.project=?")
            args.append(project)
        else:
            tests.append("p.archived=0")
        for column, value, allowed in (("status", status, STATUSES), ("priority", priority, PRIORITIES)):
            if value is not None:
                tests.append(f"t.{column}=?")
                args.append(choice(value, allowed))
        if blocked is not None:
            tests.append(NOT_READY if boolean(blocked) else "NOT " + NOT_READY)
        if ready is not None:
            available = "(p.archived=0 AND t.archived=0 AND t.status='todo' AND NOT " + NOT_READY + ")"
            tests.append(available if boolean(ready) else "NOT " + available)
        if assignee is not None:
            tests.append("fold(t.assignee)=?")
            args.append(string(assignee, "Assignee", 80, empty=True).casefold())
        if tag is not None:
            tests.append("has_tag(t.tags, ?)")
            args.append(string(tag, "Tag", 32).casefold())
        if query is not None:
            tests.append("instr(fold(t.key||' '||t.title||' '||t.description||' '||t.tags), ?)>0")
            args.append(string(query, "Search query", 240, empty=True).casefold())
        where = " WHERE " + " AND ".join(tests)
        with self._db() as db:
            if project is not None:
                self._get(db, project)
            total = db.execute("SELECT count(*) FROM tasks t JOIN projects p ON p.key=t.project"
                               + where, args).fetchone()[0]
            rows = db.execute(TASKS + where + " ORDER BY t.updated_at DESC, t.rowid DESC LIMIT ? OFFSET ?",
                              (*args, limit, offset))
            tasks = [record(row) for row in rows]
            for task in tasks:
                task.pop("description")
            return {"tasks": tasks, "total": total,
                    "next_offset": offset + limit if offset + limit < total else None}

    def list_events(self, project=None, *, key=None, after=None, before=None, limit=50):
        integer(limit, "limit", 1, 200)
        tests, args = [], []
        if project is not None:
            tests.append("e.project=?")
            args.append(identifier(project))
        if key is not None:
            key = identifier(key, task=True)
            tests.append(HISTORY)
            args.extend((key, key))
        if after is not None:
            tests.append("e.id>?")
            args.append(integer(after, "after", 0))
        if before is not None:
            tests.append("e.id<?")
            args.append(integer(before, "before"))
        where = " WHERE " + " AND ".join(tests) if tests else ""
        order = "ASC" if after is not None else "DESC"
        with self._db() as db:
            if project is not None:
                self._get(db, identifier(project))
            if key is not None:
                self._get(db, key, True)
            rows = db.execute(EVENTS + where + f" ORDER BY e.id {order} LIMIT ?", (*args, limit+1))
            items = [record(row) for row in rows]
            return {"events": items[:limit], "has_more": len(items) > limit}

    def board(self, revision=None):
        """Consistent UI snapshot. Polls with an unchanged revision read only the last event ID."""
        with self._db() as db:
            current = db.execute("SELECT coalesce(max(id),0) FROM events").fetchone()[0]
            if str(current) == revision:
                return None
            tasks = []
            for row in db.execute(TASKS + " ORDER BY t.number"):
                task = record(row)
                task.pop("description")
                task["state"] = state_of(task)
                tasks.append(task)
            edges = db.execute("SELECT * FROM dependencies ORDER BY task,requires")
            return {"revision": current, "project": self._projects(db, True)[0],
                    "tasks": tasks, "dependencies": [dict(row) for row in edges]}

    def backup(self, destination):
        path = Path(destination).expanduser().absolute()
        with self._db() as source:
            if any(os.path.lexists(str(path) + ext) for ext in ("-wal", "-shm", "-journal")):
                raise TrackerError("conflict", "A journal already exists for the destination file.")
            try:
                path.touch(exist_ok=False, mode=0o600)
            except FileExistsError:
                raise TrackerError("conflict", "Choose a new file for the backup.")
            try:
                with closing(sqlite3.connect(path)) as target:
                    source.backup(target)
                    # A detached copy can be used independently at the original path.
                    target.execute("UPDATE area SET identity=randomblob(16)")
                    target.commit()
            except Exception:
                path.unlink(missing_ok=True)
                raise
        return {"project": self.project, "path": str(path)}
