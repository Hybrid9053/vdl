"""
vdl_storage.py - deleting a download's file safely, and simple storage
figures for Settings (v3.0 Phase 1). No Kivy.

Deleting a file is separate from removing a Library entry (which never
touches the file). delete_media() deletes ONLY:
* the download's own file, inside one of VDL's download folders (never a
  download folder itself, never anything outside them, never a link);
* a folder only when the download is a torrent and the folder sits directly
  in a download folder (a torrent's own folder) - never VDL's backup folder;
* subtitle files VDL itself saved next to that download (subtitle files the
  user put there are kept).
A missing file is not an error: the caller just removes the entry.
"""

import os
import shutil
import stat
import sys

from vdl_backup import BACKUP_FOLDER

# unfinished pieces of downloads (yt-dlp, aria2, browsers' partial names)
PARTIAL_SUFFIXES = (".part", ".ytdl", ".aria2", ".crdownload", ".tmp", ".temp")
WALK_LIMIT = 20000                       # entries looked at per storage summary


def _real(path):
    return os.path.realpath(os.path.abspath(path))


def _inside(path, root):
    """path is strictly inside root (both already real paths)."""
    try:
        return path != root and os.path.commonpath([path, root]) == root
    except ValueError:                   # different drives (Windows)
        return False


def size_of(path):
    """Bytes in a file, or in everything inside a folder (links not followed)."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if not stat.S_ISDIR(st.st_mode):
        return st.st_size if stat.S_ISREG(st.st_mode) else 0
    total = 0
    for folder, _dirs, files in os.walk(path):
        for name in files:
            try:
                st = os.lstat(os.path.join(folder, name))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


class DeleteResult:
    """status: "deleted", "missing" (nothing there), "refused" (not VDL's to delete),
    "failed" (the system did not allow it). reason: a short code for the message."""

    def __init__(self, status, reason="", freed=0, subtitles=0):
        self.status, self.reason, self.freed, self.subtitles = status, reason, freed, subtitles

    def __repr__(self):
        return f"DeleteResult({self.status!r}, {self.reason!r}, freed={self.freed})"


def check_deletable(path, roots, is_torrent=False):
    """
    Is this download's file VDL's to delete? -> (real path or None, reason).
    reason: "" (yes), "missing", "no-file", "outside" (not in VDL's download
    folders), "link", "folder" (a folder that is not a torrent's own folder),
    "not-a-file".
    """
    if not path:
        return None, "no-file"
    target = os.path.abspath(path)
    if not os.path.lexists(target):
        return None, "missing"
    if os.path.islink(target):
        return None, "link"
    real = _real(target)
    real_roots = [_real(r) for r in roots if r]
    root = next((r for r in real_roots if _inside(real, r)), None)
    if root is None:
        return None, "outside"
    if any(real == r or _inside(r, real) for r in real_roots):
        return None, "outside"                     # a download folder (or one that contains it)
    backups = os.path.join(root, BACKUP_FOLDER)
    if real == backups or _inside(real, backups):
        return None, "outside"
    if os.path.isdir(real):
        if not is_torrent or os.path.dirname(real) != root:
            return None, "folder"
        return real, ""
    if not os.path.isfile(real):
        return None, "not-a-file"
    return real, ""


def delete_media(path, roots, is_torrent=False, own_subtitles=()):
    """Delete a download's file (see the module docstring) -> DeleteResult."""
    real, reason = check_deletable(path, roots, is_torrent)
    if real is None:
        return DeleteResult("missing" if reason == "missing" else "refused", reason)
    freed = size_of(real)
    try:
        if os.path.isdir(real):
            problems = []
            handler = "onexc" if sys.version_info >= (3, 12) else "onerror"
            shutil.rmtree(real, **{handler: lambda fn, p, e: problems.append(p)})
            if problems:
                return DeleteResult("failed", "partly", freed - size_of(real))
        else:
            os.remove(real)
    except PermissionError:
        return DeleteResult("failed", "permission")
    except FileNotFoundError:
        return DeleteResult("missing", "missing")
    except OSError as e:
        return DeleteResult("failed", "permission" if getattr(e, "errno", None) in (1, 13, 30) else "error")
    removed = 0
    real_roots = [_real(r) for r in roots if r]
    for sub in own_subtitles:
        try:
            if not sub or os.path.islink(sub):
                continue
            s_real = _real(sub)
            if os.path.isfile(s_real) and any(_inside(s_real, r) for r in real_roots):
                os.remove(s_real)
                removed += 1
        except OSError:
            pass
    return DeleteResult("deleted", "", freed, removed)


# ----------------------------------------------------------------- storage figures
def is_partial(name):
    lower = name.lower()
    return lower.endswith(PARTIAL_SUFFIXES) or ".part-frag" in lower or ".temp." in lower


def partial_files(folders, limit=WALK_LIMIT):
    """(count, bytes) of unfinished download pieces in VDL's download folders."""
    count = total = seen = 0
    done = set()
    for top in folders:
        top = _real(top) if top else None
        if not top or top in done or not os.path.isdir(top):
            continue
        done.add(top)
        for folder, dirs, files in os.walk(top):
            if folder == top and BACKUP_FOLDER in dirs:
                dirs.remove(BACKUP_FOLDER)
            for name in files:
                seen += 1
                if seen > limit:
                    return count, total
                if is_partial(name):
                    try:
                        st = os.lstat(os.path.join(folder, name))
                    except OSError:
                        continue
                    if stat.S_ISREG(st.st_mode):
                        count += 1
                        total += st.st_size
    return count, total


def free_space(folder):
    """Free bytes where folder is (or its nearest existing parent); None when unknown."""
    path = os.path.abspath(folder or ".")
    while path and not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def summary(rows, folders, backup_dir=None):
    """
    Storage figures for Settings > Storage. rows: Store.storage_rows().
    -> {"files", "bytes", "missing", "unfinished", "partial_count",
        "partial_bytes", "free", "backups", "backup_bytes"}
    Sizes of finished downloads are measured on disk (the history's size is
    used when a file can't be measured, e.g. a previous installation's file).
    """
    from vdl_store import ACTIVE_STATES, DONE, FAILED, MISSING
    files = total = missing = unfinished = 0
    for state, _category, path, bytes_total, _bytes_done in rows:
        if state == DONE:
            files += 1
            measured = size_of(path) if path else 0
            total += measured or (bytes_total or 0)
        elif state == MISSING:
            missing += 1
        elif state in ACTIVE_STATES or state == FAILED:
            unfinished += 1
    partial_count, partial_bytes = partial_files(folders)
    backups = backup_bytes = 0
    if backup_dir and os.path.isdir(backup_dir):
        for name in os.listdir(backup_dir):
            if name.lower().endswith(".zip"):
                backups += 1
                backup_bytes += size_of(os.path.join(backup_dir, name))
    return {"files": files, "bytes": total, "missing": missing, "unfinished": unfinished,
            "partial_count": partial_count, "partial_bytes": partial_bytes,
            "free": free_space(folders[0] if folders else None),
            "backups": backups, "backup_bytes": backup_bytes}
