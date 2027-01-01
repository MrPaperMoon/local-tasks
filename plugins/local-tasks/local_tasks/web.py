"""Loopback observer. One project per view and no task writes over HTTP."""
import errno
import hashlib
import http.client
import json
import os
import re
import shlex
import sys
import sqlite3
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .actions import TOOLS, call
from .catalog import Catalog
from .cli import binding, mcp_config
from .model import PROJECT_PATTERN, TrackerError, encode, invalid

STATIC = Path(__file__).with_name("static")
FILES = {
    "/style.css": (STATIC / "style.css", "text/css"),
    "/app.js": (STATIC / "app.js", "text/javascript"),
    "/ui.js": (STATIC / "ui.js", "text/javascript"),
    "/views.js": (STATIC / "views.js", "text/javascript"),
    "/icon.svg": (STATIC.parents[1] / "assets" / "board.svg", "image/svg+xml"),
}
ROUTE = re.compile(rf"(?:(/demo)|/p/({PROJECT_PATTERN}))?/(?:api/([a-z_]+))?")


def command_prefix(source, *, catalog_id=None):
    """Copyable commands address the exact catalog or database behind this view."""
    plugin = Path(__file__).resolve().parents[1]
    local = plugin.parent.name == "plugins" and (plugin.parent.parent / "tasks").is_file()
    args = ["./tasks"] if local else [sys.executable, "-B", str(plugin / "run.py")]
    if isinstance(source, Catalog):
        args.extend(["--catalog-id", catalog_id or source.identity(), "--root", str(source.root.resolve())])
    else:
        args.extend(binding(source))
    if os.name == "nt":
        return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in args)
    return shlex.join(args)


def instance(source):
    if isinstance(source, Catalog):
        return source.identity()
    # A replacement can have the very same project key and event counter.
    name = f"{source.project}:{source.path}:{source.storage_identity()}"
    return hashlib.sha256(("local-tasks:2:" + name).encode()).hexdigest()


class Server(ThreadingHTTPServer):
    daemon_threads = False
    request_queue_size = 32

    def __init__(self, source, port):
        self.source = source
        self.catalog = source if isinstance(source, Catalog) else None
        self._demo = self._temp = None
        self._lock = threading.Lock()
        super().__init__(("127.0.0.1", port), Handler)

    def demo(self):
        with self._lock:
            if self._demo is None:
                from .demo import example
                self._temp = tempfile.TemporaryDirectory(prefix="local-tasks-demo-")
                self._demo = example(Path(self._temp.name))
            return self._demo

    def server_close(self):
        super().server_close()
        if self._temp:
            self._temp.cleanup()


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalTasks"
    sys_version = ""
    timeout = 12

    def log_message(self, *args):
        pass

    def send(self, status, data=b"", mime="application/json", revision=None):
        if not isinstance(data, bytes):
            data = encode(data).encode("utf-8", errors="backslashreplace")
        self.send_response(status)
        if mime == "application/octet-stream":
            self.send_header("Content-Disposition", "attachment")
            self.send_header("Content-Type", mime)
        else:
            self.send_header("Content-Type", mime + "; charset=utf-8")
        if status != 304:
            self.send_header("Content-Length", str(len(data)))
        if revision is not None:
            self.send_header("ETag", f'"{revision}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; "
                         "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def problem(self, status, message):
        self.send(status, {"error": {"message": message}})

    def body(self):
        if self.headers.get_content_type() != "application/json":
            self.problem(415, "Ожидается application/json.")
            return
        length = int(self.headers.get("Content-Length", "-1"))
        if not 0 <= length <= 1024 * 1024:
            self.problem(413, "Некорректный размер запроса.")
            return
        args = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(args, dict):
            invalid("Ожидается объект JSON.")
        return args

    def dispatch(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self.problem(403, "Неверный адрес сервера.")
        if self.headers.get("Origin", "http://" + host) != "http://" + host:
            return self.problem(403, "Запросы с другого сайта запрещены.")
        path, get = urlsplit(self.path).path, self.command == "GET"
        if get and path in FILES:
            file, mime = FILES[path]
            return self.send(200, file.read_bytes(), mime)
        match = ROUTE.fullmatch(path)
        catalog = self.server.catalog
        if not match or (not catalog and (match[1] or match[2])):
            return self.problem(404, "Страница не найдена.")
        demo, key, action = match.groups()
        if get and not action:
            return self.send(200, (STATIC / "index.html").read_bytes(), "text/html")
        if self.headers.get("X-Local-Tasks") != "1":
            return self.problem(403, "Запросите данные из локальной доски.")
        db = self.server.demo() if demo else (catalog.open(key) if key else self.server.source)
        scope = instance(db)
        requested = self.headers.get("X-Local-Scope")
        if requested is not None and requested != scope:
            raise TrackerError("scope_changed", "Хранилище изменилось. Откройте доску заново.")
        if get and action == "info":
            mode = ("demo" if demo else "project" if key else "catalog" if catalog else "pinned")
            info = {"mode": mode, "instance": scope}
            if mode == "catalog":
                info["command"] = command_prefix(catalog, catalog_id=scope)
            return self.send(200, info)
        if catalog and not demo and not key:
            if action != "projects":
                return self.problem(404, "Сначала выберите проект.")
            if get:
                items = catalog.list()["projects"]
                return self.send(200, {"projects": [{"key": r["key"], "name": r["name"]} for r in items]})
            args = self.body()
            if args is None:
                return
            if set(args) != {"key", "name"}:
                invalid("Для новой области нужны ключ и название.")
            item = catalog.create(**args, actor="local-operator", catalog_id=scope)
            return self.send(201, {"key": item["key"], "name": item["name"]})

        if get and action == "board":
            # With no-store there may be no cached body for a browser to pair with a 304.
            # A polling client may instead ask for a small explicit unchanged response.
            poll = self.headers.get("X-Local-Revision")
            previous = poll or self.headers.get("If-None-Match", "").strip('"')
            result = db.board(previous)
            if result is None:
                if poll:
                    return self.send(200, {"unchanged": True}, revision=previous)
                return self.send(304, revision=previous)
            if not demo:
                result["command"] = command_prefix(db)
            return self.send(200, result, revision=result["revision"])
        if get and action == "config" and not demo:
            return self.send(200, mcp_config(db))
        if get or action not in TOOLS and action != "download":
            return self.problem(404, "Команда не найдена.")
        if action in TOOLS and not TOOLS[action]["annotations"]["readOnlyHint"]:
            return self.problem(403, "Изменения задач выполняют агенты через MCP или CLI.")
        args = self.body()
        if args is None:
            return
        if action == "download":
            if set(args) != {"id"}:
                invalid("Укажите ID редакции.")
            return self.send(200, db.artifact_bytes(args["id"])[1], "application/octet-stream")
        self.send(200, call(db, action, args))

    def do_GET(self):
        try:
            self.dispatch()
        except TrackerError as error:
            status = {"conflict": 409, "archived": 409, "scope_changed": 409, "not_found": 404,
                      "wrong_project": 404, "unknown_tool": 404, "busy": 503}.get(error.code, 400)
            self.send(status, {"error": error.as_dict()})
        except (ValueError, RecursionError):
            self.problem(400, "Некорректный запрос.")
        except (ConnectionError, TimeoutError):
            pass
        except (sqlite3.Error, OSError):
            self.problem(500, "Не удалось прочитать или записать локальные данные.")

    do_POST = do_GET


def same_board(source, port):
    """Reuse only a listener serving this exact folder or pinned project."""
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        client.request("GET", "/api/info", headers={"X-Local-Tasks": "1"})
        response = client.getresponse()
        return (response.status == 200 and
                json.loads(response.read(65536)).get("instance") == instance(source))
    except (OSError, http.client.HTTPException, ValueError, RecursionError, AttributeError):
        return False
    finally:
        client.close()


def serve(source, port=8765, open_browser=False):
    if not 0 <= port <= 65535:
        raise TrackerError("invalid", "Порт должен быть от 0 до 65535.")
    if open_browser:
        import webbrowser
    try:
        board = Server(source, port)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        if open_browser and same_board(source, port):
            webbrowser.open(f"http://127.0.0.1:{port}/")
            return
        raise TrackerError("port_busy", f"Порт {port} занят. Запустите доску с --port 0.") from exc
    with board as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        label = "Каталог" if server.catalog else f"Проект {source.project}"
        print(f"{url}\n{label} · для остановки нажмите Ctrl+C.", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
