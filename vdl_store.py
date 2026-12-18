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

import vdl_plan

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
    MISSING: {DONE, QUEUED},          # (v3.0 Phase 3) "Download again" when the file is gone
}

INTERRUPTED_MESSAGE = "Stopped because VDL was closed - tap Retry to download it again"
MAX_AUTO_RESUMES = 3         # restarts in a row before VDL stops continuing an item by itself
TOO_MANY_RESTARTS_MESSAGE = ("VDL was closed several times while downloading this - "
                             "tap Retry to try again")

# Columns callers may set (everything except id/state/timestamps handled here)
FIELDS = ("url", "url_key", "source_key", "kind", "category", "site", "title", "uploader",
          "duration_s", "thumbnail_url", "quality", "method", "resumable", "bytes_done",
          "bytes_total", "file_path", "error", "error_kind", "attempts", "next_attempt_at",
          "started_at", "meta", "library_thumb")
SUBTITLE_KINDS = ("embedded", "uploader", "auto", "file", "provider")
FINISHED_FRACTION = 0.95      # watched this much (or to the last 10 s) = finished
MIN_RESUME_MS = 5000          # less than this watched = start from the beginning


class StoreError(Exception):
    pass


class InvalidTransition(StoreError):
    pass


class DuplicateActive(StoreError):
    """The link already has an item that is queued or downloading."""


class StoreLocked(StoreError):
    """Another VDL process owns this database."""


class HistoryUnavailable(StoreError):
    """
    The history exists but can't be opened or upgraded right now (storage
    full, no permission, locked...). The file is left exactly as it was;
    str(e) is a short reason for the user.
    """


# SQLite messages that really mean "this file is damaged" (everything else -
# full storage, permissions, locks, a failed upgrade - leaves the file alone)
_CORRUPTION_MARKERS = ("malformed", "not a database", "file is encrypted", "corrupt")
CONNECT_TIMEOUT = 10


def _is_corruption(error):
    return isinstance(error, sqlite3.DatabaseError) and \
        any(m in str(error).lower() for m in _CORRUPTION_MARKERS)


def _unavailable_reason(error):
    text = str(error).lower()
    if "full" in text or getattr(error, "errno", None) == 28:
        return "your phone's storage is full - free some space and open VDL again"
    if "locked" in text or "busy" in text:
        return "it is in use - close VDL completely and open it again"
    if "readonly" in text or "read-only" in text or "permission" in text or "unable to open" in text:
        return "VDL is not allowed to write it"
    return "it could not be read right now"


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


DEFAULT_SPACES = ("Learning", "Work", "Entertainment", "Personal")


def _migration_2(conn):
    """
    v2.7.0: Spaces, playback positions, subtitles, Library thumbnails.
    Only adds tables and one nullable column - v2.6 rows are not touched.
    Runs in ONE transaction (DDL included): an interrupted upgrade leaves the
    database at schema 1, and it is simply run again on the next start.
    """
    if not conn.in_transaction:
        conn.execute("BEGIN")
    for sql in (
        """CREATE TABLE spaces (
               id         INTEGER PRIMARY KEY AUTOINCREMENT,
               name       TEXT    NOT NULL COLLATE NOCASE UNIQUE,
               created_at REAL    NOT NULL,
               sort       INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE space_items (
               space_id INTEGER NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
               item_id  INTEGER NOT NULL REFERENCES items(id)  ON DELETE CASCADE,
               added_at REAL    NOT NULL,
               PRIMARY KEY (space_id, item_id))""",
        "CREATE INDEX space_items_item ON space_items(item_id)",
        """CREATE TABLE playback (
               item_id        INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
               position_ms    INTEGER NOT NULL DEFAULT 0,
               duration_ms    INTEGER,
               finished       INTEGER NOT NULL DEFAULT 0,
               last_played_at REAL    NOT NULL,
               subtitle       TEXT,
               audio_track    TEXT)""",
        "CREATE INDEX playback_recent ON playback(last_played_at)",
        """CREATE TABLE subtitles (
               id       INTEGER PRIMARY KEY AUTOINCREMENT,
               item_id  INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
               language TEXT,
               kind     TEXT    NOT NULL,      -- embedded | uploader | auto | file | provider
               path     TEXT    NOT NULL,
               format   TEXT,
               match    TEXT,                  -- exact | manual (uncertain matches are never stored)
               added_at REAL    NOT NULL,
               UNIQUE (item_id, path))""",
        "CREATE INDEX subtitles_item ON subtitles(item_id)",
        "ALTER TABLE items ADD COLUMN library_thumb TEXT",
    ):
        conn.execute(sql)
    now = time.time()
    conn.executemany("INSERT INTO spaces(name, created_at, sort) VALUES (?, ?, ?)",
                     [(name, now, n) for n, name in enumerate(DEFAULT_SPACES)])


def _migration_3(conn):
    """
    v2.7.0: remember files the user removed from the Library, so "Find older
    downloads" never offers them again. (VDL 2.6 kept no such record, so
    removals made with 2.6 can't be known.) Only adds a table.
    """
    if not conn.in_transaction:
        conn.execute("BEGIN")
    conn.execute("""CREATE TABLE removed_files (
                        path       TEXT PRIMARY KEY,
                        removed_at REAL NOT NULL)""")


def _migration_4(conn):
    """
    v3.0 Phase 2: the Plan (Continue / Up next / Done; see vdl_plan.py).
    Only adds one table and an index; no existing row is changed. Downloads
    that are part-watched now (today's Continue Watching) join the Plan, so
    they stay in Continue after the update.
    """
    if not conn.in_transaction:
        conn.execute("BEGIN")
    conn.execute("""CREATE TABLE plan_items (
                        item_id    INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
                        added_at   REAL NOT NULL,
                        started_at REAL,
                        done_at    REAL)""")
    conn.execute("CREATE INDEX plan_items_done ON plan_items(done_at)")
    conn.execute("INSERT INTO plan_items(item_id, added_at, started_at)"
                 " SELECT p.item_id, p.last_played_at, p.last_played_at FROM playback p"
                 " JOIN items i ON i.id = p.item_id"
                 " WHERE p.finished = 0 AND p.position_ms > 0 AND i.state IN (?, ?)", (DONE, MISSING))


PLAN_SCHEMA = 4                # the Plan (plan_items) exists from this schema on
MIGRATIONS = [_migration_1, _migration_2, _migration_3, _migration_4]   # MIGRATIONS[n]: user_version n -> n+1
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
    host lower-case, no #fragment (except VDL's "#vdl-item=N"), no tracking
    parameters (utm_*, si, fbclid...).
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
    # (3.1.1) "#vdl-item=N" is VDL's own mark for item N of a post: each item is its own download
    item = parts.fragment if re.fullmatch(r"vdl-item=\d+", parts.fragment or "") else ""
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path,
                       urlencode(query, doseq=True), item))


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
        except HistoryUnavailable:
            raise
        except sqlite3.DatabaseError as e:
            if not os.path.exists(self.path) or not _is_corruption(e):
                # not damage (storage full, locked, no permission...): never
                # move a valid history aside - leave it for the next start
                raise HistoryUnavailable(_unavailable_reason(e)) from e
            # A really damaged file must never stop VDL from starting: keep it
            # aside (for diagnosis) and start a fresh history.
            aside = f"{self.path}.corrupt-{int(time.time())}"
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(self.path + suffix):
                    os.replace(self.path + suffix, aside + suffix)
            self.reset_reason = f"history file was damaged ({e}); kept as {os.path.basename(aside)}"
            conn = self._open_and_migrate()
        except OSError as e:
            raise HistoryUnavailable(_unavailable_reason(e)) from e
        return conn

    def _new_connection(self):
        conn = sqlite3.connect(self.path, timeout=CONNECT_TIMEOUT, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _backup(self, version):
        """Copy-then-migrate: the old file survives a failed upgrade. Written to a
        temporary name first, so a failed copy never replaces a good backup."""
        dest = f"{self.path}.bak-v{version}"
        tmp = dest + ".tmp"
        try:
            shutil.copy2(self.path, tmp)
            os.replace(tmp, dest)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def _open_and_migrate(self):
        conn = self._new_connection()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            check = conn.execute("PRAGMA quick_check").fetchone()      # detects a damaged file early
            if check is None or check[0] != "ok":
                raise sqlite3.DatabaseError(f"database disk image is malformed ({check[0] if check else '?'})")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise StoreError(f"history was written by a newer VDL (schema {version})")
            if 0 < version < SCHEMA_VERSION:
                conn.close()                       # (closing checkpoints the WAL into the file)
                self._backup(version)
                conn = self._new_connection()
            for n in range(version, SCHEMA_VERSION):
                try:
                    with conn:                     # one transaction per step: rolled back on error
                        MIGRATIONS[n](conn)
                        conn.execute(f"PRAGMA user_version = {n + 1}")
                except Exception as e:
                    if _is_corruption(e):
                        raise
                    raise HistoryUnavailable(_unavailable_reason(e)) from e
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

    def transition_if(self, item_id, from_state, to_state, detail=None, **fields):
        """
        (v3.0 Phase 3) transition() only while the item is still in from_state,
        checked and moved under one lock. False (nothing changed) when the item
        moved on meanwhile or is gone: for work that read the item earlier, such
        as the file check running on a thread while a download starts.
        """
        with self._lock:
            row = self._conn.execute("SELECT state FROM items WHERE id=?", (item_id,)).fetchone()
            if row is None or row["state"] != from_state:
                return False
            self.transition(item_id, to_state, detail=detail, **fields)
            return True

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
    CATEGORIES = ("Video", "Audio", "Torrents", "Files", "Photos")   # (3.1.1) Photos last: chip 5

    def library(self, query=None, category=None, limit=1000, space_id=None):
        """
        Finished downloads, newest first. `query` matches title, site, uploader
        or file name (case-insensitive, every word must match); `category` is
        one of CATEGORIES or None for all; `space_id` limits to one Space.
        Each row also carries `has_subtitles`, `position_ms`, `duration_ms`,
        `finished` and `last_played_at` (playback; None when never played).
        """
        states = ",".join("?" * len(self.LIBRARY_STATES))
        sql = (f"SELECT i.*, p.position_ms, p.duration_ms, p.finished, p.last_played_at,"
               f" EXISTS(SELECT 1 FROM subtitles s WHERE s.item_id = i.id"
               f" AND COALESCE(s.match, '') != 'hidden') AS has_subtitles"
               f" FROM items i LEFT JOIN playback p ON p.item_id = i.id"
               f" WHERE i.state IN ({states})")
        args = list(self.LIBRARY_STATES)
        if category:
            sql += " AND i.category = ?"
            args.append(category)
        if space_id is not None:
            sql += " AND i.id IN (SELECT item_id FROM space_items WHERE space_id = ?)"
            args.append(int(space_id))
        for word in (query or "").split()[:8]:
            like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += (" AND (i.title LIKE ? ESCAPE '\\' OR i.site LIKE ? ESCAPE '\\'"
                    " OR i.uploader LIKE ? ESCAPE '\\' OR i.file_path LIKE ? ESCAPE '\\')")
            args += [like] * 4
        sql += " ORDER BY COALESCE(i.finished_at, i.updated_at) DESC, i.id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [self._row(r) for r in rows]

    def library_counts(self, space_id=None):
        """{'All': n, 'Video': n, ...} for the category filters (within a Space if given)."""
        sql = (f"SELECT category, COUNT(*) FROM items WHERE state IN "
               f"({','.join('?' * len(self.LIBRARY_STATES))})")
        args = list(self.LIBRARY_STATES)
        if space_id is not None:
            sql += " AND id IN (SELECT item_id FROM space_items WHERE space_id = ?)"
            args.append(int(space_id))
        with self._lock:
            rows = self._conn.execute(sql + " GROUP BY category", args).fetchall()
        counts = {c: 0 for c in self.CATEGORIES}
        for category, n in rows:
            counts[category if category in counts else "Files"] += n
        counts["All"] = sum(counts.values())
        return counts

    # ----- Spaces (personal organisation; files are never copied or deleted)
    def spaces(self):
        """[{id, name, sort, count}] in their order."""
        states = ",".join("?" * len(self.LIBRARY_STATES))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT s.id, s.name, s.sort, COUNT(i.id) AS count FROM spaces s"
                f" LEFT JOIN space_items si ON si.space_id = s.id"
                f" LEFT JOIN items i ON i.id = si.item_id AND i.state IN ({states})"
                f" GROUP BY s.id ORDER BY s.sort, s.id", self.LIBRARY_STATES).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _space_name(name):
        name = " ".join((name or "").split())[:40]
        if not name:
            raise StoreError("a Space needs a name")
        return name

    def create_space(self, name):
        name = self._space_name(name)
        with self._lock:
            try:
                with self._conn:
                    sort = self._conn.execute("SELECT COALESCE(MAX(sort), -1) + 1 FROM spaces").fetchone()[0]
                    cur = self._conn.execute("INSERT INTO spaces(name, created_at, sort) VALUES (?, ?, ?)",
                                             (name, time.time(), sort))
                    return cur.lastrowid
            except sqlite3.IntegrityError:
                raise StoreError(f"there is already a Space called \"{name}\"") from None

    def rename_space(self, space_id, name):
        name = self._space_name(name)
        with self._lock:
            try:
                with self._conn:
                    self._conn.execute("UPDATE spaces SET name = ? WHERE id = ?", (name, space_id))
            except sqlite3.IntegrityError:
                raise StoreError(f"there is already a Space called \"{name}\"") from None

    def delete_space(self, space_id):
        """Removes the Space and its memberships only - downloads and files stay."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM spaces WHERE id = ?", (space_id,))

    def add_to_space(self, item_id, space_id):
        with self._lock, self._conn:
            self._conn.execute("INSERT OR IGNORE INTO space_items(space_id, item_id, added_at) VALUES (?, ?, ?)",
                               (space_id, item_id, time.time()))

    def remove_from_space(self, item_id, space_id):
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM space_items WHERE space_id = ? AND item_id = ?", (space_id, item_id))

    def move_to_space(self, item_id, from_space_id, to_space_id):
        """One step, so the item is never in neither or both."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM space_items WHERE space_id = ? AND item_id = ?",
                               (from_space_id, item_id))
            self._conn.execute("INSERT OR IGNORE INTO space_items(space_id, item_id, added_at) VALUES (?, ?, ?)",
                               (to_space_id, item_id, time.time()))

    def item_spaces(self, item_id):
        with self._lock:
            rows = self._conn.execute("SELECT space_id FROM space_items WHERE item_id = ?", (item_id,)).fetchall()
        return {r[0] for r in rows}

    # ----- playback positions (Continue Watching)
    def save_playback(self, item_id, position_ms, duration_ms=None, subtitle=None, audio_track=None):
        """
        Called once when the player closes (not during playback). Near the end
        counts as finished and the next play starts from the beginning.
        """
        position_ms = max(0, int(position_ms or 0))
        duration_ms = int(duration_ms) if duration_ms and duration_ms > 0 else None
        finished = bool(duration_ms and (position_ms >= duration_ms * FINISHED_FRACTION
                                         or duration_ms - position_ms <= 10000))
        if finished or position_ms < MIN_RESUME_MS:
            position_ms = 0
        with self._lock, self._conn:
            if self._conn.execute("SELECT 1 FROM items WHERE id = ?", (item_id,)).fetchone() is None:
                return None
            self._conn.execute(
                "INSERT INTO playback(item_id, position_ms, duration_ms, finished, last_played_at,"
                " subtitle, audio_track) VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(item_id) DO UPDATE SET position_ms = excluded.position_ms,"
                " duration_ms = COALESCE(excluded.duration_ms, duration_ms), finished = excluded.finished,"
                " last_played_at = excluded.last_played_at,"
                " subtitle = COALESCE(excluded.subtitle, subtitle),"
                " audio_track = COALESCE(excluded.audio_track, audio_track)",
                (item_id, position_ms, duration_ms, int(finished), time.time(), subtitle, audio_track))
            self._plan_after_playback(item_id, position_ms, finished)
        return {"position_ms": position_ms, "finished": finished}

    def _plan_after_playback(self, item_id, position_ms, finished):
        """(v3.0 Phase 2, inside save_playback's transaction) VDL's player decides:
        reached the end -> Done (when it is in the Plan); stopped part-way ->
        Continue (an entry not in the Plan joins it, as in Continue Watching)."""
        if SCHEMA_VERSION < PLAN_SCHEMA:          # (tests that run older schemas)
            return
        now = time.time()
        if finished:
            self._conn.execute("UPDATE plan_items SET done_at = ? WHERE item_id = ?", (now, item_id))
        elif position_ms > 0:
            self._conn.execute(
                "INSERT INTO plan_items(item_id, added_at, started_at) VALUES (?, ?, ?)"
                " ON CONFLICT(item_id) DO UPDATE SET started_at = excluded.started_at, done_at = NULL",
                (item_id, now, now))

    def get_playback(self, item_id):
        with self._lock:
            row = self._conn.execute("SELECT * FROM playback WHERE item_id = ?", (item_id,)).fetchone()
        return dict(row) if row else None

    def restart_playback(self, item_id):
        """'Play from the beginning': forget the saved position."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE playback SET position_ms = 0 WHERE item_id = ?", (item_id,))

    def continue_watching(self, limit=10):
        """Partly watched downloads whose file still exists, most recently played first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT i.*, p.position_ms, p.duration_ms, p.last_played_at FROM playback p"
                " JOIN items i ON i.id = p.item_id WHERE p.finished = 0 AND p.position_ms > 0"
                " AND i.state = ? ORDER BY p.last_played_at DESC LIMIT ?", (DONE, int(limit))).fetchall()
        return [self._row(r) for r in rows]

    # ----- the Plan: Continue / Up next / Done (v3.0 Phase 2; rules in vdl_plan.py)
    def plan_entries(self):
        """Every Plan entry: the items columns plus plan_added_at, plan_started_at,
        plan_done_at and the playback columns (None when never played)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT i.*, pi.added_at AS plan_added_at, pi.started_at AS plan_started_at,"
                " pi.done_at AS plan_done_at, p.position_ms, p.duration_ms, p.finished, p.last_played_at"
                " FROM plan_items pi JOIN items i ON i.id = pi.item_id"
                " LEFT JOIN playback p ON p.item_id = pi.item_id").fetchall()
        return [self._row(r) for r in rows]

    def plan_continue(self, limit=10):
        """Plan > Continue for finished downloads, most recent first - also the
        Library's Continue Watching strip (one list, two places)."""
        rows = [e for e in vdl_plan.split(self.plan_entries())[vdl_plan.CONTINUE] if e["state"] == DONE]
        for e in rows:
            if not vdl_plan.has_position(e):    # opened in another player: how far is not known
                e["position_ms"], e["duration_ms"] = 0, None
        return rows[:int(limit)]

    def plan_get(self, item_id):
        """The plan_items row of one entry, or None when it is not in the Plan."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM plan_items WHERE item_id = ?", (item_id,)).fetchone()
        return dict(row) if row else None

    def plan_section(self, item_id):
        """vdl_plan.CONTINUE / UP_NEXT / DONE, or None when it is not in the Plan."""
        for e in self.plan_entries():
            if e["id"] == item_id:
                return vdl_plan.section(e)
        return None

    def planned_ids(self):
        with self._lock:
            return {r[0] for r in self._conn.execute("SELECT item_id FROM plan_items")}

    def plan_add(self, item_id, added_at=None):
        """Up next. -> True when added, False when it was already in the Plan.
        added_at: keep an earlier time (a playlist saved for later keeps its place)."""
        with self._lock, self._conn:
            if self._conn.execute("SELECT 1 FROM items WHERE id = ?", (item_id,)).fetchone() is None:
                raise StoreError(f"no download {item_id}")
            cur = self._conn.execute("INSERT OR IGNORE INTO plan_items(item_id, added_at) VALUES (?, ?)",
                                     (item_id, time.time() if added_at is None else added_at))
            return cur.rowcount == 1

    def plan_remove(self, item_id):
        """Out of the Plan. The Library entry, its file and its saved position stay."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM plan_items WHERE item_id = ?", (item_id,))

    def plan_mark_done(self, item_id):
        """Done (joining the Plan if it was not in it)."""
        now = time.time()
        with self._lock, self._conn:
            if self._conn.execute("SELECT 1 FROM items WHERE id = ?", (item_id,)).fetchone() is None:
                raise StoreError(f"no download {item_id}")
            self._conn.execute(
                "INSERT INTO plan_items(item_id, added_at, done_at) VALUES (?, ?, ?)"
                " ON CONFLICT(item_id) DO UPDATE SET done_at = excluded.done_at", (item_id, now, now))

    def plan_play_again(self, item_id):
        """Play again (from Done): from the beginning, and no longer done."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE plan_items SET done_at = NULL, started_at = ? WHERE item_id = ?",
                               (time.time(), item_id))
            self._conn.execute("UPDATE playback SET position_ms = 0 WHERE item_id = ?", (item_id,))

    def plan_to_up_next(self, item_id):
        """Back to Up next, not started: the saved position is cleared too."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE plan_items SET done_at = NULL, started_at = NULL WHERE item_id = ?",
                               (item_id,))
            self._conn.execute("UPDATE playback SET position_ms = 0 WHERE item_id = ?", (item_id,))

    def plan_opened(self, item_id):
        """Opened from the Plan in a player VDL can't follow (desktop, another app):
        it is in Continue, with no position. Entries not in the Plan are not added."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE plan_items SET started_at = ? WHERE item_id = ? AND done_at IS NULL",
                               (time.time(), item_id))

    # ----- subtitles (files next to the video; see vdl_subtitles.py)
    def add_subtitle(self, item_id, path, kind, language=None, fmt=None, match="exact"):
        if kind not in SUBTITLE_KINDS:
            raise StoreError(f"unknown subtitle kind {kind!r}")
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO subtitles(item_id, language, kind, path, format, match, added_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(item_id, path) DO UPDATE SET"
                " language = excluded.language, kind = excluded.kind, format = excluded.format,"
                " match = excluded.match",
                (item_id, language, kind, path, fmt, match, time.time()))
            return cur.lastrowid

    def item_subtitles(self, item_id):
        with self._lock:
            rows = self._conn.execute("SELECT * FROM subtitles WHERE item_id = ? ORDER BY id",
                                      (item_id,)).fetchall()
        return [dict(r) for r in rows]

    def remove_subtitle(self, subtitle_id):
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM subtitles WHERE id = ?", (subtitle_id,))

    def hide_subtitle(self, item_id, path):
        """A subtitle file the user placed next to the video: VDL stops offering it
        (the file itself is the user's and is not touched)."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO subtitles(item_id, language, kind, path, format, match, added_at)"
                " VALUES (?, NULL, 'file', ?, NULL, 'hidden', ?) ON CONFLICT(item_id, path) DO UPDATE"
                " SET match = 'hidden'", (item_id, os.path.abspath(path), time.time()))

    def hidden_subtitle_paths(self):
        with self._lock:
            rows = self._conn.execute("SELECT path FROM subtitles WHERE match = 'hidden'").fetchall()
        return {r[0] for r in rows}

    # ----- older downloads (made before the history existed)
    def remove_from_library(self, item_id):
        """
        The user removed a download from the Library: forget it, and remember
        its file so it is never offered again as an "older download". The file
        itself is not touched.
        """
        with self._lock, self._conn:
            row = self._conn.execute("SELECT file_path FROM items WHERE id = ?", (item_id,)).fetchone()
            if row and row[0]:
                self._conn.execute("INSERT OR REPLACE INTO removed_files(path, removed_at) VALUES (?, ?)",
                                   (os.path.abspath(row[0]), time.time()))
            self._conn.execute("DELETE FROM items WHERE id = ?", (item_id,))

    def removed_paths(self):
        with self._lock:
            rows = self._conn.execute("SELECT path FROM removed_files").fetchall()
        return {r[0] for r in rows}

    def known_paths(self):
        """Every file path the history already knows (for legacy import, no duplicates)."""
        with self._lock:
            rows = self._conn.execute("SELECT file_path FROM items WHERE file_path IS NOT NULL").fetchall()
        return {os.path.abspath(r[0]) for r in rows}

    def import_legacy(self, entries):
        """
        Add older downloads as finished Library items. entries: dicts with
        path, title, size, mtime, category, kind, source_key?, site?.
        Paths already known - or removed from the Library on purpose - are
        skipped, so running it twice adds nothing.
        Returns the number added.
        """
        known, added = self.known_paths() | self.removed_paths(), 0
        for e in entries:
            path = os.path.abspath(e["path"])
            if path in known:
                continue
            item_id = self.create_item(
                "file://" + path, state=DONE, detail="imported older download",
                title=e.get("title"), file_path=path, bytes_done=e.get("size") or 0,
                bytes_total=e.get("size"), category=e.get("category") or "Files",
                kind=e.get("kind") or "file", source_key=e.get("source_key"), site=e.get("site"),
                finished_at=e.get("mtime"), meta={"imported": True})
            known.add(path)
            added += 1
        return added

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

    FILES_CHECK_INTERVAL = 60.0      # (v3.0 Phase 3) seconds between automatic file checks

    def check_files_if_due(self, now=None):
        """
        check_files(), unless the files were checked less than a minute ago (the
        Library and Plan ask for it each time they are opened). The changed ids.
        """
        now = time.time() if now is None else now
        with self._lock:
            last = getattr(self, "_files_checked_at", None)
            if last is not None and now - last < self.FILES_CHECK_INTERVAL:
                return []
            self._files_checked_at = now
        return self.check_files(_now=now)

    def check_files(self, limit=500, _now=None):
        """Mark finished items whose file is gone as missing (and back again)."""
        self._files_checked_at = time.time() if _now is None else _now
        changed = []
        for item in self.list_items(states=(DONE, MISSING), limit=limit):
            path = item.get("file_path")
            if not path:
                continue
            exists = os.path.exists(path)
            # (v3.0 Phase 3) the list can be out of date by now (this runs on a thread
            # while e.g. Download again starts): move an item only from the state seen
            if item["state"] == DONE and not exists:
                if self.transition_if(item["id"], DONE, MISSING, detail="file not found"):
                    changed.append(item["id"])
            elif item["state"] == MISSING and exists:
                if self.transition_if(item["id"], MISSING, DONE, detail="file found again"):
                    changed.append(item["id"])
        return changed

    # ----- backup, restore and storage figures (v3.0 Phase 1; see vdl_backup.py)
    BACKUP_TABLES = ("items", "events", "spaces", "space_items", "playback", "subtitles",
                     "removed_files", "settings", "plan_items")

    def snapshot(self):
        """Every row of every table, read in one transaction (a consistent copy).
        -> {table: [row dict, ...]} in BACKUP_TABLES order; values exactly as stored."""
        out = {}
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                for table in self.BACKUP_TABLES:
                    out[table] = [dict(r) for r in
                                  self._conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
            finally:
                self._conn.execute("COMMIT")
        return out

    def copy_to(self, dest):
        """A complete, consistent copy of the database (SQLite backup API, WAL included),
        written to a temporary name first so a failed copy never leaves half a file."""
        tmp = dest + ".tmp"
        try:
            with self._lock:
                target = sqlite3.connect(tmp)
                try:
                    self._conn.backup(target)
                finally:
                    target.close()
            os.replace(tmp, dest)
        except (OSError, sqlite3.Error):
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        return dest

    def merge(self, work, dry_run=False):
        """
        Run work(conn) in ONE immediate transaction: committed when it returns,
        rolled back when it raises - or always rolled back with dry_run (used
        to tell the user exactly what a restore would do). Returns work's result.
        """
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                result = work(self._conn)
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("ROLLBACK" if dry_run else "COMMIT")
        return result

    def storage_rows(self):
        """(state, category, file_path, bytes_total, bytes_done) of every item, for storage figures."""
        with self._lock:
            return [tuple(r) for r in self._conn.execute(
                "SELECT state, category, file_path, bytes_total, bytes_done FROM items")]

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
