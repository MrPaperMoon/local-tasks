"""Shared field validation and projections. Artifact payloads are never selected here."""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

STATUSES = ("todo", "in_progress", "review", "done")
PRIORITIES = ("urgent", "high", "normal", "low")
COLORS = ("violet", "blue", "teal", "orange", "pink", "green", "slate")
PROJECT_PATTERN = r"[A-Z][A-Z0-9]{0,11}"
TASK_PATTERN = PROJECT_PATTERN + r"-[1-9][0-9]{0,17}"

PROJECTS = """
    SELECT p.*,
           count(t.key) AS total,
           count(CASE WHEN t.status != 'done' THEN 1 END) AS open
    FROM projects p LEFT JOIN tasks t ON t.project=p.key AND t.archived=0
"""
NOT_READY = """EXISTS (
    SELECT 1 FROM dependencies dep JOIN tasks parent ON parent.key=dep.requires
    WHERE dep.task=t.key AND parent.status!='done'
)"""
# A handoff returns a task to todo while retaining the original inputs until
# the recipient explicitly releases it. A plain reservation has no such history.
HANDOFF = """(t.status='todo' AND t.assignee!='' AND coalesce((
    SELECT e.kind='task_handed_off' FROM events e WHERE e.task=t.key AND e.kind IN
    ('task_handed_off','task_released','task_recovered','task_finished','task_reopened')
    ORDER BY e.id DESC LIMIT 1),0))"""
TASKS = f"""
    SELECT t.*, p.archived AS project_archived, {HANDOFF} AS awaiting_handoff,
           (SELECT count(*) FROM events e
                 WHERE e.task=t.key AND e.kind='comment') AS comments,
           (SELECT count(*) FROM artifacts a WHERE a.task=t.key) AS artifact_count,
           (SELECT group_concat(parent.key, ',') FROM dependencies dep
            JOIN tasks parent ON parent.key=dep.requires
            WHERE dep.task=t.key AND parent.status!='done') AS blocked_by
    FROM tasks t JOIN projects p ON p.key=t.project
"""
PRIORITY_ORDER = """CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                     WHEN 'normal' THEN 2 ELSE 3 END, t.due='', t.due, t.number"""
EVENTS = """
    SELECT e.*, t.title AS task_title, p.name AS project_name
    FROM events e JOIN projects p ON p.key=e.project
    LEFT JOIN tasks t ON t.key=e.task
"""


class TrackerError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self):
        return {"code": self.code, "message": str(self), **self.details}


def invalid(message):
    raise TrackerError("invalid", message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def string(value, label, maximum, *, empty=False, multiline=False):
    if not isinstance(value, str):
        invalid(f"{label} должно быть строкой.")
    value = value.strip()
    if not value and not empty:
        invalid(f"Заполните поле «{label}».")
    if len(value) > maximum:
        invalid(f"Поле «{label}» допускает до {maximum} символов.")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", value):
        invalid(f"Недопустимый символ в поле «{label}».")
    if not multiline and re.search(r"[\t\r\n]", value):
        invalid(f"Поле «{label}» должно занимать одну строку.")
    return value


def identifier(value, *, task=False):
    key = string(value, "Ключ", 32)
    if not key.isascii() or not re.fullmatch(TASK_PATTERN if task else PROJECT_PATTERN, key.upper()):
        invalid("Укажите ключ задачи, например WEB-1." if task else
                "Ключ проекта — до 12 латинских букв или цифр. Начните с буквы.")
    return key.upper()


def integer(value, name, minimum=1, maximum=2**63-1):
    if type(value) is not int or not minimum <= value <= maximum:
        invalid(f"{name} должно быть целым числом от {minimum} до {maximum}.")
    return value


def boolean(value):
    if type(value) is not bool:
        invalid("Ожидается true или false.")
    return value


def choice(value, options):
    if value not in options:
        invalid("Допустимые значения — " + ", ".join(options) + ".")
    return value


def tags_list(values):
    if not isinstance(values, list) or len(values) > 20:
        invalid("Передайте список из 0–20 меток.")
    tags, seen = [], set()
    for tag in values:
        tag = string(tag, "Метка", 32)
        if "," in tag:
            invalid("Метка не должна содержать запятую.")
        if tag.casefold() not in seen:
            tags.append(tag)
            seen.add(tag.casefold())
    return tags


def due_date(value):
    if value == "":
        return ""
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    invalid("Проверьте дату. Используйте формат ГГГГ-ММ-ДД.")


def directory_path(value):
    value = string(value, "Папка", 4096, empty=True)
    if not value:
        return None
    if not os.path.isabs(value):
        invalid("Укажите абсолютный путь к папке проекта.")
    # Matching is lexical. No filesystem access is needed to bind a project.
    return os.path.normpath(value)


PROJECT_FIELDS = {
    "name": lambda v: string(v, "Название проекта", 80),
    "directory": directory_path,
    "color": lambda v: choice(v, COLORS),
    "archived": boolean,
}
TASK_FIELDS = {
    "title": lambda v: string(v, "Название задачи", 240),
    "description": lambda v: string(v, "Описание", 32000, empty=True, multiline=True),
    "status": lambda v: choice(v, STATUSES),
    "priority": lambda v: choice(v, PRIORITIES),
    "assignee": lambda v: string(v, "Исполнитель", 80, empty=True),
    "tags": tags_list,
    "due": due_date,
    "archived": boolean,
}


def validate(fields, allowed):
    extra = fields.keys() - allowed.keys()
    if extra:
        invalid("Неизвестные поля — " + ", ".join(sorted(extra)))
    return {name: allowed[name](value) for name, value in fields.items()}


def record(row):
    result = dict(row)
    if "archived" in result:
        result["archived"] = bool(result["archived"])
    if "awaiting_handoff" in result:
        result["awaiting_handoff"] = bool(result["awaiting_handoff"])
        result["project_archived"] = bool(result["project_archived"])
    if "blocked_by" in result:
        result["blocked_by"] = sorted(result["blocked_by"].split(",")) if result["blocked_by"] else []
        result["ready"] = (result["status"] == "todo" and not result["archived"]
                           and not result["project_archived"] and not result["blocked_by"])
    for field in ("tags", "data"):
        if field in result:
            result[field] = json.loads(result[field])
    return result


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def default_root():
    custom = os.environ.get("LOCAL_TASKS_HOME")
    if custom:
        return Path(custom).expanduser().absolute()
    package = Path(__file__).resolve().parents[1]
    root = package.parent.parent
    if package.parent.name == "plugins" and (root / "tasks").is_file():
        return root / ".data"
    return Path.home() / ".local-tasks"

V2_TABLES = frozenset({"area", "projects", "tasks", "events", "dependencies", "artifacts", "related_events"})
