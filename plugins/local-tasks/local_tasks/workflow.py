"""Dependency DAG, ready queue, immutable reports and atomic ownership changes."""
from .artifacts import manifest
from .model import (EVENTS, HANDOFF, NOT_READY, PRIORITY_ORDER, TASKS, TrackerError, choice, identifier,
                    integer, invalid, now, record, string)

HISTORY = "(e.task=? OR e.id IN (SELECT event_id FROM related_events WHERE task=?))"
REPORTS = ("task_finished", "task_handed_off", "task_reviewed")


def latest_report(db, key):
    row = db.execute(EVENTS + """ WHERE e.task=? AND e.kind IN (?,?,?)
                      ORDER BY e.id DESC LIMIT 1""", (key, *REPORTS)).fetchone()
    if not row:
        return None
    event = record(row)
    data = event["data"]
    return {"id": event["id"], "kind": event["kind"], "actor": event["actor"],
            "at": event["created_at"], "summary": data["summary"],
            "verification": data.get("verification", ""), "next_step": data.get("next_step", ""),
            "to_agent": data.get("to_agent", ""),
            "artifacts": manifest(db, key, data["artifact_ids"])}


def latest_return(db, key, report):
    """Requeueing explains the interruption without accepting any draft as a result."""
    row = db.execute(EVENTS + """ WHERE e.task=? AND e.id>?
                      AND e.kind IN ('task_released','task_recovered','task_reopened')
                      ORDER BY e.id DESC LIMIT 1""", (key, report["id"] if report else 0)).fetchone()
    if not row:
        return None
    event = record(row)
    data = event["data"]
    return {"id": event["id"], "kind": event["kind"], "actor": event["actor"],
            "at": event["created_at"], "reason": data.get("reason") or data.get("summary", ""),
            "from_agent": data.get("changes", {}).get("assignee", [""])[0]}


def state_of(task):
    if task["status"] == "done":
        return "done"
    if task["blocked_by"]:
        return "block"
    return "queue" if task["status"] == "todo" else "work"


def links(db, key):
    incoming = [dict(r) for r in db.execute("""
        SELECT t.key, t.title, t.status, d.reason FROM dependencies d JOIN tasks t ON t.key=d.requires
        WHERE d.task=? ORDER BY t.number""", (key,))]
    outgoing = [dict(r) for r in db.execute("""
        SELECT t.key, t.title, t.status, d.reason FROM dependencies d JOIN tasks t ON t.key=d.task
        WHERE d.requires=? ORDER BY t.number""", (key,))]
    return incoming, outgoing


class Workflow:
    @staticmethod
    def _check_version(task, version):
        if task["version"] != integer(version, "version"):
            raise TrackerError("conflict", f"{task['key']} has a newer version. Review the changes.",
                               current_version=task["version"])

    def _writable(self, db, key, version):
        task = self._get(db, key, True)
        self._active_project(db, task["project"])
        self._check_version(task, version)
        if task["archived"]:
            raise TrackerError("archived", "This task is archived.")
        return task

    @staticmethod
    def _owner(task, actor):
        if task["assignee"] and task["assignee"] != actor:
            raise TrackerError("not_owner", "This task is assigned to another agent.",
                               assignee=task["assignee"])

    @staticmethod
    def _unblocked(task):
        if task["blocked_by"]:
            raise TrackerError("blocked", "Complete " + ", ".join(task["blocked_by"]) + " first.",
                               blocked_by=task["blocked_by"])

    @staticmethod
    def _guard_parent(db, task, fields):
        if fields.get("archived") and task["status"] != "done":
            rows = db.execute("SELECT task FROM dependencies WHERE requires=?", (task["key"],))
        elif task["status"] == "done" and fields.get("status") == "todo":
            rows = db.execute(f"""SELECT d.task FROM dependencies d JOIN tasks t ON t.key=d.task
                                  WHERE d.requires=? AND (t.status!='todo' OR {HANDOFF})""",
                              (task["key"],))
        else:
            return
        users = [row[0] for row in rows]
        if users:
            raise TrackerError("dependency_in_use", "This result is required by " + ", ".join(users) + ".",
                               dependents=users)

    def _add_edge(self, db, task, requires, reason, actor, stamp):
        key = task["key"]
        if key == requires:
            raise TrackerError("cycle", "A task cannot depend on itself.")
        parent = self._get(db, requires, True)
        if parent["archived"]:
            raise TrackerError("archived", "The prerequisite is archived.")
        if db.execute("SELECT 1 FROM dependencies WHERE task=? AND requires=?", (key, requires)).fetchone():
            raise TrackerError("conflict", "This dependency already exists.")
        cycle = db.execute("""
            WITH RECURSIVE parents(k) AS (
                SELECT ? UNION SELECT d.requires FROM dependencies d JOIN parents p ON p.k=d.task
            ) SELECT 1 FROM parents WHERE k=? LIMIT 1""", (requires, key)).fetchone()
        if cycle:
            raise TrackerError("cycle", "This dependency would create a cycle.")
        if parent["status"] != "done" and (task["status"] != "todo" or task["awaiting_handoff"]):
            raise TrackerError("blocked", "You cannot block a task that has already started.", blocked_by=[requires])
        db.execute("INSERT INTO dependencies(task,requires,reason,actor,created_at) VALUES(?,?,?,?,?)",
                   (key, requires, reason, actor, stamp))

    def _edge_event(self, db, task, requires, reason, actor, stamp, kind):
        eid = self._event(db, task["project"], task["key"], actor, kind,
                          {"requires": requires, "reason": reason, "version": task["version"]}, stamp)
        db.execute("INSERT INTO related_events(task,event_id) VALUES(?,?)", (requires, eid))

    def set_dependency(self, key, requires, version, *, action="add", reason="", actor=None):
        key, requires = identifier(key, task=True), identifier(requires, task=True)
        actor = self._actor(actor)
        choice(action, ("add", "remove"))
        reason = string(reason, "Reason", 1000, empty=True)
        with self._db(write=True) as db:
            task = self._writable(db, key, version)
            self._get(db, requires, True)
            self._owner(task, actor)
            if task["awaiting_handoff"]:
                raise TrackerError("handoff", "Accept or release the handoff first.")
            if task["status"] == "done":
                raise TrackerError("closed", "Reopen the task first.")
            stamp = now()
            if action == "add":
                self._add_edge(db, task, requires, reason, actor, stamp)
                kind = "dependency_added"
            else:
                deleted = db.execute("DELETE FROM dependencies WHERE task=? AND requires=?", (key, requires))
                if not deleted.rowcount:
                    raise TrackerError("not_found", "Dependency not found.")
                kind = "dependency_removed"
            db.execute("UPDATE tasks SET version=version+1, updated_at=? WHERE key=?", (stamp, key))
            updated = self._get(db, key, True)
            self._edge_event(db, updated, requires, reason, actor, stamp, kind)
            return updated

    def _context(self, db, task, limit=8):
        """All inputs come from the same transaction as the task and its claim."""
        key = task["key"]
        incoming, outgoing = links(db, key)
        for item in incoming:
            if item["status"] == "done":
                item["report"] = latest_report(db, item["key"])
                if not item["report"]:
                    # Legacy tasks can be complete without a structured report.
                    item["artifacts"] = manifest(db, item["key"])
        notes = [{"id": row["id"], "actor": row["actor"], "created_at": row["created_at"],
                  "text": record(row)["data"].get("text", "")} for row in db.execute(
            "SELECT id, actor, created_at, data FROM events WHERE task=? AND kind='comment' "
            "ORDER BY id DESC LIMIT 3", (key,))]
        report = latest_report(db, key)
        rows = db.execute(EVENTS + " WHERE " + HISTORY + " ORDER BY e.id DESC LIMIT ?",
                          (key, key, limit))
        return {**task, "state": state_of(task), "inputs": incoming, "dependents": outgoing,
                "artifacts": manifest(db, key), "last_report": report,
                "last_return": latest_return(db, key, report),
                "notes": notes, "history": [record(row) for row in rows],
                "cursor": db.execute("SELECT coalesce(max(id),0) FROM events").fetchone()[0]}

    def get_context(self, key, *, limit=8):
        key = identifier(key, task=True)
        integer(limit, "limit", 1, 30)
        with self._db() as db:
            return self._context(db, self._get(db, key, True), limit)

    @staticmethod
    def _queue(db, project, actor, limit):
        return db.execute(TASKS + """
            WHERE t.project=? AND p.archived=0 AND t.archived=0 AND t.status='todo'
            AND t.assignee IN ('',?) AND NOT """ + NOT_READY +
            " ORDER BY t.assignee='', " + PRIORITY_ORDER + " LIMIT ?", (project, actor, limit))

    def workspace(self, *, limit=15, actor=None):
        actor = self._actor(actor)
        integer(limit, "limit", 1, 100)
        with self._db() as db:
            project = self._get(db, self.project)
            def brief(row):
                item = record(row)
                return {k: item[k] for k in ("key","title","status","priority","assignee",
                                              "version","blocked_by","artifact_count","due","awaiting_handoff")}
            ready = [brief(row) for row in self._queue(db, self.project, actor, limit)]
            active = [brief(r) for r in db.execute(TASKS + """
                WHERE p.archived=0 AND t.archived=0 AND t.assignee=? AND t.status IN ('in_progress','review')
                ORDER BY t.updated_at DESC LIMIT ?""", (actor, limit))]
            blocked = [brief(r) for r in db.execute(TASKS + """
                WHERE p.archived=0 AND t.archived=0 AND """ + NOT_READY + " ORDER BY t.number LIMIT ?", (limit,))]
            return {"project": self.project, "name": project["name"], "actor": actor,
                    "archived": project["archived"], "ready": ready, "active": active,
                    "blocked": blocked, "limit": limit,
                    "cursor": db.execute("SELECT coalesce(max(id),0) FROM events").fetchone()[0]}

    def claim_task(self, *, key=None, project=None, actor=None):
        if key is not None and project is not None:
            invalid("Specify either a task key or a project.")
        actor = self._actor(actor)
        with self._db(write=True) as db:
            if key is None:
                project = self.project if project is None else identifier(project)
                self._active_project(db, project)
                row = self._queue(db, project, actor, 1).fetchone()
                if not row:
                    raise TrackerError("empty_queue", "No tasks are available. Check workspace for details.")
                task = record(row)
            else:
                task = self._get(db, identifier(key, task=True), True)
                self._active_project(db, task["project"])
                if task["archived"] or task["status"] != "todo" or task["assignee"] not in ("", actor):
                    raise TrackerError("conflict", f"{task['key']} is already claimed or unavailable.",
                                       assignee=task["assignee"], status=task["status"])
                self._unblocked(task)
            claimed = self._update(db, task, task["version"], {"status":"in_progress", "assignee":actor},
                                   actor, "task_claimed")
            return self._context(db, claimed)

    def _notify_dependents(self, db, task, actor, stamp):
        """A prerequisite's state changes readiness without editing other agents' fields."""
        rows = db.execute(TASKS + " JOIN dependencies d ON d.task=t.key WHERE d.requires=?",
                          (task["key"],)).fetchall()
        for row in rows:
            child = record(row)
            self._event(db, child["project"], child["key"], actor, "prerequisite_changed",
                        {"requires":task["key"], "status":task["status"],
                         "blocked_by":child["blocked_by"]}, stamp)

    def report_task(self, key, version, summary, verification, *, outcome="done", next_step="",
                    to_agent="", artifact_ids=None, actor=None):
        key, actor = identifier(key, task=True), self._actor(actor)
        choice(outcome, ("done", "handoff", "review"))
        summary = string(summary, "Summary", 8000, multiline=True)
        verification = string(verification, "Verification", 4000, multiline=True)
        next_step = string(next_step, "Next step", 4000, empty=outcome=="done", multiline=True)
        target = string(to_agent, "Recipient", 80, empty=outcome!="handoff")
        if outcome == "done" and target:
            invalid("You can specify a recipient only for a handoff or review.")
        status, kind = {"done": ("done", "task_finished"), "handoff": ("todo", "task_handed_off"),
                        "review": ("review", "task_reviewed")}[outcome]
        with self._db(write=True) as db:
            task = self._writable(db, key, version)
            self._unblocked(task)
            if task["status"] not in ("in_progress", "review") or task["assignee"] != actor:
                raise TrackerError("not_owner", "Only the current assignee can submit a report.")
            assets = manifest(db, key, artifact_ids)
            data = {"summary":summary, "verification":verification, "next_step":next_step,
                    "to_agent":target, "artifact_ids":[a["id"] for a in assets]}
            updated = self._update(db, task, version, {"status":status, "assignee":target or actor},
                                   actor, kind, data)
            if status == "done":
                self._notify_dependents(db, updated, actor, updated["updated_at"])
            return self._context(db, updated)

    def release_task(self, key, version, reason, *, actor=None, recover=False):
        key, actor = identifier(key, task=True), self._actor(actor)
        reason = string(reason, "Reason for returning the task", 2000, multiline=True)
        with self._db(write=True) as db:
            task = self._writable(db, key, version)
            if task["status"] == "done" or (task["status"] == "todo" and not task["assignee"]):
                invalid("This task has no assignee.")
            if not recover:
                self._owner(task, actor)
            return self._update(db, task, version, {"status":"todo", "assignee":""}, actor,
                                "task_recovered" if recover else "task_released",
                                {"reason": reason})
