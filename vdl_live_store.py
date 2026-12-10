"""
vdl_live_store.py - the user's own Live TV data: channels they follow and
channels they watched recently. Kept in its own small database (live.db, next
to the history database) so Live TV never touches the download history, its
schema or its backups. Kivy-free.

Only channel ids are stored; the channel itself always comes from the catalogue,
so a channel that leaves the catalogue simply stops showing.
"""

import os
import sqlite3
import threading
import time

FILE_NAME = "live.db"
RECENT_KEEP = 30

_SCHEMA = """
CREATE TABLE IF NOT EXISTS follows (channel_id TEXT PRIMARY KEY, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS watched (channel_id TEXT PRIMARY KEY, at REAL NOT NULL,
                                    times INTEGER NOT NULL DEFAULT 1);
"""


class LiveStore:
    def __init__(self, folder):
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, FILE_NAME)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, timeout=5)
        with self._lock, self._db:
            self._db.executescript(_SCHEMA)

    def close(self):
        with self._lock:
            self._db.close()

    # ----- following
    def following(self):
        """Followed channel ids, most recently followed first."""
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT channel_id FROM follows ORDER BY at DESC")]

    def is_following(self, cid):
        with self._lock:
            return self._db.execute("SELECT 1 FROM follows WHERE channel_id=?", (cid,)).fetchone() is not None

    def set_following(self, cid, follow, now=None):
        with self._lock, self._db:
            if follow:
                self._db.execute("INSERT OR IGNORE INTO follows VALUES (?, ?)", (cid, now or time.time()))
            else:
                self._db.execute("DELETE FROM follows WHERE channel_id=?", (cid,))

    # ----- recently watched
    def watched(self, cid, now=None):
        with self._lock, self._db:
            self._db.execute("INSERT INTO watched (channel_id, at) VALUES (?, ?) ON CONFLICT(channel_id) "
                             "DO UPDATE SET at=excluded.at, times=times+1", (cid, now or time.time()))
            self._db.execute("DELETE FROM watched WHERE channel_id NOT IN "
                             "(SELECT channel_id FROM watched ORDER BY at DESC LIMIT ?)", (RECENT_KEEP,))

    def recent(self, limit=RECENT_KEEP):
        with self._lock:
            return [r[0] for r in self._db.execute(
                "SELECT channel_id FROM watched ORDER BY at DESC LIMIT ?", (limit,))]

    def forget_recent(self):
        with self._lock, self._db:
            self._db.execute("DELETE FROM watched")
