"""
vdl_live_store.py - the user's own Live TV data: channels they follow and
channels they watched recently. Kept in its own small database (live.db, next
to the history database) so Live TV never touches the download history, its
schema or its backups. Kivy-free.

Only channel ids are stored; the channel itself always comes from the catalogue,
so a channel that leaves the catalogue simply stops showing.
"""

import hashlib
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
CREATE TABLE IF NOT EXISTS sources (id INTEGER PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL,
                                    kind TEXT NOT NULL, added REAL NOT NULL, refreshed REAL,
                                    problem TEXT NOT NULL DEFAULT '', epg TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS source_channels (source_id INTEGER NOT NULL, pos INTEGER NOT NULL,
                                    cid TEXT NOT NULL, name TEXT NOT NULL, url TEXT NOT NULL,
                                    logo TEXT NOT NULL DEFAULT '', grp TEXT NOT NULL DEFAULT '',
                                    tvg_id TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '',
                                    language TEXT NOT NULL DEFAULT '', PRIMARY KEY (source_id, pos));
"""

MY_PREFIX = "my:"                    # ids of channels from the user's own sources


def my_channel_id(source_id, url):
    """Stable id of a channel from a user's source (same source + address = same id)."""
    return f"{MY_PREFIX}{source_id}:{hashlib.sha1(url.encode('utf-8')).hexdigest()[:12]}"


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

    # ----- My Sources (the user's own playlists / streams)
    def add_source(self, name, address, kind, channels, epg=(), now=None):
        """A new source with its channels -> its id."""
        with self._lock, self._db:
            cur = self._db.execute("INSERT INTO sources (name, address, kind, added, refreshed, epg) "
                                   "VALUES (?, ?, ?, ?, ?, ?)",
                                   (name, address, kind, now or time.time(), now or time.time(),
                                    "\n".join(epg)))
            sid = cur.lastrowid
            self._put_channels(sid, channels)
            return sid

    def replace_channels(self, sid, channels, epg=(), now=None):
        """A refreshed source: its new channel list (ids stay the same for the same addresses)."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM source_channels WHERE source_id=?", (sid,))
            self._put_channels(sid, channels)
            self._db.execute("UPDATE sources SET refreshed=?, problem='', epg=? WHERE id=?",
                             (now or time.time(), "\n".join(epg), sid))

    def _put_channels(self, sid, channels):
        self._db.executemany(
            "INSERT INTO source_channels VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(sid, pos, my_channel_id(sid, c["url"]), c["name"], c["url"], c.get("logo", ""),
              c.get("group", ""), c.get("tvg_id", ""), c.get("country", ""), c.get("language", ""))
             for pos, c in enumerate(channels)])

    def set_source_problem(self, sid, problem):
        with self._lock, self._db:
            self._db.execute("UPDATE sources SET problem=? WHERE id=?", (problem or "", sid))

    def rename_source(self, sid, name):
        with self._lock, self._db:
            self._db.execute("UPDATE sources SET name=? WHERE id=?", (name, sid))

    def remove_source(self, sid):
        """The source, its channels, and Following / recently watched entries for them."""
        prefix = f"{MY_PREFIX}{int(sid)}:"
        with self._lock, self._db:
            self._db.execute("DELETE FROM source_channels WHERE source_id=?", (sid,))
            self._db.execute("DELETE FROM sources WHERE id=?", (sid,))
            self._db.execute("DELETE FROM follows WHERE substr(channel_id, 1, ?)=?", (len(prefix), prefix))
            self._db.execute("DELETE FROM watched WHERE substr(channel_id, 1, ?)=?", (len(prefix), prefix))

    def sources(self):
        """[{id, name, address, kind, added, refreshed, problem, epg: [urls], channels: n}]"""
        with self._lock:
            rows = self._db.execute(
                "SELECT s.id, s.name, s.address, s.kind, s.added, s.refreshed, s.problem, s.epg, "
                "(SELECT COUNT(*) FROM source_channels c WHERE c.source_id = s.id) "
                "FROM sources s ORDER BY s.added").fetchall()
        return [{"id": r[0], "name": r[1], "address": r[2], "kind": r[3], "added": r[4], "refreshed": r[5],
                 "problem": r[6], "epg": [u for u in r[7].split("\n") if u], "channels": r[8]} for r in rows]

    def source(self, sid):
        return next((s for s in self.sources() if s["id"] == sid), None)

    def source_channels(self, sid):
        with self._lock:
            rows = self._db.execute("SELECT cid, name, url, logo, grp, tvg_id, country, language "
                                    "FROM source_channels WHERE source_id=? ORDER BY pos", (sid,)).fetchall()
        return [_my_channel(sid, r) for r in rows]

    def my_channel(self, cid):
        with self._lock:
            r = self._db.execute("SELECT cid, name, url, logo, grp, tvg_id, country, language, source_id "
                                 "FROM source_channels WHERE cid=?", (cid,)).fetchone()
        return _my_channel(r[8], r[:8]) if r else None

    def forget_recent(self):
        with self._lock, self._db:
            self._db.execute("DELETE FROM watched")


def _my_channel(sid, row):
    cid, name, url, logo, grp, tvg_id, country, language = row
    return {"id": cid, "source_id": sid, "name": name, "url": url, "logo": logo, "group": grp,
            "tvg_id": tvg_id, "country": country, "language": language}
