-- One database is one project, including when accessed without the CLI.
CREATE UNIQUE INDEX only_project ON projects((1));

-- A key may be reused in another catalog. Preserve the binding of live clients
-- even if a restore overwrites a file in place without changing its inode.
CREATE TABLE area (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    identity BLOB NOT NULL CHECK(typeof(identity) = 'blob' AND length(identity) = 16)
);
INSERT INTO area VALUES(1, randomblob(16));

CREATE TABLE dependencies (
    task TEXT NOT NULL REFERENCES tasks(key),
    requires TEXT NOT NULL REFERENCES tasks(key),
    reason TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (task <> requires),
    PRIMARY KEY(task, requires)
);
CREATE INDEX dependents ON dependencies(requires, task);

-- Version IDs are opaque, so an ID copied from another project never addresses
-- a different project's first file. Payloads only leave this table on demand.
CREATE TABLE artifacts (
    id TEXT PRIMARY KEY,
    task TEXT NOT NULL REFERENCES tasks(key),
    name TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    media_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body BLOB NOT NULL,
    UNIQUE(task, name, revision),
    CHECK (size = length(body))
);
CREATE INDEX artifacts_by_task ON artifacts(task, created_at);

-- Also expose a dependency change on the prerequisite's own timeline.
CREATE TABLE related_events (
    task TEXT NOT NULL REFERENCES tasks(key),
    event_id INTEGER NOT NULL REFERENCES events(id),
    PRIMARY KEY(task, event_id)
);
CREATE INDEX reports ON events(task, kind, id);
PRAGMA user_version = 2;
