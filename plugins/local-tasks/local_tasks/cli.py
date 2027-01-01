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
from .notifications import NOTIFICATION_KINDS
from .workflow import REPORT_FIELDS


def binding(tracker):
    return ["--db", str(tracker.path), "--area-id", tracker.area_id, "--project", tracker.project]


def mcp_config(tracker, actor=None):
    entry = Path(__file__).resolve().parents[1] / "run.py"
    args = ["-B", str(entry), *binding(tracker)]
    if actor:
        # A leading dash would otherwise be parsed as another option on launch.
        args.extend([f"--actor={actor}"] if actor.startswith("-") else ["--actor", actor])
    return {"mcpServers": {"local-tasks": {"command": sys.executable, "args": [*args, "mcp"]}}}


def codex_config(config):
    """A project-scoped TOML snippet using the same pinned launch parameters as JSON."""
    server = config["mcpServers"]["local-tasks"]
    def literal(value):
        # Keep non-BMP characters intact. UTF-16 surrogate pairs are invalid TOML.
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    return (f'[mcp_servers.local-tasks]\ncommand = {literal(server["command"])}\n'
            f'args = {literal(server["args"])}')


def folder(value):
    return str(Path(value).expanduser().resolve()) if value else ""


def arguments(argv):
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--root", type=Path, help="root directory of the project catalog")
    common.add_argument("--db", type=Path, metavar="FILE", help="open an existing project database")
    common.add_argument("--project", dest="pin", metavar="KEY", help="limit this command to the specified project")
    common.add_argument("--area-id", help="verify the workspace ID for --db")
    common.add_argument("--catalog-id", help="verify the catalog ID when running init with --root")
    common.add_argument("--actor", help="agent or operator name")
    common.add_argument("--json", action="store_true", help="output JSON for scripts (default)")
    common.add_argument("--pretty", action="store_true", help="indent JSON output")
    root = argparse.ArgumentParser(prog="tasks", parents=[common],
                                   description="Local task tracking for agents. Run tasks projects to list projects, "
                                               "then tasks workspace KEY --actor NAME to see your work. "
                                               "To create a project, run tasks init KEY NAME.")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", metavar="command", required=True)

    def command(name, help_text):
        return commands.add_parser(name, parents=[common], help=help_text,
                                   description=help_text, argument_default=argparse.SUPPRESS)

    def project_options(parser):
        parser.add_argument("--dir", dest="directory", type=folder, help="link this directory to the project")
        parser.add_argument("--color", choices=COLORS)

    def task_options(parser):
        parser.add_argument("-d", "--description")
        parser.add_argument("-p", "--priority", choices=PRIORITIES)
        parser.add_argument("--assignee", help="assign an unclaimed task")
        parser.add_argument("--due", help="due date in YYYY-MM-DD format")
        parser.add_argument("--tags", type=lambda s: s.split(",") if s else [], help="comma-separated tags")

    def edit(name, help_text):
        parser = command(name, help_text)
        parser.add_argument("key")
        parser.add_argument("--version", type=int, required=True, help="expected task or project version")
        return parser

    def page(parser):
        parser.add_argument("--limit", type=int)
        parser.add_argument("--offset", type=int)

    p = command("init", "Create an isolated project")
    p.add_argument("key")
    p.add_argument("name")
    project_options(p)
    p = command("projects", "List projects and show which one matches the current directory")
    p.add_argument("--all", dest="include_archived", action="store_true")
    p = edit("project", "Change the project name, color or linked directory")
    p.add_argument("--name")
    project_options(p)
    p = command("migrate", "Split a shared v1 database into separate projects")
    p.add_argument("--source", type=Path, help="defaults to tasks.sqlite3 in the catalog root")
    for name, label in (
        ("workspace", "Show available tasks, active work, blockers and the event cursor"),
        ("next", "Claim the next available task and get its context"),
        ("mcp", "Start an MCP server for one project over stdio"),
        ("config", "Print the MCP configuration without installing anything"),
        ("office", "Export a project snapshot for AI Office"),
    ):
        p = command(name, label)
        p.add_argument("project", nargs="?")
        if name == "workspace":
            p.add_argument("--limit", type=int)
        if name == "config":
            p.add_argument("--format", choices=("json", "codex"), default="json",
                           help="print MCP JSON or a Codex project config.toml snippet")
        if name == "office":
            p.add_argument("--demo", action="store_true", help="use a separate temporary demo project")
            p.add_argument("--markdown", action="store_true",
                           help="format the snapshot as a team-dashboard block for team.md")
    p = command("add", "Create a task with optional dependencies")
    p.add_argument("project", nargs="?")
    p.add_argument("title")
    p.add_argument("--depends-on", "--requires", action="append", metavar="KEY",
                   help="prerequisite task key (repeat for multiple tasks)")
    p.add_argument("--request-id", action="append",
                   help="reuse this ID and the same inputs to retry a create as the same agent")
    p.add_argument("--parent", action="append", metavar="KEY",
                   help="group this task under one parent without blocking work")
    p.add_argument("--related-to", action="append", metavar="KEY", help="add a two-way reference (repeatable)")
    task_options(p)
    p = command("list", "Find tasks in one project")
    p.add_argument("project", nargs="?")
    p.add_argument("-s", "--status", choices=STATUSES)
    p.add_argument("-p", "--priority", choices=PRIORITIES)
    p.add_argument("--assignee")
    p.add_argument("--tag")
    p.add_argument("-q", "--query")
    for flag in ("archived", "ready", "blocked"):
        p.add_argument("--" + flag, action="store_true")
    page(p)
    command("show", "Show a task and its 30 most recent events").add_argument("key")
    p = command("context", "Get the context needed to resume a task")
    p.add_argument("key")
    p.add_argument("--limit", type=int)
    p = edit("edit", "Edit task fields")
    p.add_argument("--title")
    task_options(p)
    command("claim", "Claim a specific task").add_argument("key")
    for name, label in (("link", "Add a task link"), ("unlink", "Remove a task link")):
        p = edit(name, label)
        p.add_argument("target", help="key of the prerequisite, parent or related task")
        p.add_argument("--type", dest="relation", choices=("depends_on", "parent", "related_to"),
                       default="depends_on", help="only depends_on blocks work (default)")
        p.add_argument("--reason")
    p = edit("publish", "Save an immutable artifact revision")
    p.add_argument("file", nargs="?", type=Path, default=None, help="import a file up to 16 MiB")
    p.add_argument("--text", help="provide UTF-8 text instead of a file")
    p.add_argument("--name", help="artifact name without a path (defaults to the file name)")
    p.add_argument("--media-type")
    p.add_argument("--expected-revision", type=int, help="current artifact revision (default 0 for a new artifact)")
    p = command("artifacts", "List artifact revisions for a project or task")
    p.add_argument("key", nargs="?")
    p.add_argument("--name")
    p.add_argument("--latest", action="store_true")
    page(p)
    p = command("read", "Read a specific artifact revision")
    p.add_argument("id")
    p.add_argument("--out", type=Path, help="save the entire artifact to a new file")
    page(p)
    for name, label in (("done", "Report a result and complete the task"),
                        ("handoff", "Hand off work to another agent"),
                        ("review", "Submit a result for review")):
        p = edit(name, label)
        p.add_argument("--summary", required=True)
        p.add_argument("--verification", required=True)
        p.add_argument("--next-step", required="next_step" in REPORT_FIELDS[name])
        if name != "done":
            p.add_argument("--to", dest="to_agent", required="to_agent" in REPORT_FIELDS[name])
        g = p.add_mutually_exclusive_group()
        g.add_argument("--artifact", dest="artifact_ids", action="append",
                       help="artifact revision ID (repeat for multiple revisions)")
        g.add_argument("--no-artifacts", dest="artifact_ids", action="store_const", const=[])
    for name, label in (("release", "Return your task to the queue"),
                        ("recover", "Requeue a task if its agent stopped (operator only)"),
                        ("reopen", "Reopen a completed task")):
        edit(name, label).add_argument("--reason", required=True)
    edit("archive", "Archive a task or project")
    edit("restore", "Restore an archived task or project")
    p = command("comment", "Add a comment to a task")
    p.add_argument("key")
    p.add_argument("text")
    p = command("log", "Show project or task events")
    p.add_argument("target", nargs="?")
    p.add_argument("--after", type=int)
    p.add_argument("--before", type=int)
    p.add_argument("--limit", type=int)
    p = command("inbox", "Read agent notifications in event order. Continue from next_after even on empty pages.")
    p.add_argument("project", nargs="?")
    p.add_argument("--after", type=int, help="last project event ID examined (default 0)")
    p.add_argument("--kind", choices=NOTIFICATION_KINDS)
    p.add_argument("--limit", type=int, help="events to examine per page, up to 200 (default 50)")
    command("backup", "Back up a project and its artifacts").add_argument("destination")
    p = command("board", "Start the local board on 127.0.0.1")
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
            raise TrackerError("wrong_project", "This command targets a different project.")
    scope = pin or project
    if path is not None:
        path = Path(path).expanduser()
        if not path.is_file():
            raise TrackerError("not_found", "Specify an existing project database file.")
        tracker = Tracker(path, actor, project=scope, create=False)
        if area_id is not None and area_id != tracker.area_id:
            raise TrackerError("wrong_project", "This file belongs to another workspace. Check the binding.")
        if tracker.project:
            return tracker
    else:
        scope = scope or catalog.list(os.getcwd())["matched_project"]
        if scope:
            return catalog.open(scope, actor)
    raise TrackerError("unbound", "Run tasks projects, then specify --project KEY. "
                                  "To create a project, run tasks init KEY NAME.")


def publish(db, file=None, text=None, **args):
    if (file is None) == (text is None):
        invalid("Provide either a file or --text.")
    if file is None:
        if "name" not in args:
            invalid("Specify --name when using --text.")
        return db.publish_artifact(text=text, **args)
    file = file.expanduser()
    if not file.is_file():
        invalid("Specify a regular file.")
    with file.open("rb") as source:
        data = source.read(MAX_BYTES + 1)
    args.setdefault("name", file.name)
    args.setdefault("media_type", mimetypes.guess_type(file.name)[0] or "application/octet-stream")
    return db.publish_bytes(data=data, **args)


def read(db, id, out=None, **args):
    if out is None:
        return db.get_artifact(id, **args)
    if args:
        invalid("Cannot use --offset or --limit with --out.")
    metadata, data = db.artifact_bytes(id)
    path = out.expanduser().absolute()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        raise TrackerError("conflict", "Choose a new file for the export.")
    with os.fdopen(fd, "wb") as target:
        target.write(data)
    return {**metadata, "path": str(path)}


def _scalar_option(value):
    # Python 3.9 argparse turns the literal value in --option=-- into an empty list.
    # These options take one string. A standalone -- still ends option parsing.
    return "--" if value == [] else value


def execute(cmd, args):
    actor = _scalar_option(args.pop("actor", os.environ.get("LOCAL_TASKS_ACTOR")))
    if actor is not None:
        actor = string(actor, "Agent name", 80)
    root = args.pop("root", None)
    catalog = Catalog(root if root is not None else default_root())
    path = args.pop("db", os.environ.get("LOCAL_TASKS_DB") if root is None else None)
    pin = args.pop("pin", os.environ.get("LOCAL_TASKS_PROJECT"))
    if pin is not None:
        pin = identifier(pin)
    catalog_id = args.pop("catalog_id", None)
    if catalog_id is not None and (cmd != "init" or root is None):
        invalid("Use --catalog-id only with init and --root.")
    area_id = args.pop("area_id", None)
    if area_id is not None and path is None:
        invalid("Use --area-id with --db.")
    if path is not None and root is not None:
        invalid("Specify either --root or --db.")
    if cmd == "office" and args.pop("demo", False):
        if pin or path is not None or args.get("project") or root is not None:
            invalid("Omit the project, catalog and database file when using --demo.")
        from tempfile import TemporaryDirectory
        from .demo import example
        from .office import snapshot
        with TemporaryDirectory(prefix="tasks-office-demo-") as temp:
            return snapshot(example(Path(temp)))
    if cmd in ("migrate", "init"):
        if pin or path is not None:
            invalid("Run init or migrate from the catalog without --project or --db.")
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
            invalid("Use the project catalog to change directory bindings.")
        if pin and identifier(args["key"]) != pin:
            raise TrackerError("wrong_project", "This command targets a different project.")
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
        # Reject ambiguous input instead of silently discarding an earlier ID or parent.
        for field in ("parent", "request_id"):
            if field in args:
                if len(args[field]) != 1:
                    invalid(f"Supply --{field.replace('_', '-')} only once.")
                args[field] = _scalar_option(args[field][0])
        return db.create_task(db.project, **args)
    if cmd == "inbox":
        return db.list_notifications(**args)
    if cmd in ("link", "unlink"):
        action = "add" if cmd == "link" else "remove"
        relation = args.pop("relation")
        if relation == "depends_on":
            return db.set_dependency(requires=args.pop("target"), action=action, **args)
        return db.set_relation(relation=relation, action=action, **args)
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
    # A committed write must still produce valid JSON on a pipe with a legacy encoding.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = arguments(argv)
    cmd = args.pop("command")
    config_format = args.pop("format", None)
    args.pop("json", None)
    markdown = args.pop("markdown", False)
    pretty = args.pop("pretty", False) or cmd == "config"
    try:
        result = execute(cmd, args)
        if result is not None:
            if markdown:
                from .office import markdown as render
                print(render(result))
            elif config_format == "codex":
                print(codex_config(result))
            else:
                print(json.dumps(result, ensure_ascii=False, indent=2 if pretty else None))
        return 0
    except KeyboardInterrupt:
        return 130
    except (TrackerError, OSError, sqlite3.Error) as exc:
        error = exc.as_dict() if isinstance(exc, TrackerError) else {"code": "storage", "message": str(exc)}
        print(json.dumps({"error": error}, ensure_ascii=False), file=sys.stderr)
        return 1
