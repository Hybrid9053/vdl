"""
vdl_plan.py - the Plan rules (v3.0 Phase 2). No Kivy, no database.

The Plan has three sections:

    Continue   started but not finished
    Up next    saved for later by the user ("Add to Up next", "Later")
    Done       finished (VDL's player reached the end) or marked done

What is in the Plan is stored in one small table, `plan_items` (one row per
Library entry, keyed by items.id - never a second copy of the entry); the
progress comes from the existing `playback` table. Which section an entry is
in is never stored: section() works it out from those two rows, so the Plan
screen and the Library's Continue Watching strip can never disagree.

An entry dict here is a Store.plan_entries() row: the items columns plus
plan_added_at, plan_started_at, plan_done_at (plan_items) and position_ms,
duration_ms, finished, last_played_at (playback; None when never played).
"""

import time
from urllib.parse import urlparse

CONTINUE, UP_NEXT, DONE = "continue", "up_next", "done"
SECTIONS = (CONTINUE, UP_NEXT, DONE)
DONE_PAGE = 50                 # Done shows this many, newest first ("Show more" for the rest)
SEARCH_FROM = 8                # the "Find in Plan" box appears from this many entries
# (v3.0 Phase 3) Seconds after VDL comes back at which it looks again for the
# position the player screen hands back: the player can save it several seconds
# after VDL resumed (6.2 s seen on the API 34 emulator). Each look lists one small folder.
HAND_BACK_RECHECKS = (1.5, 4.0, 8.0, 15.0)


def section(entry):
    """CONTINUE, UP_NEXT or DONE for one Plan entry."""
    if entry.get("plan_done_at") is not None:
        return DONE
    if (entry.get("position_ms") or 0) > 0 and not entry.get("finished"):
        return CONTINUE                        # VDL's player left it part-way
    if entry.get("plan_started_at") is not None:
        return CONTINUE                        # opened in another player: position unknown
    return UP_NEXT


def has_position(entry):
    """True when VDL knows how far it was played (VDL's own player)."""
    return (entry.get("position_ms") or 0) > 0 and not entry.get("finished")


def progress(entry):
    """0..1 for the progress bar (0 when the position is unknown)."""
    pos, dur = entry.get("position_ms") or 0, entry.get("duration_ms") or 0
    if not has_position(entry) or dur <= 0:
        return 0.0
    return min(1.0, pos / dur)


def _last_touched(entry):
    return max(entry.get("last_played_at") or 0, entry.get("plan_started_at") or 0)


def split(entries):
    """
    {CONTINUE: [...], UP_NEXT: [...], DONE: [...]}, each in its order:
    Continue - most recently played or opened first; Up next - in the order
    they were added (oldest first, like a queue); Done - most recently finished first.
    """
    out = {s: [] for s in SECTIONS}
    for e in entries:
        out[section(e)].append(e)
    out[CONTINUE].sort(key=lambda e: (-_last_touched(e), -e["id"]))
    out[UP_NEXT].sort(key=lambda e: (e.get("plan_added_at") or 0, e["id"]))
    out[DONE].sort(key=lambda e: (-(e.get("plan_done_at") or 0), -e["id"]))
    return out


def matches(entry, query):
    """Every word of query is in the title, site or uploader (case-insensitive)."""
    words = (query or "").lower().split()
    if not words:
        return True
    text = " ".join(str(entry.get(k) or "") for k in ("title", "site", "uploader", "url")).lower()
    return all(w in text for w in words)


def ago(when, now=None):
    """'today', 'yesterday', '3 days ago' ... (English; the caller translates)."""
    if not when:
        return ""
    now = now or time.time()
    try:
        days = int((_day(now) - _day(when)) // 86400)
    except (OverflowError, OSError, ValueError):   # (a damaged time: show no date rather than fail)
        return ""
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 7:
        return f"{days} days ago"
    if days < 60:
        weeks = days // 7
        return f"{weeks} week{'s' if weeks != 1 else ''} ago"
    try:
        return time.strftime("%Y-%m-%d", time.localtime(when))
    except (OverflowError, OSError, ValueError):
        return ""


def _day(ts):
    t = time.localtime(ts)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def time_left(entry):
    """Seconds left to play when the position is known, else None."""
    pos, dur = entry.get("position_ms") or 0, entry.get("duration_ms") or 0
    if not has_position(entry) or dur <= 0:
        return None
    return max(0, (dur - pos) // 1000)


def can_download_again(item):
    """
    (v3.0 Phase 3) True for a finished download from a web link: when its file
    was deleted or moved, the same entry can be downloaded again. Not torrents
    (they are added again from Collect) and not files that came from the device.
    (Store states, spelled here to keep this module free of the database.)
    """
    url = (item.get("url") or "").strip()
    if item.get("state") not in ("done", "missing") or item.get("kind") == "torrent":
        return False
    return (url.lower().startswith(("http://", "https://"))
            and not urlparse(url).path.lower().endswith(".torrent"))
