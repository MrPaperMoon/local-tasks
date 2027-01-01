CREATE TABLE projects (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    directory TEXT UNIQUE,
    color TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE tasks (
    key TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(key),
    number INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('todo', 'in_progress', 'review', 'done')),
    priority TEXT NOT NULL CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
    assignee TEXT NOT NULL,
    tags TEXT NOT NULL,
    due TEXT NOT NULL,
    created_by TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (project, number)
);
CREATE INDEX queue ON tasks(project, archived, status, assignee);

CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(key),
    task TEXT REFERENCES tasks(key),
    actor TEXT NOT NULL,
    kind TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX task_events ON events(task, id);
CREATE INDEX project_events ON events(project, id);
CREATE INDEX comments ON events(task) WHERE kind = 'comment';
PRAGMA user_version = 1;
