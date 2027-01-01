"""Project-local task hierarchy and symmetric references. Neither gates the queue."""
from .model import TrackerError, choice, identifier, now, string


def _ensure_relations(db):
    # Run in the caller's write transaction. Older v2 files stay readable as-is.
    db.execute("""CREATE TABLE IF NOT EXISTS task_relations (
        task TEXT NOT NULL REFERENCES tasks(key),
        target TEXT NOT NULL REFERENCES tasks(key),
        relation TEXT NOT NULL CHECK (relation IN ('parent', 'related_to')),
        reason TEXT NOT NULL,
        actor TEXT NOT NULL,
        created_at TEXT NOT NULL,
        CHECK (task <> target),
        CHECK (relation <> 'related_to' OR task < target),
        PRIMARY KEY (task, relation, target)
    )""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_parent
                  ON task_relations(task) WHERE relation='parent'""")
    db.execute("CREATE INDEX IF NOT EXISTS relation_targets ON task_relations(target)")


def relations(db, key):
    """Summarize both directions in the caller's snapshot, retaining archived links."""
    result = {"parent": None, "children": [], "related_to": []}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_relations'").fetchone():
        return result
    rows = db.execute("""
        SELECT r.task, r.relation, r.reason, t.key, t.title, t.status
        FROM task_relations r JOIN tasks t ON t.key=CASE WHEN r.task=? THEN r.target ELSE r.task END
        WHERE r.task=? OR r.target=? ORDER BY t.number""", (key, key, key))
    for row in rows:
        summary = {name: row[name] for name in ("key", "title", "status", "reason")}
        if row["relation"] == "related_to":
            result["related_to"].append(summary)
        elif row["task"] == key:
            result["parent"] = summary
        else:
            result["children"].append(summary)
    return result


class Relations:
    def _change_relation(self, db, task, target, relation, reason, actor, stamp, *,
                         action="add", creating=False):
        key = task["key"]
        # Only symmetric links use canonical storage order. History always records the caller's direction.
        left, right = sorted((key, target)) if relation == "related_to" else (key, target)
        if action == "add":
            if key == target:
                raise TrackerError("cycle", "A task cannot link to itself.")
            if self._get(db, target, True)["archived"]:
                raise TrackerError("archived", "The target task is archived.")
            if db.execute("""SELECT 1 FROM task_relations WHERE task=? AND relation=?
                             AND (relation='parent' OR target=?)""", (left, relation, right)).fetchone():
                message = ("This task already has a parent." if relation == "parent" else
                           "These tasks are already related.")
                raise TrackerError("conflict", message)
            if relation == "parent" and db.execute("""
                    WITH RECURSIVE ancestors(k) AS (
                        SELECT ? UNION SELECT r.target FROM task_relations r JOIN ancestors a ON a.k=r.task
                        WHERE r.relation='parent'
                    ) SELECT 1 FROM ancestors WHERE k=? LIMIT 1""", (target, key)).fetchone():
                raise TrackerError("cycle", "This parent would create a cycle.")
            db.execute("""INSERT INTO task_relations(task,target,relation,reason,actor,created_at)
                          VALUES(?,?,?,?,?,?)""", (left, right, relation, reason, actor, stamp))
            kind = "relation_added"
        else:
            deleted = db.execute("DELETE FROM task_relations WHERE task=? AND target=? AND relation=?",
                                 (left, right, relation))
            if not deleted.rowcount:
                raise TrackerError("not_found", "Task relation not found.")
            kind = "relation_removed"
        if not creating:
            db.execute("UPDATE tasks SET version=version+1, updated_at=? WHERE key=?", (stamp, key))
        event = self._event(db, task["project"], key, actor, kind,
                            {"relation": relation, "target": target, "reason": reason}, stamp)
        db.execute("INSERT INTO related_events(task,event_id) VALUES(?,?)", (target, event))

    def _initial_relations(self, db, task, parent, related, actor, stamp):
        if parent or related:
            _ensure_relations(db)
            if parent:
                self._change_relation(db, task, parent, "parent", "", actor, stamp, creating=True)
            for ref in related:
                self._change_relation(db, task, ref, "related_to", "", actor, stamp, creating=True)

    def set_relation(self, key, target, relation, version, *, action="add", reason="", actor=None):
        key, target = identifier(key, task=True), identifier(target, task=True)
        actor = self._actor(actor)
        choice(relation, ("parent", "related_to"))
        choice(action, ("add", "remove"))
        reason = string(reason, "Reason", 1000, empty=True)
        with self._db(write=True) as db:
            task = self._check_link(db, key, target, version, actor)
            _ensure_relations(db)
            self._change_relation(db, task, target, relation, reason, actor, now(), action=action)
            return {**self._get(db, key, True), **relations(db, key)}
