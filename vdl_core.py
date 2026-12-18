"""
vdl_core.py - shared download engine used by both the command-line tool
(vdl.py) and the graphical app (main.py, desktop + Android).

How quality is achieved on each platform
  * Desktop with ffmpeg: yt-dlp downloads the best video + audio streams and
    ffmpeg merges them (any resolution, any codec).
  * Android (no ffmpeg): the best H.264 (avc1) MP4 video stream and the best
    AAC (m4a) audio stream are downloaded separately and merged with Android's
    built-in MediaMuxer (see android_muxer.py). This gives up to 1080p.
  * Anywhere else without ffmpeg: the best single file that already contains
    both video and audio.
"""

import copy
import os
import queue
import re
import errno
import shutil
import sys
import threading
import time
import traceback

from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import DownloadCancelled, determine_ext, determine_protocol

import vdl_net
import vdl_photos
import vdl_store
import vdl_torrent

__version__ = "3.1.1"
AUTHOR = "Ibrahim Abdalla Sharif"
GITHUB_URL = "https://github.com/Hybrid9053"
LINKEDIN_URL = "https://www.linkedin.com/in/ibrahimabdallasharif/"
REPO_URL = "https://github.com/Hybrid9053/vdl"
UPDATE_API = "https://api.github.com/repos/Hybrid9053/vdl/releases/latest"

IS_ANDROID = hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ
FFMPEG = None if IS_ANDROID or os.environ.get("VDL_NO_FFMPEG") else shutil.which("ffmpeg")
ARIA2 = None if IS_ANDROID else shutil.which("aria2c")
# One aria2 kept running for the whole app session (warm DHT and peer lists),
# instead of a cold one per batch. Android always; the desktop app turns it on
# at start (main.py). The command-line vdl keeps its own aria2 per run.
SHARE_ARIA2 = IS_ANDROID
JS_RUNTIME = None if IS_ANDROID else (shutil.which("deno") or shutil.which("node"))

URL_RE = re.compile(r"(?:https?://|magnet:\?)[^\s<>\"']+|file://[^\s<>\"']+?\.torrent\b", re.I)
YOUTUBE_RE = re.compile(r"(youtube\.com|youtu\.be)", re.I)
# Links that are (or may be) playlists / channels. "/@name" only counts when it is
# the channel page itself, not a video page like tiktok.com/@name/video/123.
PLAYLIST_HINT_RE = re.compile(
    r"([?&]list=|/playlist\b|/channel/|/c/|/user/|/sets/|/album"
    r"|/@[^/?#]+/?(?:$|[?#]|/(?:videos|shorts|streams|playlists|featured)\b))", re.I)
PLAYLIST_OFF_MESSAGE = ("this is a playlist / channel link - turn on 'Playlists' to "
                        "download all of its videos")

# Links and videos currently queued or downloading, across all batches, so the
# same thing is never downloaded twice at once (two workers would write the
# same files).
_ACTIVE_LOCK = threading.Lock()
_ACTIVE_URLS = set()
_ACTIVE_VIDEOS = set()


def _link(entry):
    """A link given as text or as a history item (dict with "url")."""
    return entry["url"] if isinstance(entry, dict) else entry


def is_downloading(url):
    """True if this exact link is already queued or downloading (any batch)."""
    with _ACTIVE_LOCK:
        return url.strip() in _ACTIVE_URLS

# Quality key -> (label shown to users, max height or special value)
QUALITIES = {
    "best": ("Best available", None),
    "1080": ("1080p", 1080),
    "720": ("720p", 720),
    "480": ("480p", 480),
    "audio": ("Audio only", "audio"),
}

DESKTOP_FORMATS = {
    "best": "bestvideo*+bestaudio/best",
    "1080": "bestvideo*+bestaudio/best",   # resolution is limited with format_sort "res"
    "720": "bestvideo*+bestaudio/best",
    "480": "bestvideo*+bestaudio/best",
    "audio": "bestaudio/best",
}

# Turbo mode: split big YouTube files into byte-range pieces downloaded in
# parallel. Helps when a site slows down each single connection; on a line that
# is already saturated it can be slightly slower, so it is off by default.
TURBO_CHUNK = 4 * 1024 * 1024
TURBO_CONNECTIONS = 4        # benchmarked: 4 x 4 MB pieces is no slower than 1 connection
                             # on a saturated line, and much faster when a site throttles

# Job states
QUEUED, WORKING, MERGING, DONE, FAILED, SKIPPED, CANCELLED = (
    "queued", "downloading", "merging", "done", "failed", "skipped", "cancelled")
MISSING = "missing"          # only for items restored from history whose file is gone
PAUSED = "paused"            # stopped by the user; partial files are kept for Resume
RETRY_WAIT = "retry_wait"    # a temporary error: tried again automatically after a pause
WAITING_NETWORK = "waiting_network"   # no connection (or mobile data with Wi-Fi only)

# Automatic retries after temporary errors: wait 30 s, then 2 min, then 10 min
RETRY_DELAYS = (30, 120, 600)
MAX_AUTO_RETRIES = len(RETRY_DELAYS)
LOW_STORAGE = 100 * 1024 * 1024        # don't start a download with less free space than this
NETWORK_CHECK_INTERVAL = 10.0          # seconds between Wi-Fi-only checks while downloading

# History (vdl_store) state of a finished/restored item -> Job state
_STORE_TO_JOB = {
    vdl_store.DONE: DONE, vdl_store.FAILED: FAILED, vdl_store.CANCELLED: CANCELLED,
    vdl_store.SKIPPED: SKIPPED, vdl_store.MISSING: MISSING, vdl_store.PAUSED: PAUSED,
    vdl_store.RETRY_WAIT: RETRY_WAIT, vdl_store.WAITING_NETWORK: WAITING_NETWORK,
}
WAIT_WIFI_TEXT = "Waiting for Wi-Fi (Wi-Fi only is on)"
WAIT_NETWORK_TEXT = "Waiting for connection"

# ----- error classification (Adaptive): what to do when a download fails
_PERMANENT = re.compile(
    r"video unavailable|this video is unavailable|private video|video is private|has been removed"
    r"|account (?:has been )?terminated|no longer available|not available in your country"
    r"|geo.?restrict|unsupported url|no video found|no video formats found|does not exist"
    r"|http error 40[014]\b|http error 410|sign in to confirm your age|members.only|join this channel"
    r"|copyright|requested format is not available|only offers separate video and audio"
    r"|install ffmpeg|drm|login required|this content isn.t available|premieres in", re.I)
_STORAGE = re.compile(r"not enough storage|no space left|disk (?:is )?full|errno 28|enospc", re.I)
_NETWORK = re.compile(
    r"network is unreachable|temporary failure in name resolution|name or service not known"
    r"|getaddrinfo failed|no address associated with hostname|nodename nor servname"
    r"|failed to resolve|no route to host|network is down|errno 101|errno -3\b|errno 7\b", re.I)


# A site that can't be reached while the device is online: often blocked on
# this network (3.1.1). Matches yt-dlp / urllib3 connect and read timeouts.
_UNREACHABLE = re.compile(
    r"(?:Connection to|host=')(?:www\.|api\.|m\.)?([a-z0-9.-]+\.[a-z]{2,})'?[^\n]*?"
    r"(?:timed out|connection refused|connection reset)", re.I)


def unreachable_message(message):
    """A readable message when a site's server could not be reached, else None."""
    m = _UNREACHABLE.search(message or "")
    if not m:
        return None
    return (f"VDL could not reach {m.group(1).lower()}. It may be blocked on this network - "
            "try another connection or a VPN.")


def classify_error(message):
    """
    'permanent'  - retrying won't help (removed, private, unsupported...)
    'storage'    - the device is full: paused until the user frees space
    'user'       - the user has to change something (e.g. turn on Playlists)
    'network'    - no connection: wait for it to come back
    'transient'  - anything else (timeouts, server errors, 403 on an expired
                   link...): try again automatically after a pause
    """
    msg = message or ""
    if PLAYLIST_OFF_MESSAGE in msg:
        return "user"
    if _STORAGE.search(msg):
        return "storage"
    if _PERMANENT.search(msg):
        return "permanent"
    if _NETWORK.search(msg):
        return "network"
    return "transient"

# How each download method behaves when paused / interrupted and started again.
# True only where a test interrupts a real download and checks that it
# continues from the partial data and gives a byte-identical file
# (tests/resume_check.py); everything else is shown as "will restart".
METHOD_RESUMES = {
    "ytdlp": True,            # single file: .part + HTTP Range
    "ytdlp-turbo": True,      # YouTube byte-range pieces: .part + .ytdl piece index
    "aria2-file": True,       # 16 connections: .aria2 control file
    "torrent": True,          # aria2 re-checks the pieces it already has
    "android-merge": True,    # the two parts resume as "ytdlp-turbo"/"ytdlp"; the merge restarts
    "live": False,            # live streams cannot continue where they stopped
    "photo": False,           # (3.1.1) a picture is small: it simply starts again
}
VIDEO_EXTS = {"mp4", "mkv", "webm", "mov", "avi", "flv", "m4v", "3gp", "ts", "wmv", "mpg", "mpeg"}
AUDIO_EXTS = {"mp3", "m4a", "aac", "opus", "ogg", "oga", "flac", "wav", "wma", "weba"}
PHOTO_EXTS = vdl_photos.IMAGE_EXTS
PROGRESS_SAVE_INTERVAL = 5.0  # seconds between progress writes to the history database


# --------------------------------------------------------------------------- helpers
def extract_urls(text):
    """Return every http(s), magnet and local .torrent link in text, in order, without duplicates."""
    seen, urls = set(), []
    for u in URL_RE.findall(text or ""):
        u = u.rstrip(").,;]")
        if u not in seen:
            seen.add(u)
            urls.append(u)
    return urls


def human_size(n):
    if not n:
        return "?"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def path_size(path):
    """Size of a file, or of everything inside a folder (multi-file torrents)."""
    if os.path.isdir(path):
        return sum(os.path.getsize(os.path.join(root, f))
                   for root, _, files in os.walk(path) for f in files)
    return os.path.getsize(path)


def human_time(s):
    if s is None:
        return "?"
    s = int(s)
    if s >= 3600:
        return f"{s // 3600}h{s % 3600 // 60:02d}m"
    if s >= 60:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s}s"


def apply_turbo(info, chunk=TURBO_CHUNK):
    """
    Turn every large single-file YouTube format into a list of byte-range
    pieces (the `range=` URL parameter YouTube already supports), so yt-dlp's
    fragment downloader fetches them over several connections at once.
    The resulting file is byte-for-byte identical.
    """
    for f in info.get("formats") or []:
        url, size = f.get("url"), f.get("filesize")
        if not url or not size or size < 3 * chunk or f.get("fragments"):
            continue
        if (f.get("protocol") or determine_protocol(f)) not in ("https", "http"):
            continue
        if not urlparse(url).netloc.endswith("googlevideo.com"):
            continue
        sep = "&" if "?" in url else "?"
        f["fragments"] = [{"url": f"{url}{sep}range={start}-{min(start + chunk, size) - 1}"}
                          for start in range(0, size, chunk)]
        f["protocol"] = "http_dash_segments"
        f["_vdl_turbo"] = True
        f.pop("downloader_options", None)
    return info


def engine_description(use_aria2=True, fragments=8):
    parts = []
    if use_aria2 and ARIA2:
        parts.append("aria2c x16 (other sites)")
    parts.append(f"native x{fragments} chunks" + (" (YouTube)" if use_aria2 and ARIA2 else ""))
    if FFMPEG:
        parts.append("ffmpeg merge")
    elif IS_ANDROID:
        parts.append("Android MediaMuxer merge")
    else:
        parts.append("no ffmpeg: single-file formats only")
    return ", ".join(parts)


# --------------------------------------------------------------------------- updates
def ssl_context():
    """HTTPS context with certifi's certificates (Android has no system store for Python)."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return None


_SITE_NAMES = {"youtube": "YouTube", "youtubetab": "YouTube", "tiktok": "TikTok", "instagram": "Instagram",
               "facebook": "Facebook", "twitter": "X (Twitter)", "vimeo": "Vimeo", "soundcloud": "SoundCloud",
               "dailymotion": "Dailymotion", "reddit": "Reddit", "twitch:vod": "Twitch", "bilibili": "Bilibili"}


def site_name(extractor, url):
    """Friendly site name: 'YouTube', or the web address for direct files."""
    name = _SITE_NAMES.get((extractor or "").lower())
    if name:
        return name
    if not extractor or extractor.lower() in ("generic", "html5mediaembed"):
        host = urlparse(url or "").hostname or ""
        return (host[4:] if host.startswith("www.") else host) or None
    return extractor


def version_tuple(version):
    """'v2.10.1' -> (2, 10, 1); used to compare release versions."""
    return tuple(int(n) for n in re.findall(r"\d+", version or "")[:3])


def pick_apk(assets, abi=None):
    """
    Choose the right APK from a release: the one for this phone's CPU type
    (e.g. VDL-v2.1.0-arm64-v8a.apk), else the universal "all-devices" APK,
    else any APK.
    """
    apks = [a for a in assets or [] if str(a.get("name", "")).endswith(".apk")]
    for wanted in ([f"-{abi}.apk"] if abi else []) + ["-all-devices.apk"]:
        for a in apks:
            if a["name"].endswith(wanted):
                return a.get("browser_download_url")
    return apks[0].get("browser_download_url") if apks else None


def check_for_update(timeout=6, current=None, abi=None):
    """
    Ask GitHub for the latest VDL release. Returns a dict
    {"version", "page_url", "apk_url"} when it is newer than this copy,
    otherwise None (also when offline). Only api.github.com is contacted.
    abi: this phone's CPU type, to pick the smallest matching APK.
    """
    import json
    import urllib.request
    current = current or __version__
    try:
        context = ssl_context()
        request = urllib.request.Request(UPDATE_API, headers={
            "Accept": "application/vnd.github+json", "User-Agent": f"VDL/{current}"})
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            data = json.load(response)
    except Exception:
        return None
    tag = data.get("tag_name") or ""
    if not tag or data.get("draft") or data.get("prerelease"):
        return None
    if version_tuple(tag) <= version_tuple(current):
        return None
    apk = pick_apk(data.get("assets"), abi)
    import vdl_update
    return {"version": tag.lstrip("vV"),
            "page_url": data.get("html_url") or f"{REPO_URL}/releases/latest",
            "apk_url": apk,
            "asset": vdl_update.release_asset(data.get("assets"), abi)}   # v2.8: in-app update


# --------------------------------------------------------------------------- job
class Job:
    """State of one video. Read by the UI; written only by the worker thread."""

    def __init__(self, idx, url):
        self.idx = idx
        self.url = url
        self.title = url
        self.stop_requested = False   # set by DownloadManager.cancel_job()
        self.status = QUEUED
        self.phase = ""          # "video" / "audio" when downloading in two parts
        self.note = "Getting video info..."
        self.external = False    # True when aria2c downloads it (no live progress)
        self.torrent = vdl_torrent.is_torrent_link(url)
        self.peers = 0
        if self.torrent:
            self.note = "Starting torrent..."
        self.percent = 0.0
        self.downloaded = 0
        self.total = 0
        self.speed = None
        self.eta = None
        self.filepath = None
        self.error = None
        self.started = None
        self.finished = None
        # Filled from the video info (saved in the history database)
        self.item_id = None
        self.site = None         # friendly name ("YouTube")
        self.extractor = None    # yt-dlp's name ("Youtube"), part of source_key
        self.video_id = None
        self.duration = None
        self.thumbnail = None
        self.uploader = None
        self.restored = False    # True for an item loaded from history (no manager)
        self.pause_requested = False  # set by DownloadManager.pause_job()
        self.quality = None      # None = the manager's quality
        self.method = None       # see METHOD_RESUMES
        self.stop_as = None      # status to take when stopped on purpose (PAUSED / WAITING_NETWORK)
        self.force = False       # download even if it was downloaded before (chosen in Collect)
        self.attempts = 0        # automatic attempts used (retries and restarts)
        self.next_attempt_at = None
        self.wait_reason = None  # WAITING_NETWORK: WAIT_NETWORK_TEXT / WAIT_WIFI_TEXT
        self.pause_reason = None # PAUSED by VDL itself (e.g. storage full)
        self.error_kind = None
        self._net_checked = 0.0
        self._net_bytes = -1     # bytes at the last network check (data still flowing?)

    @classmethod
    def from_item(cls, item, idx=0):
        """A finished Job rebuilt from a history row (vdl_store item dict)."""
        job = cls(idx, item["url"])
        job.item_id = item["id"]
        job.restored = True
        job.title = item.get("title") or item["url"]
        job.status = _STORE_TO_JOB.get(item["state"], FAILED)
        job.error = item.get("error")
        if job.status == FAILED and not job.error:
            job.error = "unknown error"
        job.filepath = item.get("file_path")
        job.started = item.get("started_at") or item.get("created_at")
        job.finished = item.get("finished_at") or item.get("updated_at")
        job.downloaded = item.get("bytes_done") or 0
        job.total = item.get("bytes_total") or 0
        job.percent = 100.0 if job.status == DONE else (
            job.downloaded * 100 / job.total if job.total else 0)
        job.site = item.get("site")
        job.duration = item.get("duration_s")
        job.thumbnail = item.get("thumbnail_url")
        job.uploader = item.get("uploader")
        job.quality = item.get("quality")
        job.method = item.get("method")
        job.attempts = item.get("attempts") or 0
        job.next_attempt_at = item.get("next_attempt_at")
        job.error_kind = item.get("error_kind")
        if job.status == WAITING_NETWORK:
            job.wait_reason, job.error = item.get("error") or WAIT_NETWORK_TEXT, None
        elif job.status == PAUSED and item.get("error"):
            job.pause_reason, job.error = item["error"], None
        job.note = ""
        return job

    @property
    def resumable(self):
        """True/False when known for the method used, None when not known yet."""
        return METHOD_RESUMES.get(self.method) if self.method else None

    @property
    def elapsed(self):
        if not self.started:
            return 0
        return (self.finished or time.time()) - self.started

    def status_text(self):
        if self.status == QUEUED:
            return "Waiting..."
        if self.status == WORKING:
            phase = f"{self.phase}: " if self.phase else ""
            if not self.downloaded:
                return phase + self.note
            if not self.total:
                return f"{phase}{human_size(self.downloaded)}  {human_size(self.speed)}/s"
            peers = f"  -  {self.peers} peers" if self.torrent else ""
            return (f"{phase}{self.percent:.0f}%  {human_size(self.downloaded)} / {human_size(self.total)}"
                    f"  -  {human_size(self.speed)}/s  -  ETA {human_time(self.eta)}{peers}")
        if self.status == MERGING:
            return "Merging video and audio..."
        if self.status == DONE:
            if getattr(self, "_size_text", None) is None:      # walk folders only once
                self._size_text = (human_size(path_size(self.filepath))
                                   if self.filepath and os.path.exists(self.filepath) else "")
            size = self._size_text
            took = f" in {human_time(self.elapsed)}" if self.elapsed > 0 and not self.restored else ""
            return f"Done{took}  {size}".strip()
        if self.status == SKIPPED:
            if self.note.startswith("Already downloading"):
                return self.note
            return "Already downloaded - skipped"
        if self.status == CANCELLED:
            return "Cancelled"
        if self.status == MISSING:
            return "File was deleted or moved"
        if self.status == RETRY_WAIT:
            wait = max(0, (self.next_attempt_at or 0) - time.time())
            when = f"in {human_time(wait)}" if wait >= 1 else "now"
            return f"Trying again {when} (attempt {self.attempts + 1} of {MAX_AUTO_RETRIES + 1}): {self.error}"
        if self.status == WAITING_NETWORK:
            return (self.wait_reason or WAIT_NETWORK_TEXT) + " - continues by itself"
        if self.status == PAUSED and self.pause_reason:
            return f"Paused: {self.pause_reason}"
        if self.status == PAUSED:
            if self.resumable is False:
                return "Paused - will start again from the beginning"
            done = (f" at {self.percent:.0f}%" if self.total and self.downloaded
                    else f" at {human_size(self.downloaded)}" if self.downloaded else "")
            return f"Paused{done} - tap Resume to continue"
        return f"Failed: {self.error}"


class _Logger:
    """Keeps yt-dlp quiet and forwards only useful messages."""

    def __init__(self, manager, job):
        self.m, self.job = manager, job

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        low = msg.lower()
        if "javascript runtime" in low or "deprecated" in low or "sabr" in low:
            return
        self.m._log(f"[{self.job.idx}] warning: {msg}")

    def error(self, msg):
        self.job.error = msg.replace("ERROR: ", "").strip()


# --------------------------------------------------------------------------- scheduler
class Scheduler:
    """
    Starts waiting downloads again (Adaptive + Continuity):
      * retry_wait items once their next_attempt_at has passed,
      * waiting_network items as soon as the connection (or Wi-Fi) is back.
    submit(items) receives history items (dicts) to resume; it is called from
    the scheduler's own thread, which keeps running while VDL is in the background.
    """

    def __init__(self, store, submit, network=None, wifi_only=lambda: False, interval=5.0):
        self.store, self.submit = store, submit
        self.network = network or vdl_net.network_state
        self.wifi_only = wifi_only
        self.interval = interval
        self.waiting = 0            # items still waiting after the last check
        self._stop = threading.Event()
        self._thread = None

    def due(self, now=None):
        now = time.time() if now is None else now
        items = self.store.waiting()
        self.waiting = len(items)
        ready, net = [], None
        for item in items:
            if is_downloading(item["url"]):
                continue
            if item["state"] == vdl_store.RETRY_WAIT:
                if (item.get("next_attempt_at") or 0) <= now:
                    ready.append(item)
            else:
                net = net or self.network()
                if net.allows(self.wifi_only()):
                    ready.append(item)
        return ready

    def count_waiting(self):
        try:
            self.waiting = len(self.store.waiting())
        except Exception:
            pass
        return self.waiting

    def run_once(self, now=None):
        try:
            ready = self.due(now)
            if ready:
                self.submit(ready)
            return ready
        except Exception as e:                 # keep the scheduler alive
            print("VDL: scheduler:", e)
            return []

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _loop(self):
        try:
            while not self._stop.wait(self.interval):
                self.run_once()
        finally:
            if IS_ANDROID:                      # the network check used pyjnius
                try:
                    from jnius import detach
                    detach()
                except Exception:
                    pass


# --------------------------------------------------------------------------- manager
class DownloadManager:
    """
    Downloads many links in parallel.

    on_update(job)  - called (from worker threads) whenever a job changes
    on_log(text)    - called with informational messages
    on_finish(jobs) - called once when everything is finished
    """

    def __init__(self, output_dir, quality="best", jobs=3, fragments=8, playlist=False,
                 use_aria2=True, on_update=None, on_log=None, on_finish=None, archive=True,
                 turbo=False, state_dir=None, store=None, auto_retry=False, network=None,
                 wifi_only=False):
        if quality not in QUALITIES:
            raise ValueError(f"unknown quality {quality!r}")
        self.output_dir = os.path.abspath(os.path.expanduser(output_dir))
        self.quality = quality
        self.jobs = max(1, int(jobs))
        self.fragments = max(1, int(fragments))
        self.playlist = playlist
        self.use_aria2 = use_aria2
        self.archive = archive
        self.turbo = turbo
        self.state_dir = state_dir or os.path.join(self.output_dir, ".vdl")
        # Android: download into private storage first and move only the finished
        # file to the public folder. Names in Download/ can be blocked by files an
        # earlier install left behind, and half-finished files stay out of sight.
        self.work_dir = os.path.join(self.state_dir, "work") if IS_ANDROID else self.output_dir
        if self.work_dir != self.output_dir:
            prune_old_files(self.work_dir, max_age_days=7)   # paused downloads keep their parts a week
        self._aria2 = None
        self._aria2_lock = threading.Lock()
        self.store = store            # vdl_store.Store for history (None = keep nothing)
        # Adaptive: with auto_retry, temporary errors become "retry_wait" and a lost
        # connection "waiting_network" (a Scheduler starts them again); without it
        # (command line) they fail as before.
        self.auto_retry = auto_retry
        self.network = network or vdl_net.network_state
        self.wifi_only = wifi_only
        user_update = on_update or (lambda job: None)

        def on_update_and_save(job):
            self._persist(job)
            user_update(job)
        self.on_update = on_update_and_save
        self._persist_lock = threading.Lock()
        self.on_log = on_log or (lambda msg: None)
        self.on_finish = on_finish or (lambda jobs: None)
        self.all_jobs = []
        self._queue = queue.Queue()
        self._cancel = threading.Event()
        self._finished = False
        self._closing = False      # set once the batch is over; add() then returns False
        self._outstanding = 0      # jobs queued or running
        self._feeding = 0          # add()/initial feeds still adding jobs
        self._lock = threading.Lock()

    # ----- public API
    def start(self, urls):
        """Start in the background and return immediately (for GUIs)."""
        claimed = self._claim(urls)           # registered now, so a quick second ADD is a duplicate
        t = threading.Thread(target=self.run, args=(claimed,), kwargs={"_claimed": True}, daemon=True)
        t.start()
        return t

    def _claim(self, urls):
        """Register links as 'downloading' right away; returns the ones not already active."""
        fresh = []
        with _ACTIVE_LOCK:
            for url in urls:
                key = _link(url).strip()
                if key in _ACTIVE_URLS:
                    self._log(f"Already downloading: {_link(url)}")
                    continue
                _ACTIVE_URLS.add(key)
                fresh.append(url)
        return fresh

    def run(self, urls, _claimed=False):
        """Download everything and block until finished. Returns the list of jobs."""
        if not _claimed:
            urls = self._claim(urls)
        try:
            return self._run(urls)
        finally:
            with self._lock:
                self._closing = True          # never accept add() after this point
            if not self._finished:
                self._finished = True
                self.on_finish(self.all_jobs)

    def _run(self, urls):
        os.makedirs(self.output_dir, exist_ok=True)
        with self._lock:
            self._feeding += 1                  # the initial links count as one feed
        workers = [threading.Thread(target=self._worker, daemon=True) for _ in range(self.jobs)]
        for w in workers:
            w.start()
        try:
            self._feed(urls, claimed=True)
        finally:
            with self._lock:
                self._feeding -= 1
        for w in workers:
            w.join()
        if self._aria2 and not SHARE_ARIA2:   # a shared aria2 stays for the app session
            self._aria2.stop()
        self._finished = True
        self.on_finish(self.all_jobs)
        return self.all_jobs

    def add(self, urls):
        """
        Add more links to a batch that is still running (e.g. a link pasted or
        a magnet tapped while downloading). Returns False if the batch already
        finished; then start a new DownloadManager instead.
        """
        with self._lock:
            if self._closing or self._cancel.is_set():
                return False
            self._feeding += 1
        urls = self._claim(urls)
        def feed():
            try:
                self._feed(urls, claimed=True)
            finally:
                with self._lock:
                    self._feeding -= 1
        threading.Thread(target=feed, daemon=True).start()
        return True

    def _feed(self, urls, claimed=False):
        """urls were already claimed by _claim(); playlist entries are claimed here."""
        for url in urls:
            if self._cancel.is_set():
                self._unclaim(_link(url))
                continue
            if isinstance(url, dict):                # a download from history: resume it
                self._add_job(url["url"], claimed=claimed, item=url)
            elif self.playlist and not vdl_torrent.is_torrent_link(url) and PLAYLIST_HINT_RE.search(url):
                self._unclaim(url)                   # the playlist link itself is not a job
                for entry in self._expand_playlist(url):
                    if self._cancel.is_set():
                        break
                    self._add_job(entry)
            else:
                self._add_job(url, claimed=claimed)

    @staticmethod
    def _unclaim(url):
        with _ACTIVE_LOCK:
            _ACTIVE_URLS.discard(url.strip())

    def cancel_job(self, job):
        """Cancel one download (queued or running); the others continue."""
        job.stop_requested = True          # the worker sets the status (no race)
        self.on_update(job)

    def pause_job(self, job):
        """Pause one download: it stops, keeps its partial files and can be resumed later."""
        job.pause_requested = True
        job.stop_as = PAUSED
        job.stop_requested = True
        self.on_update(job)

    def _stop_status(self, job):
        """Status for a job that was stopped: paused (by the user) or cancelled."""
        if self._cancel.is_set():
            return CANCELLED
        return job.stop_as or (PAUSED if job.pause_requested else CANCELLED)

    def _stopped(self, job):
        return self._cancel.is_set() or job.stop_requested

    def cancel(self):
        self._cancel.set()
        self._log("Cancelling... (partial files are kept and resumed next time)")

    @property
    def cancelled(self):
        return self._cancel.is_set()

    # ----- internals
    def _log(self, msg):
        self.on_log(msg)

    def _add_job(self, url, claimed=False, item=None):
        key = url.strip()
        if not claimed:
            with _ACTIVE_LOCK:
                if key in _ACTIVE_URLS:
                    self._log(f"Already downloading: {url}")
                    return None
                _ACTIVE_URLS.add(key)
        with self._lock:
            job = Job(len(self.all_jobs) + 1, url)
            job._active_url = key
        job.quality = (item or {}).get("quality") or self.quality
        if not self._record(job, item):
            with _ACTIVE_LOCK:
                _ACTIVE_URLS.discard(key)
            self._log(f"Already downloading: {url}")
            return None
        with self._lock:
            job.idx = len(self.all_jobs) + 1
            self.all_jobs.append(job)
            self._outstanding += 1
        self.on_update(job)
        self._queue.put(job)
        return job

    # ----- history (vdl_store)
    def _record(self, job, item=None):
        """
        Create the history item for a new job, or put an existing one (Resume /
        Retry / continuing after a restart) back in the queue.
        False if the link is already active in the history.
        """
        if self.store is None:
            return True
        if item is not None:
            return self._requeue(job, item)
        try:
            job.item_id = self.store.create_item(
                job.url, state=vdl_store.QUEUED, quality=job.quality,
                kind="torrent" if job.torrent else "unknown",
                category="Torrents" if job.torrent else ("Audio" if job.quality == "audio" else "Video"))
        except vdl_store.DuplicateActive:
            # The link has a paused download: adding it again means "continue it"
            try:
                existing = self.store.find_active(job.url)
            except Exception:
                existing = None
            if existing and existing["state"] == vdl_store.PAUSED:
                return self._requeue(job, existing)
            return False
        except Exception as e:             # history problems must never stop a download
            self._log(f"history: could not save {job.url}: {e}")
        return True

    def _requeue(self, job, item):
        job.item_id = item["id"]
        if item.get("title"):
            job.title = item["title"]
        job.method = item.get("method")
        try:
            current = self.store.get(job.item_id)
            if current is None:                  # removed from history meanwhile: start fresh
                job.item_id = None
                return self._record(job)
            job.attempts = current.get("attempts") or 0
            if current["state"] != vdl_store.QUEUED:
                again = current["state"] == vdl_store.MISSING       # (v3.0) the file was deleted or moved
                manual = again or current["state"] in (vdl_store.FAILED, vdl_store.CANCELLED,
                                                       vdl_store.PAUSED)
                detail = {vdl_store.RETRY_WAIT: "automatic retry",
                          vdl_store.WAITING_NETWORK: "connection is back",
                          vdl_store.PENDING: "started from Collect",
                          vdl_store.MISSING: "download again"}.get(current["state"], "resumed by user")
                if manual:
                    job.attempts = 0
                self.store.transition(job.item_id, vdl_store.QUEUED, detail=detail,
                                      **({"attempts": 0} if manual else {}))
                if current["state"] in (vdl_store.PENDING, vdl_store.MISSING) or current.get("file_path"):
                    # chosen by the user: no "already downloaded" skip. (v3.0 Phase 3) An
                    # entry with a file_path was downloaded before (the path is saved only
                    # when a download finished): a download again stays one after an
                    # interruption, or the archive would skip it and the entry be deleted
                    job.force = True
                if current["state"] == vdl_store.RETRY_WAIT:
                    job.note = "Trying again..."
                elif current["state"] == vdl_store.WAITING_NETWORK:
                    job.note = "Connection is back - continuing..."
            else:
                job.note = "Continuing after restart..."
            if current["state"] == vdl_store.MISSING:
                job.downloaded = job.total = 0    # (the old file's sizes: starts from nothing)
            else:
                job.downloaded = current.get("bytes_done") or 0
                job.total = current.get("bytes_total") or 0
            job.percent = job.downloaded * 100 / job.total if job.total else 0
        except vdl_store.DuplicateActive:
            return False
        except vdl_store.InvalidTransition as e:
            self._log(f"history: cannot resume item {job.item_id}: {e}")
            job.item_id = None
            return self._record(job)
        except Exception as e:
            self._log(f"history: could not resume item {job.item_id}: {e}")
        job._saved_state = vdl_store.QUEUED
        return True

    def _store_state(self, job, current):
        """The history state that matches job.status right now."""
        if job.status == QUEUED:
            return vdl_store.QUEUED
        if job.status == WORKING:
            # Once downloading, stay there (the audio part restarts the byte count)
            if current == vdl_store.DOWNLOADING or job.downloaded:
                return vdl_store.DOWNLOADING
            return vdl_store.STARTING
        if job.status == MERGING:
            return vdl_store.FINALIZING
        if job.status == SKIPPED:
            return vdl_store.SKIPPED
        if job.status == PAUSED:
            return vdl_store.PAUSED
        if job.status == RETRY_WAIT:
            return vdl_store.RETRY_WAIT
        if job.status == WAITING_NETWORK:
            return vdl_store.WAITING_NETWORK
        return {DONE: vdl_store.DONE, FAILED: vdl_store.FAILED,
                CANCELLED: vdl_store.CANCELLED}.get(job.status, vdl_store.FAILED)

    def _persist(self, job, force=False):
        """
        Save a job's state to the history database: every state change at once,
        progress at most every PROGRESS_SAVE_INTERVAL seconds.
        """
        if self.store is None or job.item_id is None:
            return
        try:
            with self._persist_lock:      # one save at a time keeps the order right
                current = getattr(job, "_saved_state", vdl_store.QUEUED)
                target = self._store_state(job, current)
                now = time.time()
                if target == current and not force and \
                        now - getattr(job, "_saved_at", 0) < PROGRESS_SAVE_INTERVAL:
                    return
                if target == vdl_store.SKIPPED:
                    # "already downloaded" / duplicates of a running download / playlist
                    # placeholders: the Library already has (or will have) the real entry
                    self.store.delete(job.item_id)
                    job.item_id = None
                    return
                fields = self._job_fields(job, target)
                if (target != current and target not in vdl_store.ALLOWED.get(current, ())
                        and vdl_store.STARTING in vdl_store.ALLOWED.get(current, ())
                        and target in vdl_store.ALLOWED[vdl_store.STARTING]):
                    # an update was missed (e.g. queued -> downloading): record the step between
                    self.store.transition(job.item_id, vdl_store.STARTING)
                self.store.transition(job.item_id, target, detail=self._detail(job, target), **fields)
                job._saved_state, job._saved_at = target, now
        except vdl_store.InvalidTransition as e:
            self._log(f"history: {e} (item {job.item_id})")
        except Exception as e:
            self._log(f"history: could not update item {job.item_id}: {e}")

    @staticmethod
    def _detail(job, state):
        if state == vdl_store.FAILED:
            return job.error
        if state == vdl_store.DONE:
            return job.filepath
        return None

    def _job_fields(self, job, state):
        fields = {"bytes_done": int(job.downloaded or 0), "bytes_total": int(job.total or 0) or None}
        if job.title and job.title != job.url:
            fields["title"] = job.title
        if job.site:
            fields["site"] = job.site
        if job.extractor and job.video_id:
            fields["source_key"] = vdl_store.source_key(job.extractor, job.video_id)
        for attr, col in (("duration", "duration_s"), ("thumbnail", "thumbnail_url"),
                          ("uploader", "uploader")):
            value = getattr(job, attr)
            if value:
                fields[col] = value
        if job.started:
            fields["started_at"] = job.started
        if job.method:
            fields["method"] = job.method
            resumes = METHOD_RESUMES.get(job.method)
            fields["resumable"] = None if resumes is None else int(resumes)
        fields["attempts"] = job.attempts
        if state == vdl_store.FAILED:
            fields["error"] = job.error or "unknown error"
            fields["error_kind"] = job.error_kind or classify_error(job.error)
        elif state == vdl_store.RETRY_WAIT:
            fields.update(error=job.error, error_kind="transient", next_attempt_at=job.next_attempt_at)
        elif state == vdl_store.WAITING_NETWORK:
            fields.update(error=job.wait_reason or WAIT_NETWORK_TEXT, error_kind="network")
        elif state == vdl_store.PAUSED and job.pause_reason:
            fields.update(error=job.pause_reason, error_kind="user")
        elif state in vdl_store.ACTIVE_STATES or state == vdl_store.DONE:
            fields.update(error=None, error_kind=None, next_attempt_at=None)
        if job.filepath:
            fields["file_path"] = job.filepath
            if state == vdl_store.DONE:
                fields["attempts"] = 0               # finished: forget earlier interruptions
                kind, category = classify_file(job.filepath, job.torrent)
                fields["kind"], fields["category"] = kind, category
                size = path_size(job.filepath) if os.path.exists(job.filepath) else 0
                if size:
                    fields["bytes_done"] = fields["bytes_total"] = size
        return fields

    @staticmethod
    def _release(job):
        with _ACTIVE_LOCK:
            _ACTIVE_URLS.discard(getattr(job, "_active_url", None))
            _ACTIVE_VIDEOS.discard(getattr(job, "_active_video", None))

    def _expand_playlist(self, url):
        """Turn a playlist link into one link per video (or keep the single video)."""
        opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
                "noplaylist": not self.playlist, "logger": _Logger(self, Job(0, url))}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False, process=True)
        except Exception as e:  # let the normal download report the error
            self._log(f"Could not read playlist {url}: {e}")
            return [url]
        if not info or info.get("_type") != "playlist":
            return [url]
        entries = [e for e in (info.get("entries") or []) if e]
        links = [e.get("webpage_url") or e.get("url") for e in entries]
        links = [u for u in links if u]
        self._log(f"Playlist '{info.get('title', url)}': {len(links)} videos")
        return links or [url]

    def _worker(self):
        try:
            while True:
                try:
                    job = self._queue.get(timeout=0.3)
                except queue.Empty:
                    # Finished when nothing is queued, running or still being added.
                    with self._lock:
                        if self._closing or (self._outstanding == 0 and self._feeding == 0):
                            self._closing = True
                            return
                    continue
                try:
                    if self._stopped(job):
                        job.status = self._stop_status(job)
                        self.on_update(job)
                        continue
                    self._process(job)
                except BaseException as e:     # never leave a job stuck on screen
                    if job.status in (QUEUED, WORKING, MERGING):
                        job.status = FAILED
                        job.error = f"unexpected error: {e!r}"[:300]
                        self.on_update(job)
                    if not isinstance(e, Exception):
                        raise
                finally:
                    self._persist(job, force=True)
                    self._release(job)
                    with self._lock:
                        self._outstanding -= 1
        finally:
            if IS_ANDROID:  # threads that used pyjnius must detach before exiting
                try:
                    from jnius import detach
                    detach()
                except Exception:
                    pass

    # ----- Adaptive: what to do before starting and after an error
    def _ready_to_start(self, job):
        """Check connection, Wi-Fi-only and storage before starting. False = job was parked."""
        net = self.network()
        if not net.allows(self.wifi_only):
            job.status = WAITING_NETWORK
            job.wait_reason = WAIT_WIFI_TEXT if net.online else WAIT_NETWORK_TEXT
            return False
        try:
            free = shutil.disk_usage(self.work_dir if os.path.isdir(self.work_dir) else self.output_dir).free
        except OSError:
            free = None
        if free is not None and free < LOW_STORAGE:
            job.status = PAUSED
            job.pause_reason = (f"storage is almost full ({human_size(free)} free) - "
                                "free up space and tap Resume")
            return False
        return True

    def _failed(self, job, exc=None):
        """Decide between failed, retry later, wait for the connection, or pause (storage)."""
        kind = classify_error(job.error)
        if isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ENOSPC:
            kind = "storage"
        job.error_kind = kind
        if not self.auto_retry or kind in ("permanent", "user"):
            job.status = FAILED
            job.error = unreachable_message(job.error) or job.error
            return
        if kind == "storage":
            job.status = PAUSED
            job.pause_reason = f"{job.error} - free up space and tap Resume"
            job.error = None
            return
        net = self.network(max_age=0) if kind == "network" else self.network()
        if kind == "network" or not net.online:
            job.status, job.error = WAITING_NETWORK, None
            job.wait_reason = WAIT_NETWORK_TEXT
            return
        if not net.allows(self.wifi_only):
            job.status, job.error, job.wait_reason = WAITING_NETWORK, None, WAIT_WIFI_TEXT
            return
        if job.attempts < MAX_AUTO_RETRIES:
            job.next_attempt_at = time.time() + RETRY_DELAYS[job.attempts]
            job.attempts += 1
            job.status = RETRY_WAIT
            return
        job.status = FAILED
        job.error = unreachable_message(job.error) or f"{job.error} (tried {job.attempts + 1} times)"

    def _check_network_while_downloading(self, job):
        """Wi-Fi only: stop (and wait) when the phone switches to mobile data,
        or when the connection is gone (no data since the last check)."""
        if not (self.auto_retry and self.wifi_only):
            return
        now = time.time()
        if now - job._net_checked < NETWORK_CHECK_INTERVAL:
            return
        job._net_checked = now
        flowing = job.downloaded > job._net_bytes >= 0
        job._net_bytes = job.downloaded
        net = self.network()
        if not net.online and flowing:
            # Data arrived since the last check, so the connection works: the
            # probe failed because the line is busy (desktop: a TCP test that a
            # busy torrent can make time out). A real loss stops the data, and the
            # next check without new data stops the download.
            return
        if not net.allows(True):
            job.stop_as = WAITING_NETWORK
            job.wait_reason = WAIT_WIFI_TEXT if net.online else WAIT_NETWORK_TEXT
            job.stop_requested = True

    def _base_opts(self, job):
        opts = {
            "outtmpl": os.path.join(self.work_dir, "%(title).120B [%(id)s].%(ext)s"),
            "noplaylist": True,
            "concurrent_fragment_downloads": self.fragments,
            "retries": 10,
            "fragment_retries": 10,
            # A piece that can't be fetched (e.g. the connection dropped) must stop the
            # download - keeping the partial file to resume - instead of being skipped,
            # which would "finish" a video with holes in it.
            "skip_unavailable_fragments": False,
            "socket_timeout": 20,       # a stuck connection gives up instead of hanging
            "extractor_retries": 3,
            "continuedl": True,
            "windowsfilenames": True,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "logger": _Logger(self, job),
            "progress_hooks": [lambda d: self._hook(job, d)],
        }
        if YOUTUBE_RE.search(job.url or ""):
            # 10 MB ranges avoid YouTube throttling. YouTube only (3.1.1): with them yt-dlp
            # breaks HLS byte-range videos (Pinterest: "Conflicting range ... start > end")
            opts["http_chunk_size"] = 10 * 1024 * 1024
        if not FFMPEG:
            opts["fixup"] = "never"
        if JS_RUNTIME:
            opts["js_runtimes"] = {"deno": {}, "node": {}}
            opts["remote_components"] = ["ejs:github"]
        return opts

    def _hook(self, job, d):
        self._check_network_while_downloading(job)
        if self._stopped(job):
            raise DownloadCancelled("cancelled by user")
        if d.get("status") != "downloading":
            return
        job.downloaded = d.get("downloaded_bytes") or 0
        job.total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        job.percent = job.downloaded * 100 / job.total if job.total else 0
        job.speed = d.get("speed")
        # yt-dlp's own ETA is unreliable for pieced (Turbo / streaming) downloads
        if job.total and job.speed:
            job.eta = max(0, job.total - job.downloaded) / job.speed
        else:
            job.eta = d.get("eta")
        self.on_update(job)

    def _process(self, job):
        job.status, job.started, job.error = WORKING, time.time(), None
        job.pause_reason = job.wait_reason = job.error_kind = None
        self.on_update(job)
        if self.auto_retry and not self._ready_to_start(job):
            job.finished = time.time()
            self.on_update(job)
            return
        try:
            if job.torrent:
                job.method = "torrent"
                self.on_update(job)
                job.filepath = self._download_torrent(job)
                job.status = DONE
                return
            base = self._base_opts(job)
            # Extract WITHOUT processing: an unprocessed result can be downloaded
            # later with any format (a processed one gets HTTP 403 from YouTube).
            # (3.1.1) links yt-dlp misreads, and "#vdl-item=N" = item N of a post
            post_url, item = vdl_photos.split_item(vdl_photos.fix_link(job.url))
            try:
                info, job._site_cookies = _read_post(base, post_url)
            except yt_dlp.utils.DownloadError as e:
                if not vdl_photos.NO_VIDEO_RE.search(str(e)):
                    raise
                # a post without a video (photo pin, photo post, photo tweet,
                # Reddit gallery): read it again, keeping what it has
                job.error = None
                info, job._site_cookies = _read_post(dict(base, ignore_no_formats_error=True), post_url)
            if item:
                picked = vdl_photos.pick_item(info, item)
                if picked is None:
                    raise RuntimeError(f"this post has no item {item}")
                info = vdl_photos.add_photo_format(picked)
            if self._stopped(job):
                raise DownloadCancelled("cancelled by user")
            job.title = info.get("title") or job.url
            job.extractor = info.get("extractor_key") or info.get("ie_key") or info.get("extractor")
            job.site = site_name(job.extractor, job.url)
            job.video_id = info.get("id")
            job.duration = info.get("duration")
            job.thumbnail = info.get("thumbnail") or _first_thumbnail(info)
            job.uploader = info.get("uploader") or info.get("channel")
            items = vdl_photos.item_links(info, post_url)         # (3.1.1) one card per item of a post
            if items:                                             # (not a playlist: no Playlists needed)
                for link in items:
                    self._add_job(link)
                job.status, job.error = SKIPPED, None
                job.title = f"{job.title} ({len(items)} items - added each)"
                return
            if info.get("_type") == "playlist" and not self.playlist:
                raise RuntimeError(PLAYLIST_OFF_MESSAGE)
            if info.get("_type") in ("playlist", "multi_video"):   # e.g. a site we didn't recognise
                for entry in list(info.get("entries") or []):
                    link = entry and (entry.get("webpage_url") or entry.get("url"))
                    if link:
                        self._add_job(link)
                job.status, job.error = SKIPPED, None
                job.title = f"{job.title} (playlist - added its videos)"
                return
            if vdl_photos.without_video(info):                  # a photo site's post, nothing in it
                raise RuntimeError("no video or photo found at this link")
            if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
                job.method = "live"
            if self.archive and not job.force and self._archive_has(info):
                job.status = SKIPPED
                return
            video_key = (info.get("extractor_key") or info.get("ie_key"), info.get("id"))
            with _ACTIVE_LOCK:
                if info.get("id") and video_key in _ACTIVE_VIDEOS:
                    job.status, job.note = SKIPPED, "Already downloading in another card"
                    return
                _ACTIVE_VIDEOS.add(video_key)
                job._active_video = video_key
            job.note = "Downloading with aria2c (16 connections)..." if job.external else "Starting download..."
            self.on_update(job)

            if vdl_photos.is_photo(info):                   # (3.1.1) the picture itself
                job.method = "photo"
                job.filepath = self._run_format(base, info, vdl_photos.PHOTO_FORMAT_ID, job=job)
            elif FFMPEG:
                job.filepath = self._download_with_ffmpeg(job, base, info)
            else:
                job.filepath = self._download_without_ffmpeg(job, base, info)
            if job.filepath and os.path.dirname(os.path.abspath(job.filepath)) == os.path.abspath(self.work_dir) \
                    and self.work_dir != self.output_dir:
                job.note = "Saving..."
                self.on_update(job)
                job.filepath = move_to_free_name(job.filepath, self.output_dir)

            if self.archive:
                self._archive_add(info)
            job.status = DONE
            if IS_ANDROID and job.filepath:
                _android_scan_file(job.filepath)
        except DownloadCancelled:
            job.status = self._stop_status(job)
            job.error = None
        except Exception as e:
            if os.environ.get("VDL_DEBUG"):
                traceback.print_exc()
            if self._stopped(job):
                job.status = self._stop_status(job)
                job.error = None
            else:
                job.error = job.error or str(e).replace("ERROR: ", "").strip() or type(e).__name__
                job.error = job.error.split("\n")[0][:800]
                self._failed(job, e)
        finally:
            job.finished = time.time()
            job.phase = ""
            self.on_update(job)

    # ----- download strategies
    def _run_format(self, base, info, fmt, outtmpl=None, extra=None, job=None):
        """Download one already-extracted video with the given format spec."""
        opts = dict(base, format=fmt)
        if outtmpl:
            opts["outtmpl"] = outtmpl
        opts.update(extra or {})
        original_info = info
        info = copy.deepcopy(info)
        turbo = False
        if self.turbo:
            apply_turbo(info)
            if any(f.get("_vdl_turbo") for f in info.get("formats") or []):
                opts["concurrent_fragment_downloads"] = min(self.fragments, TURBO_CONNECTIONS)
                turbo = True
        if (job is not None and self.use_aria2 and not YOUTUBE_RE.search(job.url)
                and not opts.get("postprocessors")):       # e.g. MP3 conversion needs yt-dlp
            path = self._download_file_with_aria2(job, opts, info)
            if path:
                return path
        if job is not None and job.method not in ("live", "android-merge", "photo"):
            job.method = "ytdlp-turbo" if turbo else "ytdlp"
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                _give_cookies(ydl, job)
                result = ydl.process_ie_result(info, download=True)
        except yt_dlp.utils.DownloadError as e:
            turbo_used = any(f.get("_vdl_turbo") for f in info.get("formats") or [])
            if not turbo_used or "403" not in str(e):
                raise
            # YouTube sometimes refuses parallel range requests: retry on one connection
            self._log("Turbo was refused by the site - retrying with a single connection")
            if job is not None:
                job.error = None
            return self._run_format_plain(base, original_info, fmt, outtmpl, extra, job=job)
        return _checked_result(result, verify=not FFMPEG and not opts.get("postprocessors"))

    def _run_format_plain(self, base, info, fmt, outtmpl=None, extra=None, job=None):
        """Same as _run_format, without Turbo or aria2 (used as a fallback)."""
        opts = dict(base, format=fmt)
        if outtmpl:
            opts["outtmpl"] = outtmpl
        opts.update(extra or {})
        with yt_dlp.YoutubeDL(opts) as ydl:
            _give_cookies(ydl, job)
            result = ydl.process_ie_result(copy.deepcopy(info), download=True)
        return _checked_result(result, verify=not FFMPEG and not opts.get("postprocessors"))

    # ----- "already downloaded" list
    @property
    def archive_path(self):
        # On Android it lives in the app's private storage: files an earlier
        # install left in Download/ can't be written after a reinstall.
        folder = self.state_dir if IS_ANDROID else self.output_dir
        return os.path.join(folder, ".downloaded.txt")

    def _archive_has(self, info):
        try:
            with yt_dlp.YoutubeDL({"download_archive": self.archive_path, "quiet": True}) as ydl:
                return ydl.in_download_archive(info)
        except Exception:          # never let the list break a download
            return False

    def _archive_add(self, info):
        try:
            os.makedirs(os.path.dirname(self.archive_path), exist_ok=True)
            with yt_dlp.YoutubeDL({"download_archive": self.archive_path, "quiet": True}) as ydl:
                ydl.record_download_archive(info)
        except Exception as e:
            self._log(f"Could not update the downloaded-videos list: {e}")

    def _get_aria2(self):
        with self._aria2_lock:
            if self._aria2 is None:
                if SHARE_ARIA2:
                    # One aria2 for the whole app session, started when the app opens
                    self._aria2 = shared_aria2(self.output_dir, self.state_dir)
                else:
                    self._aria2 = _new_aria2(self.output_dir, self.state_dir)
            return self._aria2

    def _download_torrent(self, job):
        """Download a magnet link or .torrent through aria2, with live progress."""
        for attempt in range(5):
            options = {}
            if attempt:
                # A name can be taken even when no file is visible (e.g. left by an
                # earlier install on Android): use a numbered folder instead.
                name = job.title if not job.title.lower().startswith("magnet:") else "torrent"
                name = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" ._")[:80] or "torrent"
                options["dir"] = os.path.join(self.output_dir, f"{name} ({attempt})")
            try:
                return self._torrent_attempt(job, options)
            except RuntimeError as e:
                if "File exists" not in str(e) and "EEXIST" not in str(e):
                    raise
                self._log(f"[{job.idx}] name already taken, saving in a numbered folder")
        raise RuntimeError("could not find a free name to save the torrent")

    def _download_file_with_aria2(self, job, opts, info):
        """
        IDM-style: download a single-file format with 16 parallel connections
        through aria2, with live progress. Returns the file path, or None when
        this format is not a plain HTTP file (streams/merges stay with yt-dlp).
        """
        try:
            aria2 = self._get_aria2()
        except Exception:
            return None                                   # no aria2 here: use yt-dlp
        plain = {k: v for k, v in opts.items()
                 if k not in ("external_downloader", "external_downloader_args")}
        with yt_dlp.YoutubeDL(plain) as ydl:
            _give_cookies(ydl, job)                       # (so the Cookie header below has them)
            res = ydl.process_ie_result(copy.deepcopy(info), download=False)
            if not res or res.get("requested_formats") or res.get("fragments"):
                return None
            if (res.get("protocol") or determine_protocol(res)) not in ("http", "https"):
                return None
            filename = ydl.prepare_filename(res)
            headers = [f"{k}: {v}" for k, v in (res.get("http_headers") or {}).items()
                       if k.lower() != "cookie"]
            try:
                cookie = ydl.cookiejar.get_cookie_header(res["url"])
                if cookie:
                    headers.append(f"Cookie: {cookie}")
            except Exception:
                pass
        folder = os.path.dirname(filename) or "."
        os.makedirs(folder, exist_ok=True)
        stem, ext = os.path.splitext(os.path.basename(filename))
        job.external = False
        if job.method != "live":
            job.method = "aria2-file"
        job.note = "Starting download (16 connections)..."
        self.on_update(job)
        for n in range(20):
            out = f"{stem}{ext}" if n == 0 else f"{stem} ({n}){ext}"
            if n and os.path.exists(os.path.join(folder, out)):
                continue
            gid = aria2.add(res["url"], {
                "dir": folder, "out": out, "header": headers, "split": "16",
                "max-connection-per-server": "16", "min-split-size": "1M",
                # resume only aria2's own partial file (it has a .aria2 control file)
                "continue": "true" if os.path.exists(os.path.join(folder, out + ".aria2")) else "false",
                "auto-file-renaming": "true", "allow-overwrite": "false"})
            try:
                status = self._aria2_wait(job, aria2, gid)
            except RuntimeError as e:
                if "File exists" in str(e):
                    continue                 # name taken (e.g. left by an earlier install)
                if _aria2_keeps_partial(e) and os.path.exists(os.path.join(folder, out + ".aria2")):
                    # (v3.0 Phase 3) a network or server problem: keep aria2's part, so
                    # the next try continues from it ("continue" above) - not from zero
                    self._log(f"[{job.idx}] 16-connection download interrupted ({e}); "
                              f"keeping {human_size(e.completed)} to continue")
                    raise RuntimeError(f"download interrupted ({e}) - it continues from "
                                       f"{human_size(e.completed)} next time") from e
                # Anything else: let the normal downloader try instead of failing.
                # aria2 writes under the final name: remove its partial file first, or
                # the normal downloader takes it as "already downloaded" (2.9.0 issue B3).
                if _discard_aria2_partial(os.path.join(folder, out)):
                    self._log(f"[{job.idx}] removed the unfinished 16-connection part; starting again")
                self._log(f"[{job.idx}] 16-connection download failed ({e}); using the normal downloader")
                job.downloaded = job.total = 0
                job.note = "Retrying with the normal downloader..."
                self.on_update(job)
                return None
            return _aria2_result_path(status, folder, out)
        return None

    def _aria2_wait(self, job, aria2, gid, torrent=False):
        """Follow an aria2 download until it finishes, updating the job's progress."""
        status = {}
        while True:
            self._check_network_while_downloading(job)
            if self._stopped(job):
                aria2.remove(gid)
                raise DownloadCancelled("cancelled by user")
            status = aria2.status(gid)
            state = status.get("status")
            if state == "complete":
                followed = status.get("followedBy") or []
                if followed:              # magnet metadata done -> the real download
                    gid = followed[0]
                    continue
                break
            if state in ("error", "removed"):
                what = "torrent" if torrent else "download"
                msg = status.get("errorMessage") or f"{what} failed ({state})"
                if status.get("errorCode") == "16":     # aria2: could not create the file
                    msg += " (File exists)"
                raise Aria2Error(msg, code=status.get("errorCode"),
                                 completed=int(status.get("completedLength") or 0))
            name = vdl_torrent.torrent_name(status) if torrent else None
            if name:
                job.title = name
            job.total = int(status.get("totalLength") or 0)
            job.downloaded = int(status.get("completedLength") or 0)
            job.speed = int(status.get("downloadSpeed") or 0)
            job.peers = int(status.get("connections") or 0)
            job.percent = job.downloaded * 100 / job.total if job.total else 0
            job.eta = (job.total - job.downloaded) / job.speed if job.speed and job.total else None
            if not job.downloaded and torrent:
                job.note = (f"Connecting to peers ({job.peers})..." if name
                            else "Getting torrent info from peers...")
            self.on_update(job)
            time.sleep(1)
        return status

    def _torrent_attempt(self, job, options):
        aria2 = self._get_aria2()
        gid = aria2.add(job.url, options)
        job.note = "Getting torrent info from peers..."
        self.on_update(job)
        status = self._aria2_wait(job, aria2, gid, torrent=True)
        job.title = vdl_torrent.torrent_name(status) or job.title
        path = vdl_torrent.output_path(status)
        if IS_ANDROID:
            for f in status.get("files") or []:
                if f.get("path"):
                    _android_scan_file(f["path"])
        return path

    def _download_with_ffmpeg(self, job, base, info):
        extra = {}
        quality = job.quality or self.quality
        if quality == "audio":
            extra["postprocessors"] = [{"key": "FFmpegExtractAudio",
                                        "preferredcodec": "mp3", "preferredquality": "192"}]
        else:
            extra["merge_output_format"] = "mp4"
            limit = QUALITIES[quality][1]
            if isinstance(limit, int):
                # "res" = the SHORTER side, so a portrait 720x1280 Short counts as 720p
                extra["format_sort"] = [f"res:{limit}"]
        return self._run_format(base, info, DESKTOP_FORMATS[quality], extra=extra, job=job)

    def _download_without_ffmpeg(self, job, base, info):
        formats = info.get("formats") or [info]
        for f in formats:                      # unprocessed results may lack these fields
            if f.get("url"):
                f.setdefault("protocol", determine_protocol(f))
                f.setdefault("ext", determine_ext(f["url"]))
        make_format_ids_unique(formats)
        plan = choose_formats(formats, job.quality or self.quality, can_mux=IS_ANDROID)

        if plan[0] == "mux":
            _, video_id, audio_id = plan
            part_tmpl = os.path.join(self.work_dir, "%(title).120B [%(id)s].part-%(format_id)s.%(ext)s")
            if job.method != "live":
                job.method = "android-merge"
            job.phase = "video"
            vpath = self._run_format(base, info, video_id, part_tmpl, job=job)
            job.phase = "audio"
            apath = self._run_format(base, info, audio_id, part_tmpl, job=job)
            if not vpath or not apath:
                raise RuntimeError("the video or audio part was not downloaded")
            job.phase, job.status = "", MERGING
            self.on_update(job)
            name = os.path.basename(re.sub(r"\.part-[^.]+\.mp4$", ".mp4", vpath))
            # Merge in private storage; only the finished file goes to Download/
            final = merge_to_free_name(vpath, apath, os.path.join(self.work_dir, name))
            for p in (vpath, apath):
                try:
                    os.remove(p)
                except OSError:
                    pass
            return final

        try:
            return self._run_format(base, info, plan[1], job=job)
        except yt_dlp.utils.DownloadError as e:
            if "format is not available" not in str(e):
                raise
            job.error = ("this site only offers separate video and audio streams - "
                         + ("no H.264 + AAC pair was found to merge on Android"
                            if IS_ANDROID else "install ffmpeg to download it"))
            raise


def _read_post(opts, url):
    """Read a link without processing it (an unprocessed result can be downloaded
    later with any format - a processed one gets HTTP 403 from YouTube), following
    redirects to the real page. Returns (info, the cookies the site set: TikTok
    refuses the file without them). (3.1.1) A post of a photo site without a
    video gets its picture(s) as formats - for X and Reddit galleries they are
    read from the post itself."""
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False, process=False)
        for _ in range(5):
            if info and info.get("_type") in ("url", "url_transparent"):
                info = ydl.extract_info(info["url"], download=False, process=False,
                                        ie_key=info.get("ie_key"))
        if not info:
            raise RuntimeError("no video found at this link")
        if vdl_photos.without_video(info):
            info = vdl_photos.add_photo_format(_post_pictures(ydl, info))
        return info, list(ydl.cookiejar)


def _post_pictures(ydl, info):
    """X photo tweets and Reddit galleries: yt-dlp keeps their pictures out of
    its result, so they are read from the post data with yt-dlp's own reader."""
    site = info.get("extractor_key")
    try:
        if site == "Twitter":
            status = ydl.get_info_extractor("Twitter")._extract_status(str(info.get("id")))
            return vdl_photos.with_x_photos(info, status)
        if site == "Reddit":
            ie = ydl.get_info_extractor("Reddit")
            data = ie._download_json(f"https://www.reddit.com/comments/{info.get('id')}/.json",
                                     info.get("id"), note="Reading the gallery")
            post = data[0]["data"]["children"][0]["data"]
            return vdl_photos.with_pictures(info, vdl_photos.reddit_gallery(post))
    except Exception as e:
        print("VDL: could not read the post's pictures:", str(e).splitlines()[0][:200] if str(e) else e)
    return info


def _give_cookies(ydl, job):
    """A new yt-dlp session gets the cookies the site set while VDL read the
    video (job._site_cookies) - some sites (TikTok) refuse the file without them."""
    for cookie in getattr(job, "_site_cookies", None) or ():
        try:
            ydl.cookiejar.set_cookie(cookie)
        except Exception:
            pass


def _checked_result(result, verify=True):
    """
    Path of the file yt-dlp produced, after checking it is complete: when the
    exact size is known, a shorter file is deleted and reported as a temporary
    error (so it is downloaded again) - never saved as finished.
    """
    downloads = result.get("requested_downloads") or [result]
    for d in downloads:
        # aria2's control file next to it: an unfinished 16-connection part (2.9.0 issue B3)
        path = d.get("filepath")
        if path and _discard_aria2_partial(path):
            raise RuntimeError("incomplete download - downloading it again")
    # (only files saved exactly as downloaded: ffmpeg conversions change the size)
    for d in downloads if verify else ():
        expected = d.get("filesize")
        path = d.get("filepath")
        if expected and path and os.path.exists(path) and not d.get("requested_formats"):
            actual = os.path.getsize(path)
            if _too_short(actual, expected):
                _remove_quietly(path)
                raise RuntimeError(f"incomplete download ({human_size(actual)} of "
                                   f"{human_size(expected)}) - downloading it again")
    return downloads[-1].get("filepath") or result.get("filepath")


def _first_thumbnail(info):
    thumbs = [t for t in (info.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
    return thumbs[-1]["url"] if thumbs else None


def classify_file(path, torrent=False):
    """(kind, category) of a finished download, from its file name."""
    if torrent:
        return "torrent", "Torrents"
    ext = os.path.splitext(path or "")[1].lstrip(".").lower()
    if ext in VIDEO_EXTS:
        return "video", "Video"
    if ext in AUDIO_EXTS:
        return "audio", "Audio"
    if ext in PHOTO_EXTS:
        return "photo", "Photos"
    return "file", "Files"


class Aria2Error(RuntimeError):
    """An aria2 download that ended in error: aria2's error code and the bytes it had."""
    def __init__(self, message, code=None, completed=0):
        super().__init__(message)
        self.code = str(code) if code is not None else None
        self.completed = completed


# aria2 error codes after which its partial file is kept for the next try: timeout,
# too slow, network problem, name not resolved, server busy (e.g. 503). Code 8
# (the server refused to resume - 2.9.0 issue B3) and the rest start again.
ARIA2_TEMPORARY_ERRORS = {"2", "5", "6", "19", "29"}

# aria2 1.37 reports a lost connection (network gone, server unreachable or refusing)
# as error 1, "unknown error"; its message, aria2's last error, says what happened.
# Only these error-1 messages keep the partial; any other error 1 starts again.
_ARIA2_CONNECTION_LOST = re.compile(
    r"no uri available|failed to establish connection|failed to connect to the host"
    r"|connection (?:refused|reset|timed out)|network is unreachable|host is unreachable",
    re.IGNORECASE)


def _aria2_keeps_partial(error):
    """True when an aria2 error should keep its partial file to resume later."""
    if not isinstance(error, Aria2Error) or error.completed <= 0:
        return False
    if error.code in ARIA2_TEMPORARY_ERRORS:
        return True
    return error.code == "1" and bool(_ARIA2_CONNECTION_LOST.search(str(error)))


def _too_short(actual, expected):
    """True when a file is clearly shorter than its known size (1 % tolerance)."""
    return bool(expected) and actual < expected * 0.99


def _discard_aria2_partial(path):
    """
    Remove an unfinished aria2 download (the file plus its .aria2 control file).
    Only files that have aria2's control file are touched. True if removed.
    """
    if not path or not os.path.exists(path + ".aria2"):
        return False
    _remove_quietly(path)
    _remove_quietly(path + ".aria2")
    return True


def _aria2_result_path(status, folder, out):
    """
    The file of a finished aria2 download, after checking it is complete: a file
    shorter than the size the server announced is removed and reported as a
    temporary error (so it is downloaded again) - never saved as finished.
    """
    files = status.get("files") or []
    path = (files[0].get("path") if files else None) or os.path.join(folder, out)
    expected = int(status.get("totalLength") or 0)
    actual = os.path.getsize(path) if os.path.exists(path) else 0
    if _too_short(actual, expected):
        _remove_quietly(path)
        _remove_quietly(path + ".aria2")
        raise RuntimeError(f"incomplete download ({human_size(actual)} of "
                           f"{human_size(expected)}) - downloading it again")
    return path


def _remove_quietly(path):
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def check_free_space(folder, needed, margin=50 * 1024 * 1024):
    """Raise a clear error if `folder` cannot hold `needed` more bytes."""
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return
    if free < needed + margin:
        raise RuntimeError(f"not enough storage: need {human_size(needed)}, "
                           f"only {human_size(free)} free")


def move_to_free_name(src, folder):
    """Move a finished file into `folder`, as "name (1).ext" etc. if the name is taken."""
    os.makedirs(folder, exist_ok=True)
    check_free_space(folder, os.path.getsize(src))   # moving across storage = a full copy
    base, ext = os.path.splitext(os.path.basename(src))
    for n in range(20):
        target = os.path.join(folder, f"{base}{ext}" if n == 0 else f"{base} ({n}){ext}")
        if os.path.exists(target):
            continue
        try:
            return shutil.move(src, target)      # copies when crossing filesystems
        except OSError as e:
            if os.path.exists(src):
                _remove_quietly(target)           # never leave a half-copied file behind
            if e.errno in (errno.EEXIST, errno.EACCES, errno.EPERM):
                continue                          # name blocked (e.g. by an earlier install)
            raise
    raise RuntimeError("could not find a free file name to save the video")


_MERGE_LOCK = threading.Lock()     # Android's MediaMuxer: one merge at a time


def merge_to_free_name(video_path, audio_path, final, mux=None):
    """
    Merge into `final`, or "name (1).mp4", "name (2).mp4"... if that name is
    taken. On Android a name can be taken even when no file is visible (e.g. a
    file left by an earlier install), so creation errors also try the next name.
    """
    if mux is None:
        from android_muxer import mux
    base, ext = os.path.splitext(final)
    for n in range(20):
        target = final if n == 0 else f"{base} ({n}){ext}"
        if os.path.exists(target):
            continue
        try:
            with _MERGE_LOCK:
                mux(video_path, audio_path, target)
            return target
        except Exception as e:
            _remove_quietly(target)               # no broken half-merged video
            if "EEXIST" in str(e) or "File exists" in str(e) or "EACCES" in str(e):
                continue
            raise
    raise RuntimeError("could not find a free file name to save the video")


def prune_old_files(folder, max_age_days=3):
    """Delete leftovers (parts of failed/cancelled downloads) older than max_age_days."""
    cutoff = time.time() - max_age_days * 86400
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                os.remove(entry.path)
                removed += 1
        except OSError:
            pass
    return removed


def make_format_ids_unique(formats):
    """
    Videos with several audio languages (e.g. an original track plus YouTube
    auto-dubs) list the same format_id more than once. yt-dlp renames those
    while processing, so an id like "140" would no longer exist. Give the
    duplicates unique ids ourselves ("140-0", "140-1") so they can be selected.
    (3.1.1) yt-dlp also replaces spaces and selector characters in ids with "_"
    (Pinterest: "...-Alternate Audio"); do the same so the id we ask for exists.
    """
    for f in formats:
        if f.get("format_id"):
            f["format_id"] = re.sub(r"[\s,/+\[\]()]", "_", str(f["format_id"]))
    counts = {}
    for f in formats:
        counts[f.get("format_id")] = counts.get(f.get("format_id"), 0) + 1
    seen = {}
    for f in formats:
        fid = f.get("format_id")
        if counts.get(fid, 0) > 1:
            f["format_id"] = f"{fid}-{seen.get(fid, 0)}"
            seen[fid] = seen.get(fid, 0) + 1
    return formats


def choose_formats(formats, quality, can_mux):
    """
    Pick what to download when ffmpeg is NOT available.

    Returns ("mux", video_format_id, audio_format_id) when an H.264 MP4 video
    stream + AAC M4A audio stream can be merged natively (Android), or
    ("single", format_spec) for one file that already contains everything.
    """
    direct = ("https", "http")

    def height(f):
        # Resolution class = the shorter side, so portrait 720x1280 counts as 720p
        sides = [v for v in (f.get("width"), f.get("height")) if v]
        return min(sides) if sides else 0

    def bitrate(f):
        return f.get("tbr") or f.get("abr") or f.get("vbr") or 0

    def audio_rank(f):
        # Original language first (YouTube marks it with a high
        # language_preference; auto-dubbed tracks are negative), then quality.
        pref = f.get("language_preference")
        return (pref if pref is not None else 0, bitrate(f))

    audio = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    m4a = [f for f in audio if f.get("ext") == "m4a" and f.get("protocol") in direct
           and "-drc" not in str(f.get("format_id"))]

    if quality == "audio":
        best = max(m4a or audio, key=audio_rank, default=None)
        return ("single", best["format_id"] if best else "bestaudio/best")

    limit = QUALITIES[quality][1] or 100000
    progressive = [f for f in formats if f.get("vcodec") not in (None, "none")
                   and f.get("acodec") not in (None, "none") and height(f) <= limit
                   and f.get("protocol") in direct]
    avc = [f for f in formats if f.get("acodec") == "none" and f.get("ext") == "mp4"
           and str(f.get("vcodec", "")).startswith("avc1") and height(f) <= limit
           and f.get("protocol") in direct]
    best_prog = max(progressive, key=lambda f: (height(f), bitrate(f)), default=None)
    best_avc = max(avc, key=lambda f: (height(f), bitrate(f)), default=None)
    best_m4a = max(m4a, key=audio_rank, default=None)

    if can_mux and best_avc and best_m4a and height(best_avc) > height(best_prog or {}):
        return ("mux", best_avc["format_id"], best_m4a["format_id"])
    if best_prog:
        return ("single", best_prog["format_id"])
    # (3.1.1) Only separate HLS video + audio (Pinterest video pins): yt-dlp joins each
    # stream's pieces into one MP4, which Android merges like the pair above. Only when
    # no stream may already hold both (acodec unknown counts as "may").
    hls = ("m3u8", "m3u8_native")
    videos = [f for f in formats if f.get("vcodec") not in (None, "none")]
    if can_mux and videos and all(f.get("acodec") == "none" for f in videos):
        hls_avc = [f for f in videos if str(f.get("vcodec")).startswith("avc1")
                   and f.get("protocol") in hls and height(f) <= limit]
        hls_audio = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"
                     and f.get("protocol") in hls and f.get("ext") in ("mp4", "m4a")]
        if hls_avc and hls_audio:
            return ("mux", max(hls_avc, key=lambda f: (height(f), bitrate(f)))["format_id"],
                    max(hls_audio, key=audio_rank)["format_id"])
    h = QUALITIES[quality][1]
    return ("single", f"best[height<={h}]/best" if h else "best")


def _new_aria2(output_dir, state_dir):
    binary, reason = vdl_torrent.find_aria2()
    if not binary:
        raise RuntimeError(reason)
    try:
        import certifi
        ca_file = certifi.where()
    except ImportError:
        ca_file = None
    aria2 = vdl_torrent.Aria2(binary, output_dir, state_dir, ca_file)
    aria2.start()
    return aria2


_SHARED_ARIA2 = None
_SHARED_ARIA2_LOCK = threading.Lock()


def shared_aria2(output_dir, state_dir):
    """
    A single aria2 kept running for the app session (Android and the desktop
    app). It keeps its DHT routing table and peers warm between batches, and on
    Android starting a process while downloads are busy can hang, so it is
    started once - ideally from prestart_aria2() when the app opens.
    """
    global _SHARED_ARIA2
    with _SHARED_ARIA2_LOCK:
        a = _SHARED_ARIA2
        if a is None or a.proc is None or a.proc.poll() is not None or a.download_dir != output_dir:
            _SHARED_ARIA2 = a = _new_aria2(output_dir, state_dir)
        return a


def stop_shared_aria2():
    """Stop the session's shared aria2 (desktop app closing). Never raises."""
    global _SHARED_ARIA2
    with _SHARED_ARIA2_LOCK:
        a, _SHARED_ARIA2 = _SHARED_ARIA2, None
    if a is not None:
        try:
            a.stop()
        except Exception as e:
            print("VDL: could not stop aria2:", e)


def prestart_aria2(output_dir, state_dir):
    """Start the shared aria2 in the background at app start. Never raises."""
    def run():
        try:
            if vdl_torrent.find_aria2()[0]:
                shared_aria2(output_dir, state_dir)
        except Exception as e:
            print("VDL: aria2 prestart failed:", e)
        finally:
            if IS_ANDROID:
                try:
                    from jnius import detach
                    detach()
                except Exception:
                    pass
    threading.Thread(target=run, daemon=True).start()


def _android_scan_file(path):
    """Make a finished download show up in the Gallery / Files apps."""
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        scanner = autoclass("android.media.MediaScannerConnection")
        scanner.scanFile(activity, [path], None, None)
    except Exception:
        pass
