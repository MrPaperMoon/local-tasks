"""Build a local, source-only plugin. Never copy SQLite, caches or settings."""
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "local-tasks"
FILES = ("plugin.json", "mcp.json", "run.py", "assets/board.svg", "skills/tasks/SKILL.md",
         "local_tasks/*.py", "local_tasks/schema.sql", "local_tasks/agent.sql", "local_tasks/static/*.html",
         "local_tasks/static/*.css", "local_tasks/static/*.js")


def build(directory):
    manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
    if manifest["name"] != PLUGIN.name:
        raise ValueError("The plugin name must match the package directory")
    files = []
    for pattern in FILES:
        matches = sorted(PLUGIN.glob(pattern))
        if not matches:
            raise FileNotFoundError(pattern)
        for item in matches:
            if not item.is_file() or item.is_symlink() or not item.resolve().is_relative_to(PLUGIN):
                raise ValueError(item)
            files.append(item)
    directory.mkdir(exist_ok=True, parents=True)
    output = directory / (PLUGIN.name + ".zip")
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for item in files:
            # File order, timestamps and permissions are independent of the checkout.
            entry = ZipInfo(item.relative_to(PLUGIN.parent).as_posix(), (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100755 if item.name == "run.py" else 0o100644) << 16
            archive.writestr(entry, item.read_bytes(), compress_type=ZIP_DEFLATED)
    with ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise ValueError("Invalid plugin archive")
    return output


if __name__ == "__main__":
    print(build(ROOT / "dist"))
