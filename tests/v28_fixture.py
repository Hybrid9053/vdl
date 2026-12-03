"""
A realistic VDL 2.8.0 history (schema 3), written by the REAL 2.8.0 store code
(tests/legacy/vdl_store_v280.py), for upgrade, rollback and GUI tests.

build(path, media_dir) creates the database and the media files it points to
and returns {name: item_id}. Everything has fixed timestamps so screens that
show dates are reproducible (run with TZ=UTC).
"""

import importlib.util
import os
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
FIXED = 1764000000.0                  # 2025-11-24 16:00:00 UTC


def legacy_store():
    """The vdl_store module exactly as released in v2.8.0 (a separate module object)."""
    spec = importlib.util.spec_from_file_location(
        "vdl_store_v280", os.path.join(HERE, "legacy", "vdl_store_v280.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _file(path, size):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\0" * size)
    return path


def build(path, media_dir, store_module=None):
    st = store_module or legacy_store()
    s = st.Store(path, lock=False)
    try:
        ids = {}
        video = _file(os.path.join(media_dir, "Serengeti migration.mp4"), 4096)
        audio = _file(os.path.join(media_dir, "Taarab live.mp3"), 2048)
        torrent = os.path.join(media_dir, "Ubuntu ISO")
        _file(os.path.join(torrent, "ubuntu.iso"), 1024)
        removed = _file(os.path.join(media_dir, "Removed clip.mp4"), 512)

        ids["video"] = s.create_item(
            "https://www.youtube.com/watch?v=abcdefghijk", state=st.DONE,
            title="Serengeti migration", site="youtube", uploader="Wild Tanzania",
            kind="video", category="Video", duration_s=600.0, quality="best",
            source_key=st.source_key("youtube", "abcdefghijk"), method="native",
            bytes_done=4096, bytes_total=4096, file_path=video, finished_at=FIXED,
            meta={"format": "mp4", "height": 720})
        ids["audio"] = s.create_item(
            "https://example.com/taarab.mp3", state=st.DONE, title="Taarab live",
            site="example.com", kind="file", category="Audio", bytes_done=2048,
            bytes_total=2048, file_path=audio, finished_at=FIXED + 60)
        ids["torrent"] = s.create_item(
            "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567", state=st.DONE,
            title="Ubuntu ISO", kind="torrent", category="Torrents", file_path=torrent,
            bytes_done=1024, bytes_total=1024, finished_at=FIXED + 120)
        ids["missing"] = s.create_item(
            "https://example.com/gone.mp4", state=st.MISSING, title="Gone video",
            kind="file", category="Video", file_path=os.path.join(media_dir, "gone.mp4"),
            bytes_total=999, finished_at=FIXED + 180)
        ids["failed"] = s.create_item(
            "https://example.com/forbidden.mp4", state=st.FAILED, title="Forbidden clip",
            error="HTTP Error 403: Forbidden", error_kind="permanent", attempts=1)
        ids["paused"] = s.create_item(
            "https://example.com/big.mp4", state=st.PAUSED, title="Big lecture",
            bytes_done=5_000_000, bytes_total=20_000_000, resumable=1, method="aria2")
        ids["cancelled"] = s.create_item(
            "https://example.com/cancelled.mp4", state=st.CANCELLED, title="Cancelled clip")
        ids["pending"] = s.create_item(
            "https://example.com/later.mp4", state=st.PENDING, title="Watch later clip")
        ids["removed"] = s.create_item(
            "https://example.com/removed.mp4", state=st.DONE, title="Removed clip",
            category="Video", file_path=removed, finished_at=FIXED + 240)
        s.remove_from_library(ids["removed"])

        # Spaces: the four defaults (migration 2) + one of the user's own
        spaces = {sp["name"]: sp["id"] for sp in s.spaces()}
        ids["space_safari"] = s.create_space("Safari trips")
        s.add_to_space(ids["video"], spaces["Learning"])
        s.add_to_space(ids["video"], ids["space_safari"])
        s.add_to_space(ids["audio"], spaces["Entertainment"])

        # Playback: one part-watched (Continue Watching), one finished
        s.save_playback(ids["video"], 125_000, 600_000, subtitle="sw", audio_track="und")
        s.save_playback(ids["audio"], 60_000, 60_000)

        # Subtitles: one kept, one the user hid
        srt = _file(os.path.join(media_dir, "Serengeti migration.sw.srt"), 64)
        s.add_subtitle(ids["video"], srt, "file", language="sw", fmt="srt")
        s.hide_subtitle(ids["video"], os.path.join(media_dir, "Serengeti migration.en.srt"))

        s.set_setting("fixture", {"made_by": "v2.8.0 store", "version": 1})
    finally:
        s.close()
    return ids


def dump(path):
    """Every table's rows (sorted) and the schema version - for exact comparisons."""
    conn = sqlite3.connect(path)
    try:
        out = {"user_version": conn.execute("PRAGMA user_version").fetchone()[0], "tables": {}}
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        for name in names:
            rows = conn.execute(f"SELECT * FROM {name}").fetchall()
            out["tables"][name] = sorted(rows, key=repr)
        out["schema"] = sorted(r[0] for r in conn.execute(
            "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))
        return out
    finally:
        conn.close()
