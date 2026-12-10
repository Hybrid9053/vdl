"""
vdl_epg.py - Live TV programme guide (EPG): reading XMLTV guides and keeping
what is on now and next. Kivy-free.

Where guide data may come from - only real, published guides:
  * the guide address a user's playlist names in its header (url-tvg / x-tvg-url),
    for that source's channels only;
  * a guide address a catalogue channel carries (owner-approved, https).
A channel is matched to guide entries only by its exact guide id (tvg-id), never
by guessing from names. When there is no guide, or it has nothing for the
channel at this time, VDL shows nothing - programme information is never made
up or filled in. A programme without an end time ends when the next one starts;
the last one without an end time is dropped (VDL can't tell whether it is on).
A programme without a title is not shown, but it still ends the one before it.

Guide data lives in its own small database (epg.db): it is a cache, safe to
delete, and never touches the history database, live.db or backups.
"""

import io
import os
import re
import sqlite3
import threading
import time
import zlib
import xml.etree.ElementTree as ET

FILE_NAME = "epg.db"
MAX_DOWNLOAD = 40 * 1024 * 1024      # a guide file as downloaded (often .gz)
MAX_XML = 200 * 1024 * 1024          # ... and once unpacked
MAX_PROGRAMMES = 60000               # kept per guide
KEEP_BEFORE = 2 * 3600               # programmes that ended up to 2 hours ago
KEEP_AHEAD = 3 * 86400               # ... up to 3 days ahead
STALE_AFTER = 12 * 3600              # a guide older than this is read again
MAX_TITLE, MAX_DESC = 200, 600

_TIME = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})?\s*(Z|[+-]\d{2}:?\d{2})?")


class GuideError(Exception):
    """A guide that can't be read; the message is shown to the user."""


def parse_time(text):
    """XMLTV time ('20261210193000 +0300') -> seconds since 1970 (UTC), or None.
    Without a time zone the time is UTC (as the XMLTV format says)."""
    m = _TIME.match((text or "").strip())
    if not m:
        return None
    y, mo, d, h, mi, s, zone = m.groups()
    try:
        import calendar
        base = calendar.timegm((int(y), int(mo), int(d), int(h), int(mi), int(s or 0), 0, 0, 0))
    except (ValueError, OverflowError):
        return None
    if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31 and int(h) < 24 and int(mi) < 60):
        return None
    if zone and zone != "Z":
        zone = zone.replace(":", "")
        sign = -1 if zone[0] == "-" else 1
        base -= sign * (int(zone[1:3]) * 3600 + int(zone[3:5]) * 60)
    return base


def unpack(data, limit=MAX_XML):
    """Guide bytes as downloaded -> XML bytes (unpacks .gz). Raises GuideError."""
    if data[:2] == b"\x1f\x8b":
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            out = d.decompress(data, limit + 1)
        except zlib.error:
            raise GuideError("The guide file is damaged.") from None
        if len(out) > limit or d.unconsumed_tail:
            raise GuideError("The guide is too large.")
        return out
    if len(data) > limit:
        raise GuideError("The guide is too large.")
    return data


def _clean(text, limit):
    text = " ".join((text or "").split())
    return text[:limit]


def _first_text(element, tag):
    """The first <tag> child's text (XMLTV may repeat it in several languages)."""
    child = element.find(tag)
    return child.text if child is not None and child.text else ""


def parse(data, wanted=None, now=None):
    """
    XMLTV bytes -> {"channels": {id: name}, "programmes": [(channel, start, stop, title, desc)]}.
    `wanted`: guide ids to keep (lower case); None keeps every channel. Only programmes
    from KEEP_BEFORE ago to KEEP_AHEAD ahead are kept. Raises GuideError.
    """
    data = unpack(data)
    head = data[:data.find(b"<tv") if b"<tv" in data else len(data)]
    if b"<tv" not in data[:1024 * 1024]:
        raise GuideError("This is not a TV guide (XMLTV).")
    if b"<!ENTITY" in head:
        raise GuideError("This guide can't be read safely.")     # no entity tricks
    now = time.time() if now is None else now
    low, high = now - KEEP_BEFORE, now + KEEP_AHEAD
    channels, by_channel, count = {}, {}, 0
    root = None
    try:
        for event, el in ET.iterparse(io.BytesIO(data), events=("start", "end")):
            if root is None:
                root = el
                if el.tag != "tv":
                    raise GuideError("This is not a TV guide (XMLTV).")
                continue
            if event != "end":
                continue
            if el.tag == "channel":
                cid = (el.get("id") or "").strip()
                if cid and (wanted is None or cid.lower() in wanted):
                    channels[cid] = _clean(_first_text(el, "display-name"), MAX_TITLE) or cid
                root.clear()
            elif el.tag == "programme":
                cid = (el.get("channel") or "").strip()
                if cid and (wanted is None or cid.lower() in wanted):
                    start = parse_time(el.get("start"))
                    title = _clean(_first_text(el, "title"), MAX_TITLE)
                    # (an untitled one is kept for now: it still ends the programme before it)
                    if start is not None and start < high and count < MAX_PROGRAMMES:
                        stop = parse_time(el.get("stop"))
                        if stop is not None and stop <= start:
                            stop = None
                        by_channel.setdefault(cid, []).append(
                            [start, stop, title, _clean(_first_text(el, "desc"), MAX_DESC)])
                        count += 1
                root.clear()
    except ET.ParseError as e:
        if root is None or not (channels or by_channel):
            raise GuideError("This guide file is damaged or not a TV guide.") from None
        print("VDL: guide ends early (kept what was read):", e)  # a cut-off download
    if root is None:
        raise GuideError("This is not a TV guide (XMLTV).")
    programmes = []
    for cid, items in by_channel.items():
        items.sort(key=lambda p: p[0])
        for i, (start, stop, title, desc) in enumerate(items):
            if not title:
                continue                                       # nothing to show for it
            if stop is None:
                if i + 1 >= len(items):
                    continue                                   # last one, end unknown: drop
                stop = items[i + 1][0]
                if stop <= start:
                    continue
            if stop > low:
                programmes.append((cid, start, stop, title, desc))
    return {"channels": channels, "programmes": programmes}


_SCHEMA = """
CREATE TABLE IF NOT EXISTS guides (url TEXT PRIMARY KEY, fetched REAL, problem TEXT NOT NULL DEFAULT '',
                                   tried REAL);
CREATE TABLE IF NOT EXISTS programmes (url TEXT NOT NULL, channel TEXT NOT NULL, start REAL NOT NULL,
                                       stop REAL NOT NULL, title TEXT NOT NULL, desc TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS programmes_channel ON programmes (channel, start);
"""


class GuideStore:
    """epg.db: guides read so far and their programmes (a cache)."""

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

    def save(self, url, guide, now=None):
        now = time.time() if now is None else now
        rows = [(url, c.lower(), s, e, t, d) for c, s, e, t, d in guide["programmes"]]
        with self._lock, self._db:
            self._db.execute("DELETE FROM programmes WHERE url=?", (url,))
            self._db.executemany("INSERT INTO programmes VALUES (?,?,?,?,?,?)", rows)
            self._db.execute("INSERT OR REPLACE INTO guides (url, fetched, problem, tried) VALUES (?,?,'',?)",
                             (url, now, now))

    def set_problem(self, url, problem, now=None):
        """Reading the guide failed: keep the programmes already saved, remember why."""
        now = time.time() if now is None else now
        with self._lock, self._db:
            self._db.execute("INSERT OR IGNORE INTO guides (url, fetched, problem, tried) VALUES (?,NULL,'',?)",
                             (url, now))
            self._db.execute("UPDATE guides SET problem=?, tried=? WHERE url=?", (problem, now, url))

    def status(self, url):
        """{fetched, problem, tried} or None when never read."""
        with self._lock:
            r = self._db.execute("SELECT fetched, problem, tried FROM guides WHERE url=?", (url,)).fetchone()
        return {"fetched": r[0], "problem": r[1], "tried": r[2]} if r else None

    def due(self, url, now=None):
        """True when the guide should be read (never read, or not tried for STALE_AFTER)."""
        st = self.status(url)
        now = time.time() if now is None else now
        return st is None or not st["tried"] or now - st["tried"] >= STALE_AFTER

    def schedule(self, guide_id, urls, now=None, limit=40):
        """What is on now and after it on a channel: [{start, stop, title, desc, now}]. [] when unknown."""
        if not guide_id or not urls:
            return []
        now = time.time() if now is None else now
        marks = ",".join("?" * len(urls))
        with self._lock:
            rows = self._db.execute(
                f"SELECT start, stop, title, desc FROM programmes WHERE channel=? AND url IN ({marks}) "
                "AND stop > ? ORDER BY start LIMIT ?",
                [guide_id.lower(), *urls, now, limit * 2]).fetchall()
        out, last_stop = [], None
        for start, stop, title, desc in rows:
            if last_stop is not None and start < last_stop:
                continue                                   # two guides overlap: keep the first
            out.append({"start": start, "stop": stop, "title": title, "desc": desc,
                        "now": start <= now < stop})
            last_stop = stop
            if len(out) >= limit:
                break
        return out

    def now_next(self, guide_id, urls, now=None):
        """(programme on now or None, the next one or None)."""
        items = self.schedule(guide_id, urls, now, limit=2)
        current = items[0] if items and items[0]["now"] else None
        upcoming = [p for p in items if not p["now"]]
        return current, (upcoming[0] if upcoming else None)

    def keep_only(self, urls):
        """Forget guides no source or channel uses any more."""
        urls = list(urls)
        marks = ",".join("?" * len(urls)) or "''"
        with self._lock, self._db:
            self._db.execute(f"DELETE FROM programmes WHERE url NOT IN ({marks})", urls)
            self._db.execute(f"DELETE FROM guides WHERE url NOT IN ({marks})", urls)

    def drop_old(self, now=None):
        now = time.time() if now is None else now
        with self._lock, self._db:
            self._db.execute("DELETE FROM programmes WHERE stop < ?", (now - KEEP_BEFORE,))


def read_guide(url, wanted, fetch, now=None):
    """Download and read one guide. `fetch(url, limit)` -> bytes (raises on failure)."""
    data = fetch(url, MAX_DOWNLOAD)
    return parse(data, wanted, now)
