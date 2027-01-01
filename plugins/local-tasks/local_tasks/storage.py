"""Validate SQLite files before opening a project for changes."""
import sqlite3
import stat
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

from .model import TrackerError


def regular_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise TrackerError("storage", "Use a regular file without hard links or symbolic links.")
    return info


def database_file(path):
    info = regular_file(path)
    if info is None:
        raise TrackerError("not_found", "Database file not found.")
    for suffix in ("-journal", "-wal", "-shm"):
        regular_file(path.with_name(path.name + suffix))
    return info


@contextmanager
def inspect_database(path):
    """Read schema and key without checkpointing an unknown database's WAL."""
    database_file(path)
    # A read transaction includes committed WAL records and fixes one view of
    # all three tables for the full migration, even if v1 clients keep writing.
    with ExitStack() as stack:
        def begin(mode):
            conn = stack.enter_context(closing(sqlite3.connect(
                path.as_uri() + "?mode=" + mode, uri=True, timeout=10)))
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("BEGIN")
            return conn, conn.execute("PRAGMA user_version").fetchone()[0]

        try:
            db, current = begin("ro")
        except sqlite3.OperationalError as exc:
            # Apple's SQLite may need to create an empty WAL and shared memory
            # for a closed file produced by another SQLite build. Keep normal
            # locking and query_only; immutable=1 could miss concurrent commits.
            if "unable to open database file" not in str(exc) or Path(str(path) + "-wal").exists():
                raise
            db, current = begin("rw")
        yield db, current
