"""JSON-first operator CLI and project-scoped process launcher."""
import argparse
import json
import mimetypes
import os
import sqlite3
import sys
from pathlib import Path

from . import Catalog, Tracker, TrackerError, __version__
from .artifacts import MAX_BYTES
from .model import COLORS, PRIORITIES, STATUSES, default_root, identifier, invalid, string


def binding(tracker):
    return ["--db", str(tracker.path), "--area-id", tracker.area_id, "--project", tracker.project]


def mcp_config(tracker, actor=None):
    entry = Path(__file__).resolve().parents[1] / "run.py"
    args = ["-B", str(entry), *binding(tracker)]
    if actor:
        args.extend(["--actor", actor])
    return {"mcpServers": {"local-tasks": {"command": sys.executable, "args": [*args, "mcp"]}}}


def folder(value):
    return str(Path(value).expanduser().resolve()) if value else ""


def arguments(argv):
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--root", type=Path, help="корень каталога проектов")
    common.add_argument("--db", type=Path, metavar="FILE", help="открыть существующий файл одного проекта")
    common.add_argument("--project", dest="pin", metavar="KEY", help="ограничить команду этим проектом")
    common.add_argument("--area-id", help="проверить идентификатор области для --db")
    common.add_argument("--catalog-id", help="проверить каталог при init с --root")
    common.add_argument("--actor", help="имя агента или оператора")
    common.add_argument("--json", action="store_true", help="JSON для скриптов (по умолчанию)")
    common.add_argument("--pretty", action="store_true", help="JSON с отступами")
    root = argparse.ArgumentParser(prog="tasks", parents=[common],
                                   description="Локальные рабочие области агентов. Сначала tasks projects, "
                                               "затем tasks workspace KEY --actor NAME. "
                                               "Для нового проекта выполните tasks init KEY Название.")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", metavar="команда", required=True)

    def command(name, help_text):
        return commands.add_parser(name, parents=[common], help=help_text,
                                   description=help_text, argument_default=argparse.SUPPRESS)

    def project_options(parser):
        parser.add_argument("--dir", dest="directory", type=folder, help="привязать папку")
        parser.add_argument("--color", choices=COLORS)

    def task_options(parser):
        parser.add_argument("-d", "--description")
        parser.add_argument("-p", "--priority", choices=PRIORITIES)
        parser.add_argument("--assignee", help="назначить свободную задачу")
        parser.add_argument("--due", help="дата ГГГГ-ММ-ДД")
        parser.add_argument("--tags", type=lambda s: s.split(",") if s else [], help="метки через запятую")

    def edit(name, help_text):
        parser = command(name, help_text)
        parser.add_argument("key")
        parser.add_argument("--version", type=int, required=True, help="ожидаемая версия задачи или проекта")
        return parser

    def page(parser):
        parser.add_argument("--limit", type=int)
        parser.add_argument("--offset", type=int)

    p = command("init", "Создать изолированный проект")
    p.add_argument("key")
    p.add_argument("name")
    project_options(p)
    p = command("projects", "Посмотреть каталог и привязку текущей папки")
    p.add_argument("--all", dest="include_archived", action="store_true")
    p = edit("project", "Изменить название, цвет или привязку проекта")
    p.add_argument("--name")
    project_options(p)
    p = command("migrate", "Разделить общую базу v1 на отдельные проекты")
    p.add_argument("--source", type=Path, help="по умолчанию tasks.sqlite3 в корне каталога")
    for name, label in (
        ("workspace", "Доступная работа, активные задачи, препятствия и курсор"),
        ("next", "Взять следующую доступную задачу вместе с контекстом"),
        ("mcp", "Запустить MCP через stdio для одного проекта"),
        ("config", "Показать конфигурацию MCP без установки"),
        ("office", "Снимок проекта в формате AI Office"),
    ):
        p = command(name, label)
        p.add_argument("project", nargs="?")
        if name == "workspace":
            p.add_argument("--limit", type=int)
        if name == "office":
            p.add_argument("--demo", action="store_true", help="создать временный пример без рабочих данных")
            p.add_argument("--markdown", action="store_true", help="блок team-dashboard для team.md")
    p = command("add", "Создать задачу, при необходимости сразу со связями")
    p.add_argument("project", nargs="?")
    p.add_argument("title")
    p.add_argument("--depends-on", "--requires", action="append", metavar="KEY",
                   help="ключ предпосылки, можно повторить")
    task_options(p)
    p = command("list", "Найти задачи внутри одного проекта")
    p.add_argument("project", nargs="?")
    p.add_argument("-s", "--status", choices=STATUSES)
    p.add_argument("-p", "--priority", choices=PRIORITIES)
    p.add_argument("--assignee")
    p.add_argument("--tag")
    p.add_argument("-q", "--query")
    for flag in ("archived", "ready", "blocked"):
        p.add_argument("--" + flag, action="store_true")
    page(p)
    command("show", "Прочитать задачу и 30 последних событий").add_argument("key")
    p = command("context", "Контекст для возобновления работы")
    p.add_argument("key")
    p.add_argument("--limit", type=int)
    p = edit("edit", "Изменить поля задачи")
    p.add_argument("--title")
    task_options(p)
    command("claim", "Взять конкретную задачу").add_argument("key")
    for name, label in (("link", "Добавить предпосылку"), ("unlink", "Убрать предпосылку")):
        p = edit(name, label)
        p.add_argument("requires", help="какая задача должна завершиться первой")
        p.add_argument("--reason")
    p = edit("publish", "Сохранить неизменяемую версию артефакта")
    p.add_argument("file", nargs="?", type=Path, default=None, help="импортировать файл до 16 МиБ")
    p.add_argument("--text", help="вместо файла передать текст UTF-8")
    p.add_argument("--name", help="имя без пути, по умолчанию имя файла")
    p.add_argument("--media-type")
    p.add_argument("--expected-revision", type=int, help="предыдущая редакция, по умолчанию 0")
    p = command("artifacts", "Версии материалов проекта или задачи")
    p.add_argument("key", nargs="?")
    p.add_argument("--name")
    p.add_argument("--latest", action="store_true")
    page(p)
    p = command("read", "Прочитать точную версию материала")
    p.add_argument("id")
    p.add_argument("--out", type=Path, help="выгрузить все байты в новый файл")
    page(p)
    for name, label in (("done", "Сдать результат"), ("handoff", "Передать работу другому агенту"),
                        ("review", "Отправить результат на проверку")):
        p = edit(name, label)
        p.add_argument("--summary", required=True)
        p.add_argument("--verification", required=True)
        p.add_argument("--next-step", required=name != "done")
        if name != "done":
            p.add_argument("--to", dest="to_agent", required=name == "handoff")
        g = p.add_mutually_exclusive_group()
        g.add_argument("--artifact", dest="artifact_ids", action="append", help="ID версии, можно повторить")
        g.add_argument("--no-artifacts", dest="artifact_ids", action="store_const", const=[])
    for name, label in (("release", "Вернуть свою задачу в очередь"),
                        ("recover", "Оператору вернуть назначение остановившегося агента"),
                        ("reopen", "Открыть завершённую задачу повторно")):
        edit(name, label).add_argument("--reason", required=True)
    edit("archive", "Убрать задачу или проект в архив")
    edit("restore", "Вернуть задачу или проект из архива")
    p = command("comment", "Добавить запись к задаче")
    p.add_argument("key")
    p.add_argument("text")
    p = command("log", "События проекта или задачи")
    p.add_argument("target", nargs="?")
    p.add_argument("--after", type=int)
    p.add_argument("--before", type=int)
    p.add_argument("--limit", type=int)
    command("backup", "Снимок проекта вместе с материалами").add_argument("destination")
    p = command("board", "Локальное наблюдение на 127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--open", dest="open_browser", action="store_true")
    if not (argv if argv is not None else sys.argv[1:]):
        root.print_help()
        root.exit()
    return vars(root.parse_args(argv))


def select(catalog, *, pin, project, path, actor, area_id):
    if project:
        project = identifier(project)
        if pin and project != pin:
            raise TrackerError("wrong_project", "Команда выходит за границы выбранного проекта.")
    scope = pin or project
    if path is not None:
        path = Path(path).expanduser()
        if not path.is_file():
            raise TrackerError("not_found", "Ожидается существующий файл проекта.")
        tracker = Tracker(path, actor, project=scope, create=False)
        if area_id is not None and area_id != tracker.area_id:
            raise TrackerError("wrong_project", "Файл относится к другой области. Проверьте привязку.")
        if tracker.project:
            return tracker
    else:
        scope = scope or catalog.list(os.getcwd())["matched_project"]
        if scope:
            return catalog.open(scope, actor)
    raise TrackerError("unbound", "Выполните tasks projects, затем укажите --project KEY. Для нового проекта выполните tasks init KEY Название.")


def publish(db, file=None, text=None, **args):
    if (file is None) == (text is None):
        invalid("Передайте файл или --text.")
    if file is None:
        if "name" not in args:
            invalid("Для текста укажите --name.")
        return db.publish_artifact(text=text, **args)
    file = file.expanduser()
    if not file.is_file():
        invalid("Укажите обычный файл.")
    with file.open("rb") as source:
        data = source.read(MAX_BYTES + 1)
    args.setdefault("name", file.name)
    args.setdefault("media_type", mimetypes.guess_type(file.name)[0] or "application/octet-stream")
    return db.publish_bytes(data=data, **args)


def read(db, id, out=None, **args):
    if out is None:
        return db.get_artifact(id, **args)
    if args:
        invalid("При выгрузке в файл смещение и лимит не применяются.")
    metadata, data = db.artifact_bytes(id)
    path = out.expanduser().absolute()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        raise TrackerError("conflict", "Для выгрузки укажите новый файл.")
    with os.fdopen(fd, "wb") as target:
        target.write(data)
    return {**metadata, "path": str(path)}


def execute(cmd, args):
    actor = args.pop("actor", os.environ.get("LOCAL_TASKS_ACTOR"))
    if actor is not None:
        actor = string(actor, "Агент", 80)
    root = args.pop("root", None)
    catalog = Catalog(root if root is not None else default_root())
    path = args.pop("db", os.environ.get("LOCAL_TASKS_DB") if root is None else None)
    pin = args.pop("pin", os.environ.get("LOCAL_TASKS_PROJECT"))
    if pin is not None:
        pin = identifier(pin)
    catalog_id = args.pop("catalog_id", None)
    if catalog_id is not None and (cmd != "init" or root is None):
        invalid("Используйте --catalog-id только при создании проекта с --root.")
    area_id = args.pop("area_id", None)
    if area_id is not None and path is None:
        invalid("Для --area-id укажите --db.")
    if path is not None and root is not None:
        invalid("Укажите --root или --db.")
    if cmd == "office" and args.pop("demo", False):
        if pin or path is not None or args.get("project") or root is not None:
            invalid("Для демо не указывайте проект, каталог или файл базы.")
        from tempfile import TemporaryDirectory
        from .demo import example
        from .office import snapshot
        with TemporaryDirectory(prefix="tasks-office-demo-") as temp:
            return snapshot(example(Path(temp)))
    if cmd in ("migrate", "init"):
        if pin or path is not None:
            invalid("Создание проектов и перенос доступны в каталоге без --project и --db.")
        if cmd == "migrate":
            return catalog.migrate(args.get("source", catalog.root / "tasks.sqlite3"))
        return catalog.create(**args, actor=actor, catalog_id=catalog_id)
    if cmd == "board":
        from .web import serve
        source = (select(catalog, pin=pin, project=None, path=path, actor=actor, area_id=area_id)
                  if pin or path is not None else catalog)
        return serve(source, **args)
    if cmd == "projects" and not pin and path is None:
        return catalog.list(os.getcwd(), **args)
    if cmd == "log" and "target" in args:
        target = args.pop("target")
        args["key" if "-" in target else "project"] = target
    if cmd in ("archive", "restore"):
        args["archived"] = cmd == "archive"
        cmd = "edit" if "-" in args["key"] else "project"
    if cmd == "project":
        if path is not None:
            invalid("Изменение привязок доступно через каталог.")
        if pin and identifier(args["key"]) != pin:
            raise TrackerError("wrong_project", "Команда выходит за границы выбранного проекта.")
        return catalog.update(**args, actor=actor)
    project = args.pop("project", None)
    if "key" in args:
        project = identifier(args["key"], task=True).split("-")[0]
    db = select(catalog, pin=pin, project=project, path=path, actor=actor, area_id=area_id)
    if cmd == "projects":
        return db.list_projects(os.getcwd(), **args)
    if cmd == "config":
        return mcp_config(db, actor)
    if cmd == "mcp":
        from .mcp import serve
        return serve(db, actor)
    if cmd == "office":
        from .office import snapshot
        return snapshot(db)
    if cmd == "add":
        return db.create_task(db.project, **args)
    if cmd in ("link", "unlink"):
        return db.set_dependency(action="add" if cmd == "link" else "remove", **args)
    if cmd in ("release", "recover"):
        return db.release_task(recover=cmd == "recover", **args)
    if cmd in ("done", "handoff", "review"):
        return db.report_task(outcome=cmd, **args)
    if cmd == "publish":
        return publish(db, **args)
    if cmd == "read":
        return read(db, **args)
    return {"show": db.get_task, "context": db.get_context, "workspace": db.workspace,
            "next": db.claim_task, "claim": db.claim_task, "edit": db.update_task,
            "list": db.list_tasks, "artifacts": db.list_artifacts, "comment": db.add_comment,
            "reopen": db.reopen_task, "log": db.list_events, "backup": db.backup}[cmd](**args)


def main(argv=None):
    args = arguments(argv)
    cmd = args.pop("command")
    args.pop("json", None)
    markdown = args.pop("markdown", False)
    pretty = args.pop("pretty", False) or cmd == "config"
    try:
        result = execute(cmd, args)
        if result is not None:
            if markdown:
                from .office import markdown as render
                print(render(result))
            else:
                print(json.dumps(result, ensure_ascii=False, indent=2 if pretty else None))
        return 0
    except KeyboardInterrupt:
        return 130
    except (TrackerError, OSError, sqlite3.Error) as exc:
        error = exc.as_dict() if isinstance(exc, TrackerError) else {"code": "storage", "message": str(exc)}
        print(json.dumps({"error": error}, ensure_ascii=False), file=sys.stderr)
        return 1
