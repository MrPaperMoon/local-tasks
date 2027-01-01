"""Discover isolated project databases and split a legacy database into them."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .model import (PROJECT_PATTERN, V2_TABLES, TrackerError, boolean, directory_path,
                    identifier, record)
from .storage import inspect_database, regular_file
from .store import Tracker


_FILENAME = "tasks.sqlite3"
_COLUMNS = {
    "projects": "key,name,directory,color,archived,version,created_at,updated_at",
    "tasks": ("key,project,number,title,description,status,priority,assignee,tags,due,"
              "created_by,archived,version,created_at,updated_at"),
    "events": "id,project,task,actor,kind,data,created_at",
}


def _directory(path, create=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if not create:
            return False
        try:
            path.mkdir(mode=0o700, parents=True)
        except FileExistsError:
            pass  # Another process may have just created it.
        info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise TrackerError("storage", "Use a directory that is not a symbolic link.")
    return True


def _directory_identity(path):
    # A new catalog can be viewed before either directory exists.
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino


@contextmanager
def _lock(folder, write):
    # Hold the same lock across the directory check and the write, even when
    # two processes update different databases. Task operations need no lock.
    if os.name == "nt":
        import msvcrt
        path = folder / ".catalog.lock"
        regular_file(path)
        with path.open("a+b") as guard:
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            yield
        finally:
            os.close(fd)


@contextmanager
def _snapshot(path, version):
    with inspect_database(path) as (db, current):
        if current != version:
            raise TrackerError("storage", f"Expected database schema version {version}.")
        names = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")}
        if ((version == 1 and names != _COLUMNS.keys()) or
                (version == 2 and not V2_TABLES <= names)):
            raise TrackerError("storage", "Unrecognized database schema.")
        yield db


def _legacy_projects(db):
    for table, columns in _COLUMNS.items():
        if [r["name"] for r in db.execute(f"PRAGMA table_info({table})")] != columns.split(","):
            raise TrackerError("storage", "The source database has unexpected columns.")

    projects = {}
    for row in db.execute(f"SELECT {_COLUMNS['projects']} FROM projects ORDER BY key"):
        key, directory = row["key"], row["directory"]
        if (identifier(key) != key or key in projects or
                (directory and directory_path(directory) != directory)):
            raise TrackerError("storage", "The source database contains an invalid project.")
        projects[key] = directory

    invalid_task = db.execute("""
        SELECT 1 FROM tasks t LEFT JOIN projects p ON p.key=t.project
        WHERE p.key IS NULL OR typeof(t.number)!='integer'
           OR t.number NOT BETWEEN 1 AND 999999999999999999
           OR t.key IS NULL OR t.key != t.project || '-' || t.number LIMIT 1
    """).fetchone()
    invalid_event = db.execute("""
        SELECT 1 FROM events e LEFT JOIN projects p ON p.key=e.project
        LEFT JOIN tasks t ON t.key=e.task AND t.project=e.project
        WHERE p.key IS NULL OR (e.task IS NOT NULL AND t.key IS NULL) LIMIT 1
    """).fetchone()
    if invalid_task or invalid_event:
        raise TrackerError("storage", "The source database has broken project, task or event references.")
    return projects


def _legacy_rows(db, table, key):
    field = "key" if table == "projects" else "project"
    rows = db.execute(f"SELECT {_COLUMNS[table]} FROM {table} WHERE {field}=? ORDER BY rowid",
                      (key,))
    for row in rows:
        number = row["id"] if table == "events" else row["version"]
        if type(number) is not int or number < 1:
            raise TrackerError("storage", "The source database contains an invalid version or event ID.")
        try:
            if table == "tasks":
                tags = json.loads(row["tags"])
                if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
                    raise ValueError
            elif table == "events" and not isinstance(json.loads(row["data"]), dict):
                raise ValueError
        except (ValueError, TypeError, RecursionError) as exc:
            raise TrackerError("storage", "Invalid tags or event data.") from exc
        yield row  # Keep the original JSON text, including its exact formatting.


class Catalog:
    def __init__(self, root):
        self.root = Path(root).expanduser().absolute()
        self.projects = self.root / "projects"

    def identity(self):
        folders = (_directory_identity(self.root), _directory_identity(self.projects))
        label = f"local-tasks:2:catalog:{self.root.resolve()}:{folders}"
        return hashlib.sha256(label.encode()).hexdigest()

    def _check_catalog(self, expected):
        if expected is not None and expected != self.identity():
            raise TrackerError("scope_changed", "The storage location changed. Reopen the project catalog.")

    @contextmanager
    def _locked(self, *, write=False, create=False):
        try:
            if not _directory(self.root, create) or not _directory(self.projects, create):
                yield False
                return
            with _lock(self.projects, write):
                yield True
        except (OSError, sqlite3.Error) as exc:
            raise TrackerError("storage", "Could not read or save the project.") from exc

    def _metadata(self, key):
        folder = self.projects / key
        if not _directory(folder):
            raise TrackerError("not_found", f"Project {key} not found.")
        with _snapshot(folder / _FILENAME, 2) as db:
            rows = db.execute(f"SELECT {_COLUMNS['projects']} FROM projects LIMIT 2").fetchall()
            if len(rows) != 1 or rows[0]["key"] != key:
                raise TrackerError("wrong_project", f"This database does not belong to project {key}.")
            return record(rows[0])

    def _all(self):
        for entry in sorted(self.projects.iterdir()):
            if re.fullmatch(PROJECT_PATTERN, entry.name):
                yield self._metadata(entry.name)

    def _open(self, key, actor):
        self._metadata(key)  # Tracker can initialize a new file, so verify before constructing it.
        return Tracker(self.projects / key / _FILENAME, actor, project=key)

    def open(self, key, actor=None):
        key = identifier(key)
        with self._locked():
            return self._open(key, actor)

    def list(self, directory="", include_archived=False):
        directory = directory_path(directory)
        include_archived = boolean(include_archived)
        with self._locked() as exists:
            if not exists:
                return {"projects": [], "matched_project": None}
            projects = [p for p in self._all() if include_archived or not p["archived"]]
        matches = (p for p in projects if directory and p["directory"] and not p["archived"]
                   and Path(directory).is_relative_to(p["directory"]))
        best = max(matches, key=lambda p: len(p["directory"]), default=None)
        return {"projects": projects, "matched_project": best["key"] if best else None}

    def _check_directories(self, directories, *, exclude=None):
        bound = [d for d in directories if d]
        if not bound:
            return
        paths = set(bound)
        if len(paths) != len(bound) or any(
                p["directory"] in paths and p["key"] != exclude for p in self._all()):
            raise TrackerError("conflict", "This directory is already linked to a project.")

    def _check_key(self, key):
        if _directory(self.projects / key):
            raise TrackerError("conflict", f"Project {key} already exists.")

    @contextmanager
    def _stage(self, projects):
        for key in projects:
            self._check_key(key)
        self._check_directories(projects.values())
        with tempfile.TemporaryDirectory(dir=self.projects, prefix=".incoming-") as temp:
            staging = Path(temp)
            yield staging
            # Readers hold a shared lock. If a rename fails, put already
            # published directories back inside the temporary tree before unlock.
            with ExitStack() as rollback:
                for key in projects:
                    self._check_key(key)
                    target = (staging / key).rename(self.projects / key)
                    rollback.callback(target.replace, staging / key)
                rollback.pop_all()

    def create(self, key, name, *, directory="", color="violet", actor=None, catalog_id=None):
        key = identifier(key)
        projects = {key: directory_path(directory)}
        # A tab may have waited for a request body or a CLI command may have
        # been saved before the directory changed. Check again at the write.
        existing = catalog_id is not None and self.projects.is_dir()
        self._check_catalog(catalog_id)
        with self._locked(write=True, create=True):
            if existing:  # First initialization creates the two directories itself.
                self._check_catalog(catalog_id)
            with self._stage(projects) as staging:
                tracker = Tracker(staging / key / _FILENAME, actor)
                return tracker.create_project(key, name, directory=directory, color=color, actor=actor)

    def update(self, key, version, *, actor=None, **fields):
        key = identifier(key)
        with self._locked(write=True):
            tracker = self._open(key, actor)
            if "directory" in fields:
                self._check_directories([directory_path(fields["directory"])], exclude=key)
            return tracker.update_project(key, version, actor=actor, **fields)

    def migrate(self, source):
        path = Path(source).expanduser().absolute()
        with self._locked(write=True, create=True), _snapshot(path, 1) as db:
            projects = _legacy_projects(db)
            counts = {"tasks": 0, "events": 0}
            with self._stage(projects) as staging:
                for key in projects:
                    tracker = Tracker(staging / key / _FILENAME)
                    with tracker._db(write=True) as target:
                        for table, columns in _COLUMNS.items():
                            placeholders = ",".join("?" for _ in columns.split(","))
                            cursor = target.executemany(
                                f"INSERT INTO {table}({columns}) VALUES({placeholders})",
                                _legacy_rows(db, table, key))
                            if table in counts:
                                counts[table] += cursor.rowcount
            return {"projects": list(projects), **counts}
