"""Export an AI Office team-dashboard snapshot without writing to team.md."""
import json
from collections import defaultdict, deque

from .model import TASKS, TrackerError, record
from .workflow import REPORTS, state_of

# AI Office validates this exact wire value for "blocks" in team_state.LINKS.
AI_OFFICE_BLOCKS = "\u0431\u043b\u043e\u043a\u0438\u0440\u0443\u0435\u0442"

STAGES = {"todo": "Queued", "in_progress": "In progress", "review": "In review", "done": "Done"}
LABELS = {
    "task_created": "Created", "task_claimed": "Claimed", "task_updated": "Updated",
    "task_finished": "Completed", "task_handed_off": "Handed off", "task_reviewed": "Submitted for review",
    "task_released": "Released", "task_recovered": "Returned to the queue by an operator",
    "task_reopened": "Reopened", "dependency_added": "Dependency added",
    "relation_added": "Task link added", "relation_removed": "Task link removed",
    "dependency_removed": "Dependency removed", "prerequisite_changed": "Prerequisite changed",
    "artifact_published": "Artifact published", "comment": "Comment",
}


def event_text(row, data):
    kind = row["kind"]
    detail = data.get("summary") or data.get("reason") or data.get("text") or data.get("requires")
    if kind == "artifact_published":
        detail = f'{data["name"]} v{data["revision"]}'
    if kind in ("relation_added", "relation_removed") and data.get("target") and data.get("relation"):
        label = "Parent" if data["relation"] == "parent" else "Related task"
        detail = f'{label} {data["target"]}'
    prefix = f'{row["actor"]} · {LABELS.get(kind, kind)}'
    return prefix + (" · " + detail[:240] if detail else "")


def snapshot(tracker):
    """One read transaction. Older v1 events have no reliable state, so omit those transitions."""
    with tracker._db() as db:
        project = tracker._get(db, tracker.project)
        tasks = [record(r) for r in db.execute(TASKS + """
            WHERE t.archived=0 OR t.key IN (
                SELECT d.requires FROM dependencies d JOIN tasks c ON c.key=d.task WHERE c.archived=0)
            ORDER BY t.number""")]
        keys = {t["key"] for t in tasks}
        history = defaultdict(lambda: deque(maxlen=20))
        reports, interruptions = {}, {}
        for row in db.execute("SELECT task,actor,kind,created_at,data FROM events ORDER BY id"):
            key = row["task"]
            if key not in keys:
                continue
            data = json.loads(row["data"])
            if "state" not in data:
                continue
            if row["kind"] in REPORTS:
                reports[key] = data
                interruptions.pop(key, None)
            if row["kind"] in ("task_reopened", "task_released", "task_recovered"):
                interruptions[key] = data.get("reason") or data.get("summary", "")
            history[key].append({"at": row["created_at"], "state": data["state"],
                                 "text": event_text(row, data)})
        edges = [{"from": r["requires"], "to": r["task"], "type": AI_OFFICE_BLOCKS,
                  "reason": r["reason"] or f'Requires the result of {r["requires"]}'}
                 for r in db.execute("SELECT * FROM dependencies ORDER BY task,requires")
                 if r["task"] in keys and r["requires"] in keys]
    name = project["name"] + (" · Archived" if project["archived"] else "")
    result = {"project": name, "tasks": [], "agents": [], "links": edges, "questions": []}
    for task in tasks:
        key, state = task["key"], state_of(task)
        report = reports.get(key, {})
        note = report.get("summary", "")[:360]
        if key in interruptions:
            note = ("Returned · " + interruptions[key])[:360]
        stage = STAGES[task["status"]]
        if state == "block":
            stage = "Blocked"
            note = "Waiting for " + ", ".join(task["blocked_by"])
        if task["archived"] or project["archived"]:
            stage = "Project archived" if project["archived"] else "Archived"
        changes = list(history[key])
        # A clock adjustment must not make the external timeline run backwards.
        while len(changes) > 1 and any(a["at"] > b["at"] for a, b in zip(changes, changes[1:])):
            changes.pop(0)
        result["tasks"].append({"id": key, "title": task["title"], "state": state, "stage": stage,
                                "note": note, "next": report.get("next_step", "")[:360],
                                "history": changes})
        if task["assignee"] and state != "done" and not project["archived"]:
            result["agents"].append({"name": task["assignee"], "task": key, "state": state,
                                     "role": "Reviewer" if task["status"] == "review" else "Assignee",
                                     "activity": stage})
    return result


def markdown(snapshot):
    body = json.dumps(snapshot, ensure_ascii=False, indent=2).replace("`", "\\u0060")
    text = "```team-dashboard\n" + body + "\n```"
    if len(text.encode("utf-8")) + 1 > 2 * 1024 * 1024:
        raise TrackerError("too_large", "The snapshot exceeds the 2 MiB AI Office limit. "
                                        "Omit --markdown to export JSON.")
    return text
