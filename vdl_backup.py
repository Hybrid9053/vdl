"""
vdl_backup.py - Library backup and restore (v3.0 Phase 1). No Kivy.

A backup is one ZIP file the user keeps (VDL never uploads it anywhere):

    manifest.json   what the backup is: format, versions, counts, checksum,
                    and what is NOT included
    library.json    every row of VDL's history database (downloads, their
                    events, Spaces and memberships, playback positions,
                    subtitle records, removed-file records, stored settings,
                    the Plan: Continue / Up next / Done)
                    plus a copy of the app settings (settings.json)
    README.txt      the same in plain words, for a person opening the ZIP

The downloaded files themselves are NOT in a backup (they can be many GB);
the backup keeps each download's file path, so a restored entry finds its
file when the file is still there. See docs/LIBRARY-BACKUP-FORMAT.md.

Restoring only ADDS to the current Library - it never removes or changes
what is there:
* the whole backup is checked first (ZIP, size limits, format, checksum,
  every row); a damaged or newer-format backup is refused before anything
  is touched, never half-applied;
* a copy of the current database is saved first (vdl.db.before-restore-*);
* everything is added in ONE transaction - all of it or nothing;
* downloads already in the Library (same file, or the same download) are
  skipped; downloads removed from the Library after the backup was made stay
  removed; interrupted downloads come back as failed ("tap Retry") so
  nothing starts downloading by itself; entries whose file is not on this
  device are marked "file was deleted or moved";
* Spaces are merged by name; a saved playback position or Plan entry never
  replaces one that exists; the current app settings are not changed.
"""

import errno
import hashlib
import json
import math
import os
import time
import zipfile
from datetime import datetime, timezone

import vdl_store
from vdl_store import (ACTIVE_STATES, DONE, FAILED, MISSING, PENDING, STATES, SUBTITLE_KINDS,
                       SCHEMA_VERSION, normalize_url)

FORMAT = "vdl-library-backup"
FORMAT_VERSION = 1
BACKUP_FOLDER = "VDL backups"            # inside the download folder (vdl_legacy skips it: same name there)
PREFIX = "VDL-library-"
MAX_BACKUP_BYTES = 100 * 1024 * 1024     # a ZIP larger than this is not a VDL backup
MAX_JSON_BYTES = 256 * 1024 * 1024       # unpacked library.json (zip-bomb guard)
MAX_MANIFEST_BYTES = 1024 * 1024
RESTORED_MESSAGE = "Restored from a backup - tap Retry to download it again"

NOT_INCLUDED = [
    "The downloaded files themselves (videos, music, torrents, other files) - only their names and "
    "where they were saved",
    "Library pictures (thumbnails) - VDL makes them again",
    "Partly downloaded files",
    "Subtitle files themselves - only which subtitles belong to which download",
]

# Columns of each table and the kinds of value they may hold. A backup with
# an unknown column or a value of the wrong kind is refused (never trimmed).
# Ids must be whole numbers; other number columns accept any number, because
# SQLite keeps e.g. a size a site reported as 1234.5 as it is - VDL's own
# backup must never be refused for what VDL itself stored.
_ID, _STR = (int,), (str,)
_INT = _NUM = (int, float)
_N = (type(None),)
PLAN_TIME_MAX = 4e9            # (year 2096) a Plan time beyond this is damage, not a date
COLUMNS = {
    "items": {
        "id": _ID, "url": _STR, "url_key": _STR, "source_key": _STR + _N, "kind": _STR,
        "category": _STR, "site": _STR + _N, "title": _STR + _N, "uploader": _STR + _N,
        "duration_s": _NUM + _N, "thumbnail_url": _STR + _N, "quality": _STR, "state": _STR,
        "method": _STR + _N, "resumable": _INT + _N, "bytes_done": _INT, "bytes_total": _INT + _N,
        "file_path": _STR + _N, "error": _STR + _N, "error_kind": _STR + _N, "attempts": _INT,
        "next_attempt_at": _NUM + _N, "created_at": _NUM, "updated_at": _NUM,
        "started_at": _NUM + _N, "finished_at": _NUM + _N, "meta": _STR + _N,
        "library_thumb": _STR + _N},
    "events": {"id": _ID, "item_id": _ID, "at": _NUM, "from_state": _STR + _N, "to_state": _STR,
               "detail": _STR + _N},
    "spaces": {"id": _ID, "name": _STR, "created_at": _NUM, "sort": _INT},
    "space_items": {"space_id": _ID, "item_id": _ID, "added_at": _NUM},
    "playback": {"item_id": _ID, "position_ms": _INT, "duration_ms": _INT + _N, "finished": _INT,
                 "last_played_at": _NUM, "subtitle": _STR + _N, "audio_track": _STR + _N},
    "subtitles": {"id": _ID, "item_id": _ID, "language": _STR + _N, "kind": _STR, "path": _STR,
                  "format": _STR + _N, "match": _STR + _N, "added_at": _NUM},
    "removed_files": {"path": _STR, "removed_at": _NUM},
    "settings": {"key": _STR, "value": _STR},
    "plan_items": {"item_id": _ID, "added_at": _NUM, "started_at": _NUM + _N, "done_at": _NUM + _N},
}
TABLES = tuple(COLUMNS)
assert TABLES == vdl_store.Store.BACKUP_TABLES
# The schema each table first appears in. A backup holds exactly the tables
# of its own schema: a schema-3 backup (made before the Plan, v3.0 Phase 1)
# has no plan_items and is still restored - as an empty Plan.
SINCE_SCHEMA = {"plan_items": 4}


def tables_for(schema):
    """The tables a backup of this database schema holds."""
    return tuple(t for t in TABLES if SINCE_SCHEMA.get(t, 1) <= schema)


class BackupError(Exception):
    """
    A backup could not be made or used. `code` says why (the app shows its own
    words for it); `detail` is for the log and the details line.
      export:  "no-space", "not-writable", "failed"
      restore: "unreadable", "not-zip", "too-large", "not-vdl", "newer", "damaged", "failed"
    """

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


# ----------------------------------------------------------------- export
def backup_folder(download_folder):
    return os.path.join(download_folder, BACKUP_FOLDER)


def backup_name(now=None):
    return PREFIX + time.strftime("%Y-%m-%d-%H%M%S", time.localtime(now or time.time())) + ".zip"


def _read_settings(settings_path):
    """-> (value for library.json, short status for the manifest)."""
    if not settings_path or not os.path.exists(settings_path):
        return None, "none saved yet"
    try:
        with open(settings_path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise BackupError("failed", f"could not read the settings: {e}") from e
    try:
        return json.loads(text), "included"
    except ValueError:
        return {"unparsed_settings_json": text}, "included as text (the file was not valid JSON)"


def _readme(manifest):
    counts = manifest["counts"]
    lines = [
        "VDL Library backup",
        "==================",
        "",
        f"Made {manifest['created_at']} by VDL {manifest['app_version']} ({manifest['platform']}).",
        "",
        "Included:",
        f"  - {counts['items']} entries of the download history and Library",
        f"  - {counts['spaces']} Spaces and which downloads are in them",
        f"  - {counts['playback']} saved playback positions",
        f"  - {counts.get('plan_items', 0)} entries of your Plan (Continue, Up next, Done)",
        f"  - {counts['subtitles']} subtitle records, {counts['removed_files']} removed-file records",
        f"  - app settings: {manifest['settings']}",
        "",
        "Not included:",
    ] + [f"  - {x}" for x in manifest["not_included"]] + [
        "",
        "To restore: VDL > Settings > Restore from a backup. Restoring only adds to the",
        "Library on that device; nothing there is removed or changed.",
        "",
        "Format: manifest.json + library.json (UTF-8 JSON); see docs/LIBRARY-BACKUP-FORMAT.md",
        "in VDL's source code.",
    ]
    return "\n".join(lines) + "\n"


def export_library(store, dest_folder, settings_path=None, app_version="", platform="", now=None):
    """
    Write a backup ZIP into dest_folder (created when missing) and check it by
    reading it back. -> {"path", "size", "counts", "manifest"}.
    Raises BackupError; a failed export never leaves a partial file behind.
    """
    now = now or time.time()
    try:
        tables = store.snapshot()
    except Exception as e:
        raise BackupError("failed", f"could not read the Library: {e!r}") from e
    settings, settings_status = _read_settings(settings_path)
    library = {"schema_version": store.schema_version, "tables": tables, "settings_json": settings}
    payload = json.dumps(library, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "app": "VDL",
        "app_version": app_version,
        "platform": platform,
        "created_at": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "created_at_ts": now,
        "schema_version": library["schema_version"],
        "counts": {t: len(rows) for t, rows in tables.items()},
        "library_json": {"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload)},
        "settings": settings_status,
        "not_included": NOT_INCLUDED,
    }
    try:
        os.makedirs(dest_folder, exist_ok=True)
    except OSError as e:
        raise BackupError(_os_code(e), str(e)) from e
    dest = os.path.join(dest_folder, backup_name(now))
    n = 2
    while os.path.exists(dest):
        dest = os.path.join(dest_folder, backup_name(now)[:-4] + f" ({n}).zip")
        n += 1
    tmp = dest + ".tmp"
    try:
        with open(tmp, "wb") as f:
            with zipfile.ZipFile(f, "w", compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr("manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False))
                z.writestr("library.json", payload)
                z.writestr("README.txt", _readme(manifest))
            _sync(f)                           # on disk before the rename (power loss, hard kill)
        read_backup(tmp)                       # proves the file on disk is complete and valid
        os.replace(tmp, dest)
        _sync_folder(dest_folder)              # ... and the rename too
    except BackupError:
        _remove(tmp)
        raise
    except OSError as e:
        _remove(tmp)
        raise BackupError(_os_code(e), str(e)) from e
    return {"path": dest, "size": os.path.getsize(dest), "counts": manifest["counts"], "manifest": manifest}


def list_backups(folder):
    """Backups in folder, newest first -> [{"path", "name", "size", "mtime"}]."""
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        if not name.lower().endswith(".zip"):
            continue
        path = os.path.join(folder, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        if os.path.isfile(path):
            out.append({"path": path, "name": name, "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda b: b["mtime"], reverse=True)
    return out


def _os_code(error):
    if getattr(error, "errno", None) == 28 or "space" in str(error).lower():
        return "no-space"
    if isinstance(error, PermissionError) or getattr(error, "errno", None) in (13, 30):
        return "not-writable"
    return "failed"


def _sync(f):
    """Flush a written file to the disk. A file system that can't sync (EINVAL,
    ENOTSUP) is accepted as before; a real write error (EIO, ENOSPC) fails the export."""
    f.flush()
    try:
        os.fsync(f.fileno())
    except OSError as e:
        if e.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP):
            raise


def _sync_folder(folder):
    """Make the rename itself durable. Best effort: not possible on Windows or on
    some file systems, and the backup is already complete either way."""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


# ----------------------------------------------------------------- reading and checking
def _read_member(z, name, limit):
    try:
        info = z.getinfo(name)
    except KeyError:
        raise BackupError("not-vdl", f"{name} missing") from None
    if info.file_size > limit:
        raise BackupError("too-large", f"{name} is {info.file_size} bytes")
    with z.open(info) as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise BackupError("too-large", f"{name} unpacks to more than {limit} bytes")
    return data


def read_backup(path):
    """
    Open and fully check a backup -> {"manifest", "tables", "settings_json"}.
    Raises BackupError (nothing is changed anywhere).
    """
    try:
        size = os.path.getsize(path)
    except OSError as e:
        raise BackupError("unreadable", str(e)) from e
    if size > MAX_BACKUP_BYTES:
        raise BackupError("too-large", f"{size} bytes")
    try:
        is_zip = zipfile.is_zipfile(path)
    except OSError as e:
        raise BackupError("unreadable", str(e)) from e
    if not is_zip:
        raise BackupError("not-zip")
    try:
        with zipfile.ZipFile(path) as z:
            manifest_raw = _read_member(z, "manifest.json", MAX_MANIFEST_BYTES)
            try:
                manifest = json.loads(manifest_raw.decode("utf-8"))
            except ValueError as e:
                raise BackupError("damaged", f"manifest.json: {e}") from e
            if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
                raise BackupError("not-vdl", "not a VDL Library backup")
            version = manifest.get("format_version")
            if not isinstance(version, int) or isinstance(version, bool) or version < 1:
                raise BackupError("damaged", f"format_version {version!r}")
            if version > FORMAT_VERSION:
                raise BackupError("newer", f"format version {version}")
            payload = _read_member(z, "library.json", MAX_JSON_BYTES)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, NotImplementedError) as e:
        raise BackupError("damaged", repr(e)) from e
    except OSError as e:
        raise BackupError("damaged", repr(e)) from e
    expected = manifest.get("library_json") or {}
    if hashlib.sha256(payload).hexdigest() != expected.get("sha256") or len(payload) != expected.get("bytes"):
        raise BackupError("damaged", "library.json does not match its checksum")
    try:
        library = json.loads(payload.decode("utf-8"))
    except ValueError as e:
        raise BackupError("damaged", f"library.json: {e}") from e
    if not isinstance(library, dict) or not isinstance(library.get("tables"), dict):
        raise BackupError("damaged", "library.json has no tables")
    schema = library.get("schema_version")
    if not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
        raise BackupError("damaged", f"schema_version {schema!r}")
    if schema > SCHEMA_VERSION:
        raise BackupError("newer", f"database schema {schema}")
    tables = library["tables"]
    expected_tables = tables_for(schema)
    _check_tables(tables, expected_tables)
    counts = manifest.get("counts")
    if counts != {t: len(tables[t]) for t in expected_tables}:
        raise BackupError("damaged", "row counts do not match the manifest")
    for table in TABLES:                       # (an older schema's backup: the newer tables are empty)
        tables.setdefault(table, [])
    return {"manifest": manifest, "tables": tables, "settings_json": library.get("settings_json")}


def _check_tables(tables, expected_tables=TABLES):
    if set(tables) != set(expected_tables):
        raise BackupError("damaged", f"tables {sorted(tables)}")
    for table in expected_tables:
        columns = COLUMNS[table]
        rows = tables[table]
        if not isinstance(rows, list):
            raise BackupError("damaged", f"{table} is not a list")
        for n, row in enumerate(rows):
            if not isinstance(row, dict) or set(row) != set(columns):
                extra = sorted(set(row) - set(columns)) if isinstance(row, dict) else []
                missing = sorted(set(columns) - set(row)) if isinstance(row, dict) else []
                raise BackupError("damaged", f"{table} row {n}: columns (extra {extra}, missing {missing})")
            for col, kinds in columns.items():
                value = row[col]
                if isinstance(value, bool) or not isinstance(value, kinds):
                    raise BackupError("damaged", f"{table} row {n}: {col}={value!r}")
    items = tables["items"]
    ids = [r["id"] for r in items]
    if len(set(ids)) != len(ids):
        raise BackupError("damaged", "two downloads with the same id")
    ids = set(ids)
    for r in items:
        if r["state"] not in STATES:
            raise BackupError("damaged", f"download {r['id']}: state {r['state']!r}")
    space_ids = {r["id"] for r in tables["spaces"]}
    if len(space_ids) != len(tables["spaces"]) or any(not r["name"].strip() for r in tables["spaces"]):
        raise BackupError("damaged", "Spaces")
    for table in ("events", "space_items", "playback", "subtitles", "plan_items"):
        for r in tables.get(table, ()):
            if r["item_id"] not in ids:
                raise BackupError("damaged", f"{table}: refers to a missing download {r['item_id']}")
    for r in tables.get("plan_items", ()):         # (v3.0 Phase 2) the Plan shows these times as dates
        for col in ("added_at", "started_at", "done_at"):
            value = r[col]
            if value is not None and not (math.isfinite(value) and 0 <= value <= PLAN_TIME_MAX):
                raise BackupError("damaged", f"plan_items: {col}={value!r} for download {r['item_id']}")
    for r in tables["events"]:
        if r["to_state"] not in STATES or (r["from_state"] is not None and r["from_state"] not in STATES):
            raise BackupError("damaged", f"event {r['id']}: state")
    for r in tables["space_items"]:
        if r["space_id"] not in space_ids:
            raise BackupError("damaged", f"space_items: refers to a missing Space {r['space_id']}")
    for r in tables["subtitles"]:
        if r["kind"] not in SUBTITLE_KINDS:
            raise BackupError("damaged", f"subtitle {r['id']}: kind {r['kind']!r}")


# ----------------------------------------------------------------- restore (merge)
def _abs(path):
    return os.path.abspath(path) if path else None


def _merge(conn, backup, now, exists=os.path.exists):
    """Add the backup's rows to the open transaction on conn. -> plan/result counts."""
    tables = backup["tables"]
    stats = {"items": len(tables["items"]), "added": 0, "already": 0, "removed_since": 0,
             "missing_files": 0, "interrupted": 0, "spaces_added": 0, "spaces_merged": 0,
             "memberships_added": 0, "playback_added": 0, "subtitles_added": 0, "plan_added": 0}
    made_at = backup["manifest"].get("created_at_ts") or 0
    by_path, by_identity, active, pending = {}, {}, set(), set()
    for item_id, url_key, created_at, path, state in conn.execute(
            "SELECT id, url_key, created_at, file_path, state FROM items"):
        if path:
            by_path[_abs(path)] = item_id
        by_identity[(url_key, created_at)] = item_id
        if state in ACTIVE_STATES:
            active.add(url_key)
        elif state == PENDING:
            pending.add(url_key)
    removed = {p: at for p, at in conn.execute("SELECT path, removed_at FROM removed_files")}
    events = {}
    for e in tables["events"]:
        events.setdefault(e["item_id"], []).append(e)

    id_map = {}
    for item in sorted(tables["items"], key=lambda r: r["id"]):
        path = _abs(item["file_path"])
        url_key = item["url_key"] or normalize_url(item["url"])
        same = (by_path.get(path) if path else None) or by_identity.get((url_key, item["created_at"]))
        if same is not None:
            id_map[item["id"]] = same                     # (its Spaces etc. still merge onto it)
            stats["already"] += 1
            continue
        if path and path in removed and removed[path] >= made_at:
            stats["removed_since"] += 1                   # removed from the Library after the backup
            continue
        row = {k: v for k, v in item.items() if k != "id"}
        row["url_key"], row["library_thumb"] = url_key, None
        state, note = item["state"], None
        if state in ACTIVE_STATES:
            if url_key in active:
                stats["already"] += 1
                continue
            state, note = FAILED, "restored from a backup (was interrupted)"
            row.update(error=RESTORED_MESSAGE, error_kind="transient", next_attempt_at=None,
                       finished_at=item["finished_at"] or item["updated_at"])
            stats["interrupted"] += 1
        elif state == PENDING and url_key in pending:
            stats["already"] += 1
            continue
        elif state in (DONE, MISSING) and path:
            state = DONE if exists(path) else MISSING
            if state == MISSING:
                stats["missing_files"] += 1
        row["state"] = state
        cols = list(row)
        cur = conn.execute(f"INSERT INTO items ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                           [row[c] for c in cols])
        new_id = id_map[item["id"]] = cur.lastrowid
        conn.executemany(
            "INSERT INTO events(item_id, at, from_state, to_state, detail) VALUES (?, ?, ?, ?, ?)",
            [(new_id, e["at"], e["from_state"], e["to_state"], e["detail"])
             for e in sorted(events.get(item["id"], ()), key=lambda e: (e["at"], e["id"]))])
        conn.execute("INSERT INTO events(item_id, at, from_state, to_state, detail) VALUES (?, ?, ?, ?, ?)",
                     (new_id, now, item["state"] if state != item["state"] else None, state,
                      note or "restored from a backup"))
        if path:
            by_path[path] = new_id
        by_identity[(url_key, item["created_at"])] = new_id
        if state == PENDING:
            pending.add(url_key)
        stats["added"] += 1

    space_map = {}
    names = {name.lower(): sid for sid, name in conn.execute("SELECT id, name FROM spaces")}
    for sp in sorted(tables["spaces"], key=lambda r: r["id"]):
        name = " ".join(sp["name"].split())[:40]          # (as Store._space_name)
        if name.lower() in names:
            space_map[sp["id"]] = names[name.lower()]
            stats["spaces_merged"] += 1
            continue
        cur = conn.execute("INSERT INTO spaces(name, created_at, sort) VALUES (?, ?, ?)",
                           (name, sp["created_at"], sp["sort"]))
        space_map[sp["id"]] = names[name.lower()] = cur.lastrowid
        stats["spaces_added"] += 1
    for m in tables["space_items"]:
        if m["item_id"] in id_map and m["space_id"] in space_map:
            cur = conn.execute("INSERT OR IGNORE INTO space_items(space_id, item_id, added_at) VALUES (?, ?, ?)",
                               (space_map[m["space_id"]], id_map[m["item_id"]], m["added_at"]))
            stats["memberships_added"] += cur.rowcount
    for p in tables["playback"]:
        if p["item_id"] in id_map:
            cur = conn.execute(
                "INSERT OR IGNORE INTO playback(item_id, position_ms, duration_ms, finished, last_played_at,"
                " subtitle, audio_track) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (id_map[p["item_id"]], p["position_ms"], p["duration_ms"], p["finished"],
                 p["last_played_at"], p["subtitle"], p["audio_track"]))
            stats["playback_added"] += cur.rowcount
    for s in tables["subtitles"]:
        if s["item_id"] in id_map:
            cur = conn.execute(
                "INSERT OR IGNORE INTO subtitles(item_id, language, kind, path, format, match, added_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (id_map[s["item_id"]], s["language"], s["kind"], s["path"], s["format"], s["match"],
                 s["added_at"]))
            stats["subtitles_added"] += cur.rowcount
    for p in tables.get("plan_items", ()):                 # (a Plan entry that exists is never changed)
        if p["item_id"] in id_map:
            cur = conn.execute(
                "INSERT OR IGNORE INTO plan_items(item_id, added_at, started_at, done_at) VALUES (?, ?, ?, ?)",
                (id_map[p["item_id"]], p["added_at"], p["started_at"], p["done_at"]))
            stats["plan_added"] += cur.rowcount
    conn.executemany("INSERT OR IGNORE INTO removed_files(path, removed_at) VALUES (?, ?)",
                     [(r["path"], r["removed_at"]) for r in tables["removed_files"]])
    conn.executemany("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                     [(r["key"], r["value"]) for r in tables["settings"]])
    return stats


def plan_restore(store, backup, now=None):
    """What restore() would do, without changing anything (a rolled-back run)."""
    try:
        return store.merge(lambda conn: _merge(conn, backup, now or time.time()), dry_run=True)
    except Exception as e:
        raise BackupError("failed", repr(e)) from e


def restore(store, backup, now=None):
    """
    Add a checked backup (read_backup()) to the Library. A copy of the current
    database is saved first; then all rows are added in one transaction.
    -> counts (see _merge) plus "safety_copy": the copy's path.
    """
    now = now or time.time()
    copy = f"{store.path}.before-restore-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}"
    try:
        store.copy_to(copy)
    except Exception as e:
        raise BackupError(_os_code(e) if isinstance(e, OSError) else "failed",
                          f"could not save a copy of the current Library first: {e!r}") from e
    try:
        stats = store.merge(lambda conn: _merge(conn, backup, now))
    except Exception as e:
        raise BackupError("failed", repr(e)) from e
    stats["safety_copy"] = copy
    return stats
