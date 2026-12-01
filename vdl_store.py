"""
vdl_store.py - VDL's persistent history and queue (SQLite).

Every download is one row in `items`. Its state only changes through
Store.transition(), which checks the change against ALLOWED and writes an
`events` row in the same transaction, so the history of every item can be
explained afterwards ("why did this fail?").

Thread safety: one connection guarded by one lock, short transactions, WAL
journal so reads never wait for writes. Download progress is written by the
engine at most every few seconds (see DownloadManager), not on every update.

Only one VDL process may own the database at a time (a lock file); a second
desktop window runs without history instead of corrupting the first one's.
"""

import json
import os
import re
import shutil
import sqlite3
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:
    import fcntl
except ImportError:          # Windows: no lock file (single-instance is not enforced)
    fcntl = None

DB_NAME = "vdl.db"

# ----------------------------------------------------------------- states
PENDING = "pending"                  # collected, not started (Collect / Dropzone)
QUEUED = "queued"
STARTING = "starting"                # reading video info, choosing a method
DOWNLOADING = "downloading"
FINALIZING = "finalizing"            # merging / moving to the public folder
PAUSED = "paused"
RETRY_WAIT = "retry_wait"
WAITING_NETWORK = "waiting_network"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"
SKIPPED = "skipped"                  # already downloaded before (archive)
MISSING = "missing"                  # finished, but the file was deleted/moved outside VDL

STATES = (PENDING, QUEUED, STARTING, DOWNLOADING, FINALIZING, PAUSED, RETRY_WAIT,
          WAITING_NETWORK, DONE, FAILED, CANCELLED, SKIPPED, MISSING)
# States in which an item still "owns" its link (at most one such item per link)
ACTIVE_STATES = (QUEUED, STARTING, DOWNLOADING, FINALIZING, PAUSED, RETRY_WAIT, WAITING_NETWORK)
# States a running engine is responsible for; left over after a crash/kill
RUNNING_STATES = (STARTING, DOWNLOADING, FINALIZING)
FINAL_STATES = (DONE, FAILED, CANCELLED, SKIPPED, MISSING)

ALLOWED = {
    PENDING: {QUEUED, CANCELLED},
    QUEUED: {STARTING, PAUSED, CANCELLED, FAILED, SKIPPED},
    STARTING: {DOWNLOADING, FINALIZING, DONE, FAILED, CANCELLED, SKIPPED,
               PAUSED, RETRY_WAIT, WAITING_NETWORK},
    DOWNLOADING: {FINALIZING, DONE, FAILED, CANCELLED, PAUSED, RETRY_WAIT, WAITING_NETWORK},
    FINALIZING: {DONE, FAILED, CANCELLED, PAUSED, RETRY_WAIT, WAITING_NETWORK},
    PAUSED: {QUEUED, CANCELLED, FAILED},
    RETRY_WAIT: {QUEUED, CANCELLED, FAILED},
    WAITING_NETWORK: {QUEUED, CANCELLED, FAILED},
    FAILED: {QUEUED, CANCELLED},
    CANCELLED: {QUEUED},
    SKIPPED: {QUEUED},
    DONE: {MISSING},
    MISSING: {DONE},
}

INTERRUPTED_MESSAGE = "Stopped because VDL was closed - tap Retry to download it again"
MAX_AUTO_RESUMES = 3         # restarts in a row before VDL stops continuing an item by itself
TOO_MANY_RESTARTS_MESSAGE = ("VDL was closed several times while downloading this - "
                             "tap Retry to try again")

# Columns callers may set (everything except id/state/timestamps handled here)
FIELDS = ("url", "url_key", "source_key", "kind", "category", "site", "title", "uploader",
          "duration_s", "thumbnail_url", "quality", "method", "resumable", "bytes_done",
          "bytes_total", "file_path", "error", "error_kind", "attempts", "next_attempt_at",
          "started_at", "meta")


class StoreError(Exception):
    pass


class InvalidTransition(StoreError):
    pass


class DuplicateActive(StoreError):
    """The link already has an item that is queued or downloading."""


class StoreLocked(StoreError):
    """Another VDL process owns this database."""


# ----------------------------------------------------------------- schema
def _migration_1(conn):
    conn.executescript("""
        CREATE TABLE items (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,   -- ids are never reused
            url              TEXT    NOT NULL,
            url_key          TEXT    NOT NULL,
            source_key       TEXT,
            kind             TEXT    NOT NULL DEFAULT 'unknown',
            category         TEXT    NOT NULL DEFAULT 'Files',
            site             TEXT,
            title            TEXT,
            uploader         TEXT,
            duration_s       REAL,
            thumbnail_url    TEXT,
            quality          TEXT    NOT NULL DEFAULT 'best',
            state            TEXT    NOT NULL,
            method           TEXT,
            resumable        INTEGER,
            bytes_done       INTEGER NOT NULL DEFAULT 0,
            bytes_total      INTEGER,
            file_path        TEXT,
            error            TEXT,
            error_kind       TEXT,
            attempts         INTEGER NOT NULL DEFAULT 0,
            next_attempt_at  REAL,
            created_at       REAL    NOT NULL,
            updated_at       REAL    NOT NULL,
            started_at       REAL,
            finished_at      REAL,
            meta             TEXT
        );
        CREATE INDEX items_state    ON items(state);
        CREATE INDEX items_category ON items(category, finished_at);
        CREATE INDEX items_source   ON items(source_key);
        CREATE INDEX items_created  ON items(created_at);
        CREATE UNIQUE INDEX items_one_active_url ON items(url_key)
            WHERE state IN ('queued','starting','downloading','finalizing','paused',
                            'retry_wait','waiting_network');

        CREATE TABLE events (
            id         INTEGER PRIMARY KEY,
            item_id    INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            at         REAL    NOT NULL,
            from_state TEXT,
            to_state   TEXT    NOT NULL,
            detail     TEXT
        );
        CREATE INDEX events_item ON events(item_id, at);

        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """)


MIGRATIONS = [_migration_1]          # MIGRATIONS[n] upgrades user_version n -> n+1
SCHEMA_VERSION = len(MIGRATIONS)

# The active-states list in the unique index must match ACTIVE_STATES
assert set(re.findall(r"'(\w+)'", "'queued','starting','downloading','finalizing','paused',"
                      "'retry_wait','waiting_network'")) == set(ACTIVE_STATES)


# ----------------------------------------------------------------- helpers
_TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|igshid|si|feature|ref_src|ref_url|_r|mibextid)$", re.I)
_BTIH = re.compile(r"xt=urn:btih:([0-9a-z]+)", re.I)


def normalize_url(url):
    """
    Key used to recognise the same link written differently: trimmed, scheme and
    host lower-case, no #fragment, no tracking parameters (utm_*, si, fbclid...).
    Magnet links are keyed by their info-hash.
    """
    url = (url or "").strip()
    if url.lower().startswith("magnet:"):
        m = _BTIH.search(url)
        return f"magnet:btih:{m.group(1).lower()}" if m else url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme or not parts.netloc:
        return url
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not _TRACKING.match(k)]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path,
                       urlencode(query, doseq=True), ""))


def source_key(site, video_id):
    """Identity of a video independent of the link used ("Youtube:abc123")."""
    return f"{site}:{video_id}" if site and video_id else None


# ----------------------------------------------------------------- store
class Store:
    def __init__(self, path, lock=True):
        self.path = os.path.abspath(path)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._lock = threading.RLock()
        self._lock_file = None
        self.reset_reason = None     # set when a damaged history file was replaced
        if lock:
            self._acquire_process_lock()
        try:
            self._conn = self._connect()
        except Exception:
            self._release_process_lock()
            raise
        self.recovered = []          # ids put back in the queue by recover()
        self.gave_up = []            # ids recover() marked failed (interrupted too often)

    @classmethod
    def open_in(cls, folder):
        return cls(os.path.join(folder, DB_NAME))

    # ----- opening
    def _acquire_process_lock(self):
        if fcntl is None:
            return
        f = open(self.path + ".lock", "a+")
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise StoreLocked("VDL's history is in use by another VDL window")
        self._lock_file = f

    def _release_process_lock(self):
        if self._lock_file:
            try:
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_UN)
            finally:
                self._lock_file.close()
                self._lock_file = None

    def _connect(self):
        try:
            conn = self._open_and_migrate()
        except sqlite3.DatabaseError as e:
            # A damaged file must never stop VDL from starting: keep it aside
            # (for diagnosis) and start a fresh history.
            if not os.path.exists(self.path):
                raise
            aside = f"{self.path}.corrupt-{int(time.time())}"
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(self.path + suffix):
                    os.replace(self.path + suffix, aside + suffix)
            self.reset_reason = f"history file was damaged ({e}); kept as {os.path.basename(aside)}"
            conn = self._open_and_migrate()
        return conn

    def _open_and_migrate(self):
        conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA quick_check").fetchone()      # detects a damaged file early
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise StoreError(f"history was written by a newer VDL (schema {version})")
            if 0 < version < SCHEMA_VERSION:
                conn.close()
                # copy-then-migrate: the old file survives a failed upgrade
                shutil.copy2(self.path, f"{self.path}.bak-v{version}")
                conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
            for n in range(version, SCHEMA_VERSION):
                with conn:
                    MIGRATIONS[n](conn)
                    conn.execute(f"PRAGMA user_version = {n + 1}")
            return conn
        except Exception:
            conn.close()
            raise

    def close(self):
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
        self._release_process_lock()

    @property
    def schema_version(self):
        with self._lock:
            return self._conn.execute("PRAGMA user_version").fetchone()[0]

    # ----- items
    def create_item(self, url, state=QUEUED, detail=None, **fields):
        """Add a download; returns its id. Raises DuplicateActive if the link is already active."""
        if state not in STATES:
            raise StoreError(f"unknown state {state!r}")
        fields = self._clean(fields)
        fields.setdefault("url_key", normalize_url(url))
        now = time.time()
        cols = ["url", "state", "created_at", "updated_at"] + list(fields)
        vals = [url, state, now, now] + list(fields.values())
        with self._lock:
            try:
                with self._conn:
                    cur = self._conn.execute(
                        f"INSERT INTO items ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
                    item_id = cur.lastrowid
                    self._event(item_id, None, state, detail, now)
            except sqlite3.IntegrityError as e:
                if "url_key" in str(e) or "UNIQUE" in str(e).upper():
                    raise DuplicateActive(url) from None
                raise
        return item_id

    def update(self, item_id, **fields):
        """Change fields (not the state) of an item."""
        fields = self._clean(fields)
        if not fields:
            return
        fields["updated_at"] = time.time()
        sets = ",".join(f"{k}=?" for k in fields)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE items SET {sets} WHERE id=?", [*fields.values(), item_id])

    def transition(self, item_id, to_state, detail=None, **fields):
        """
        Move an item to a new state (checked against ALLOWED) and log it.
        Returns the previous state. Same-state calls only update fields.
        """
        if to_state not in STATES:
            raise StoreError(f"unknown state {to_state!r}")
        fields = self._clean(fields)
        now = time.time()
        with self._lock, self._conn:
            row = self._conn.execute("SELECT state FROM items WHERE id=?", (item_id,)).fetchone()
            if row is None:
                raise StoreError(f"no item {item_id}")
            old = row["state"]
            if old != to_state and to_state not in ALLOWED.get(old, ()):
                raise InvalidTransition(f"{old} -> {to_state}")
            fields["updated_at"] = now
            if old != to_state:
                fields["state"] = to_state
                if to_state in FINAL_STATES and to_state != MISSING:
                    fields.setdefault("finished_at", now)
                elif to_state in ACTIVE_STATES:
                    fields.setdefault("finished_at", None)
            sets = ",".join(f"{k}=?" for k in fields)
            try:
                self._conn.execute(f"UPDATE items SET {sets} WHERE id=?", [*fields.values(), item_id])
            except sqlite3.IntegrityError:
                raise DuplicateActive(item_id) from None
            if old != to_state:
                self._event(item_id, old, to_state, detail, now)
        return old

    def get(self, item_id):
        with self._lock:
            row = self._conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return self._row(row)

    def list_items(self, states=None, limit=None, newest_first=True):
        sql, args = "SELECT * FROM items", []
        if states:
            sql += f" WHERE state IN ({','.join('?' * len(states))})"
            args += list(states)
        sql += " ORDER BY created_at %s, id %s" % (("DESC",) * 2 if newest_first else ("ASC",) * 2)
        if limit:
            sql += " LIMIT ?"
            args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [self._row(r) for r in rows]

    def waiting(self):
        """Items waiting to be started again automatically (retry_wait / waiting_network)."""
        return self.list_items(states=(RETRY_WAIT, WAITING_NETWORK), newest_first=False)

    # ----- Collect (pending links)
    def pending(self):
        """Links collected for preview, oldest first."""
        return self.list_items(states=(PENDING,), newest_first=False)

    def find_pending(self, url):
        with self._lock:
            row = self._conn.execute("SELECT * FROM items WHERE url_key=? AND state=?",
                                     (normalize_url(url), PENDING)).fetchone()
        return self._row(row)

    # ----- Library
    LIBRARY_STATES = (DONE, MISSING)        # (skipped items are not kept - see vdl_core)
    CATEGORIES = ("Video", "Audio", "Torrents", "Files")

    def library(self, query=None, category=None, limit=1000):
        """
        Finished downloads, newest first. `query` matches title, site, uploader
        or file name (case-insensitive, every word must match); `category` is
        one of CATEGORIES or None for all.
        """
        sql = f"SELECT * FROM items WHERE state IN ({','.join('?' * len(self.LIBRARY_STATES))})"
        args = list(self.LIBRARY_STATES)
        if category:
            sql += " AND category = ?"
            args.append(category)
        for word in (query or "").split()[:8]:
            like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += (" AND (title LIKE ? ESCAPE '\\' OR site LIKE ? ESCAPE '\\'"
                    " OR uploader LIKE ? ESCAPE '\\' OR file_path LIKE ? ESCAPE '\\')")
            args += [like] * 4
        sql += " ORDER BY COALESCE(finished_at, updated_at) DESC, id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [self._row(r) for r in rows]

    def library_counts(self):
        """{'All': n, 'Video': n, ...} for the category filters."""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT category, COUNT(*) FROM items WHERE state IN "
                f"({','.join('?' * len(self.LIBRARY_STATES))}) GROUP BY category",
                self.LIBRARY_STATES).fetchall()
        counts = {c: 0 for c in self.CATEGORIES}
        for category, n in rows:
            counts[category if category in counts else "Files"] += n
        counts["All"] = sum(counts.values())
        return counts

    def find_active(self, url):
        """The item currently queued/downloading this link, or None."""
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM items WHERE url_key=? AND state IN ({','.join('?' * len(ACTIVE_STATES))})",
                (normalize_url(url), *ACTIVE_STATES)).fetchone()
        return self._row(row)

    def find_done(self, source):
        """Finished items of the same video (any link), newest first."""
        if not source:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM items WHERE source_key=? AND state=? ORDER BY finished_at DESC",
                (source, DONE)).fetchall()
        return [self._row(r) for r in rows]

    def delete(self, *item_ids):
        if not item_ids:
            return
        with self._lock, self._conn:
            self._conn.executemany("DELETE FROM items WHERE id=?", [(i,) for i in item_ids])

    def events(self, item_id):
        with self._lock:
            rows = self._conn.execute("SELECT * FROM events WHERE item_id=? ORDER BY at, id",
                                      (item_id,)).fetchall()
        return [dict(r) for r in rows]

    def count(self, state=None):
        with self._lock:
            if state:
                return self._conn.execute("SELECT COUNT(*) FROM items WHERE state=?", (state,)).fetchone()[0]
            return self._conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]

    # ----- start-up maintenance
    def recover(self):
        """
        Call once at start-up. Items a previous run left queued or running (app
        closed, crash, phone restarted) are put back in the queue so they
        continue by themselves; paused items stay paused. An item that was
        interrupted MAX_AUTO_RESUMES times in a row (e.g. it makes VDL crash)
        is marked failed instead, so VDL can't get stuck in a loop.
        Returns the ids now queued (self.recovered); self.gave_up lists the others.
        """
        queued, gave_up = [], []
        states = RUNNING_STATES + (QUEUED,)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT id, state, attempts FROM items WHERE state IN ({','.join('?' * len(states))}) "
                "ORDER BY created_at, id", states).fetchall()
        for row in rows:
            try:
                if row["attempts"] >= MAX_AUTO_RESUMES:
                    self.transition(row["id"], FAILED, detail="interrupted too often",
                                    error=TOO_MANY_RESTARTS_MESSAGE, error_kind="transient")
                    gave_up.append(row["id"])
                    continue
                self._requeue_after_restart(row["id"], row["state"], row["attempts"])
                queued.append(row["id"])
            except StoreError:
                pass
        self.recovered, self.gave_up = queued, gave_up
        return queued

    def _requeue_after_restart(self, item_id, state, attempts):
        now = time.time()
        with self._lock, self._conn:
            # running -> queued is not a normal transition; it only happens here
            self._conn.execute("UPDATE items SET state=?, attempts=?, updated_at=?, finished_at=NULL "
                               "WHERE id=?", (QUEUED, attempts + 1, now, item_id))
            self._event(item_id, state, QUEUED, "continuing after restart", now)

    def check_files(self, limit=500):
        """Mark finished items whose file is gone as missing (and back again)."""
        changed = []
        for item in self.list_items(states=(DONE, MISSING), limit=limit):
            path = item.get("file_path")
            if not path:
                continue
            exists = os.path.exists(path)
            if item["state"] == DONE and not exists:
                self.transition(item["id"], MISSING, detail="file not found")
                changed.append(item["id"])
            elif item["state"] == MISSING and exists:
                self.transition(item["id"], DONE, detail="file found again")
                changed.append(item["id"])
        return changed

    # ----- settings
    def get_setting(self, key, default=None):
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key, value):
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                               (key, json.dumps(value)))

    # ----- internals
    def _event(self, item_id, old, new, detail, at):
        self._conn.execute("INSERT INTO events(item_id, at, from_state, to_state, detail) VALUES(?,?,?,?,?)",
                           (item_id, at, old, new, (detail or None) and str(detail)[:500]))

    @staticmethod
    def _clean(fields):
        bad = set(fields) - set(FIELDS) - {"finished_at"}
        if bad:
            raise StoreError(f"unknown field(s): {', '.join(sorted(bad))}")
        out = dict(fields)
        if isinstance(out.get("meta"), (dict, list)):
            out["meta"] = json.dumps(out["meta"])
        for key in ("error", "title"):
            if isinstance(out.get(key), str):
                out[key] = out[key][:1000]
        return out

    @staticmethod
    def _row(row):
        if row is None:
            return None
        item = dict(row)
        if item.get("meta"):
            try:
                item["meta"] = json.loads(item["meta"])
            except ValueError:
                pass
        return item
