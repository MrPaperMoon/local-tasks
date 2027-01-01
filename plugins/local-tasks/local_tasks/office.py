"""Export an AI Office team-dashboard snapshot without writing to team.md."""
import json
from collections import defaultdict, deque

from .model import TASKS, TrackerError, record
from .workflow import REPORTS, state_of

STAGES = {"todo": "Очередь", "in_progress": "В работе", "review": "Проверка", "done": "Готово"}
LABELS = {
    "task_created": "Создана", "task_claimed": "Взята в работу", "task_updated": "Обновлена",
    "task_finished": "Завершена", "task_handed_off": "Передана", "task_reviewed": "На проверке",
    "task_released": "Освобождена", "task_recovered": "Возвращена оператором",
    "task_reopened": "Открыта повторно", "dependency_added": "Добавлена зависимость",
    "dependency_removed": "Снята зависимость", "prerequisite_changed": "Изменилась предпосылка",
    "artifact_published": "Опубликован материал", "comment": "Заметка",
}


def event_text(row, data):
    kind = row["kind"]
    detail = data.get("summary") or data.get("reason") or data.get("text") or data.get("requires")
    if kind == "artifact_published":
        detail = f'{data["name"]} v{data["revision"]}'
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
        edges = [{"from": r["requires"], "to": r["task"], "type": "блокирует",
                  "reason": r["reason"] or f'Нужен результат {r["requires"]}'}
                 for r in db.execute("SELECT * FROM dependencies ORDER BY task,requires")
                 if r["task"] in keys and r["requires"] in keys]
    name = project["name"] + (" · Архив" if project["archived"] else "")
    result = {"project": name, "tasks": [], "agents": [], "links": edges, "questions": []}
    for task in tasks:
        key, state = task["key"], state_of(task)
        report = reports.get(key, {})
        note = report.get("summary", "")[:360]
        if key in interruptions:
            note = ("Возврат · " + interruptions[key])[:360]
        stage = STAGES[task["status"]]
        if state == "block":
            stage = "Ожидание"
            note = "Ждёт " + ", ".join(task["blocked_by"])
        if task["archived"] or project["archived"]:
            stage = "Проект в архиве" if project["archived"] else "Архив"
        changes = list(history[key])
        # A clock adjustment must not make the external timeline run backwards.
        while len(changes) > 1 and any(a["at"] > b["at"] for a, b in zip(changes, changes[1:])):
            changes.pop(0)
        result["tasks"].append({"id": key, "title": task["title"], "state": state, "stage": stage,
                                "note": note, "next": report.get("next_step", "")[:360],
                                "history": changes})
        if task["assignee"] and state != "done" and not project["archived"]:
            result["agents"].append({"name": task["assignee"], "task": key, "state": state,
                                     "role": "Проверяющий" if task["status"] == "review" else "Исполнитель",
                                     "activity": stage})
    return result


def markdown(snapshot):
    body = json.dumps(snapshot, ensure_ascii=False, indent=2).replace("`", "\\u0060")
    text = "```team-dashboard\n" + body + "\n```"
    if len(text.encode("utf-8")) + 1 > 2 * 1024 * 1024:
        raise TrackerError("too_large", "Снимок превышает лимит AI Office 2 МиБ. Используйте JSON без --markdown.")
    return text
