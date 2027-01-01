"""Immutable, task-local artifact revisions. Paths are only handled by the CLI."""
import base64
import binascii
import hashlib
import re
from uuid import uuid4

from .model import TrackerError, boolean, identifier, integer, invalid, now, string

MAX_BYTES = 16 * 1024 * 1024
CHUNK = 128 * 1024
META = "id, task, name, revision, media_type, size, sha256, actor, created_at"
LATEST = """NOT EXISTS (SELECT 1 FROM artifacts newer WHERE newer.task=a.task
            AND newer.name=a.name AND newer.revision>a.revision)"""


def artifact_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"art_[0-9a-f]{32}", value):
        invalid("Enter an artifact revision ID.")
    return value


def manifest(db, key, ids=None):
    """No BLOB reads when resolving context. An explicit list pins exact revisions."""
    query = f"SELECT {META} FROM artifacts AS a WHERE a.task=?"
    if ids is None:
        return [dict(r) for r in db.execute(query + " AND " + LATEST + " ORDER BY name", (key,))]
    if not isinstance(ids, list):
        invalid("Provide a list of artifact revision IDs.")
    result, seen = [], set()
    for item in ids:
        item = artifact_id(item)
        if item in seen:
            invalid("The same artifact revision appears more than once.")
        seen.add(item)
        row = db.execute(query + " AND id=?", (key, item)).fetchone()
        if not row:
            raise TrackerError("not_found", "This task has no such artifact revision.")
        result.append(dict(row))
    return result


def payload(text, data_base64):
    if (text is None) == (data_base64 is None):
        invalid("Provide either text or data_base64.")
    if text is not None:
        try:
            return text.encode("utf-8")
        except (AttributeError, UnicodeError):
            invalid("Expected UTF-8 text.")
    try:
        return base64.b64decode(data_base64, validate=True)
    except (binascii.Error, ValueError, TypeError):
        invalid("Invalid base64 data.")


class Artifacts:
    def publish_artifact(self, key, version, name, *, text=None, data_base64=None, media_type=None,
                         expected_revision=0, actor=None):
        data = payload(text, data_base64)
        mime = media_type if media_type is not None else (
            "text/plain" if text is not None else "application/octet-stream")
        return self.publish_bytes(key, version, name, data, media_type=mime,
                                  expected_revision=expected_revision, actor=actor)

    def publish_bytes(self, key, version, name, data, *, media_type="application/octet-stream",
                      expected_revision=0, actor=None):
        key, actor = identifier(key, task=True), self._actor(actor)
        name = string(name, "Artifact name", 180)
        if name in (".", "..") or "/" in name or "\\" in name:
            invalid("Specify an artifact name without a path.")
        media_type = string(media_type, "Media type", 100)
        if not re.fullmatch(r"[a-zA-Z0-9.+_-]+/[a-zA-Z0-9.+_-]+", media_type):
            invalid("Use a MIME type without parameters, such as text/plain.")
        integer(expected_revision, "expected_revision", 0)
        if not isinstance(data, bytes) or len(data) > MAX_BYTES:
            invalid("An artifact revision cannot exceed 16 MiB.")
        digest = hashlib.sha256(data).hexdigest()
        with self._db(write=True) as db:
            task = self._writable(db, key, version)
            self._owner(task, actor)
            if task["status"] == "done":
                raise TrackerError("closed", "Reopen the task first.")
            current = db.execute("SELECT coalesce(max(revision),0) FROM artifacts WHERE task=? AND name=?",
                                 (key, name)).fetchone()[0]
            if current != expected_revision:
                raise TrackerError("conflict", "The artifact revision has changed.",
                                   current_revision=current)
            stamp, ref = now(), "art_" + uuid4().hex
            db.execute(f"INSERT INTO artifacts({META},body) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (ref, key, name, current+1, media_type, len(data), digest, actor, stamp, data))
            item = manifest(db, key, [ref])[0]
            # Revisions have their own compare-and-swap. Publishing never races an
            # unobserved output into a report: the report records exact IDs.
            self._event(db, task["project"], key, actor, "artifact_published", item, stamp)
            db.execute("UPDATE tasks SET updated_at=? WHERE key=?", (stamp, key))
            return item

    def list_artifacts(self, key=None, *, name=None, latest=False, limit=50, offset=0):
        integer(limit, "limit", 1, 200)
        integer(offset, "offset", 0)
        conditions, args = [], []
        if key is not None:
            key = identifier(key, task=True)
            conditions.append("task=?")
            args.append(key)
        if name is not None:
            conditions.append("name=?")
            args.append(string(name, "Artifact name", 180))
        if boolean(latest):
            conditions.append(LATEST)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with self._db() as db:
            if key:
                self._get(db, key, True)
            rows = db.execute(f"SELECT {META} FROM artifacts a" + where
                              + " ORDER BY a.rowid DESC LIMIT ? OFFSET ?", (*args, limit+1, offset))
            result = [dict(r) for r in rows]
        return {"artifacts": result[:limit], "next_offset": offset+limit if len(result)>limit else None}

    def artifact_bytes(self, id):
        with self._db() as db:
            row = db.execute(f"SELECT {META}, body FROM artifacts WHERE id=?", (artifact_id(id),)).fetchone()
            if not row:
                raise TrackerError("not_found", "Artifact revision not found.")
            meta = dict(row)
            data = meta.pop("body")
            if hashlib.sha256(data).hexdigest() != meta["sha256"]:
                raise TrackerError("storage", "The artifact checksum does not match.")
            return meta, data

    def get_artifact(self, id, *, offset=0, limit=CHUNK):
        integer(offset, "offset", 0)
        integer(limit, "limit", 1, CHUNK)
        meta, data = self.artifact_bytes(id)
        if offset > len(data):
            invalid("The offset exceeds the artifact size.")
        part = data[offset:offset+limit]
        end = offset + len(part)
        item = dict(meta, offset=offset, next_offset=end if end < len(data) else None)
        if offset == 0 and end == len(data) and b"\0" not in data:
            try:
                return dict(item, text=data.decode("utf-8"))
            except UnicodeDecodeError:
                pass
        return dict(item, data_base64=base64.b64encode(part).decode("ascii"))
