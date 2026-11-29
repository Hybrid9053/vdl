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
import shutil
import sys
import threading
import time
import traceback

import yt_dlp
from yt_dlp.utils import DownloadCancelled, determine_ext, determine_protocol

__version__ = "2.0.1"
AUTHOR = "Ibrahim Abdalla Sharif"
GITHUB_URL = "https://github.com/Hybrid9053"
LINKEDIN_URL = "https://www.linkedin.com/in/ibrahimabdallasharif/"
REPO_URL = "https://github.com/Hybrid9053/vdl"
UPDATE_API = "https://api.github.com/repos/Hybrid9053/vdl/releases/latest"

IS_ANDROID = hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ
FFMPEG = None if IS_ANDROID or os.environ.get("VDL_NO_FFMPEG") else shutil.which("ffmpeg")
ARIA2 = None if IS_ANDROID else shutil.which("aria2c")
JS_RUNTIME = None if IS_ANDROID else (shutil.which("deno") or shutil.which("node"))

URL_RE = re.compile(r"https?://[^\s<>\"']+")
YOUTUBE_RE = re.compile(r"(youtube\.com|youtu\.be)", re.I)
PLAYLIST_HINT_RE = re.compile(r"([?&]list=|/playlist|/channel/|/@|/c/|/user/|/sets/|/album)", re.I)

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
    "1080": "bestvideo*[height<=1080]+bestaudio/best[height<=1080]/best",
    "720": "bestvideo*[height<=720]+bestaudio/best[height<=720]/best",
    "480": "bestvideo*[height<=480]+bestaudio/best[height<=480]/best",
    "audio": "bestaudio/best",
}

# Job states
QUEUED, WORKING, MERGING, DONE, FAILED, SKIPPED, CANCELLED = (
    "queued", "downloading", "merging", "done", "failed", "skipped", "cancelled")


# --------------------------------------------------------------------------- helpers
def extract_urls(text):
    """Return every http(s) link found in text, in order, without duplicates."""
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


def human_time(s):
    if s is None:
        return "?"
    s = int(s)
    if s >= 3600:
        return f"{s // 3600}h{s % 3600 // 60:02d}m"
    if s >= 60:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s}s"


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
def version_tuple(version):
    """'v2.10.1' -> (2, 10, 1); used to compare release versions."""
    return tuple(int(n) for n in re.findall(r"\d+", version or "")[:3])


def check_for_update(timeout=6, current=None):
    """
    Ask GitHub for the latest VDL release. Returns a dict
    {"version", "page_url", "apk_url"} when it is newer than this copy,
    otherwise None (also when offline). Only api.github.com is contacted.
    """
    import json
    import ssl
    import urllib.request
    current = current or __version__
    try:
        context = None
        try:
            import certifi
            context = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            pass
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
    apk = next((a.get("browser_download_url") for a in data.get("assets") or []
                if str(a.get("name", "")).endswith(".apk")), None)
    return {"version": tag.lstrip("vV"),
            "page_url": data.get("html_url") or f"{REPO_URL}/releases/latest",
            "apk_url": apk}


# --------------------------------------------------------------------------- job
class Job:
    """State of one video. Read by the UI; written only by the worker thread."""

    def __init__(self, idx, url):
        self.idx = idx
        self.url = url
        self.title = url
        self.status = QUEUED
        self.phase = ""          # "video" / "audio" when downloading in two parts
        self.note = "Getting video info..."
        self.external = False    # True when aria2c downloads it (no live progress)
        self.percent = 0.0
        self.downloaded = 0
        self.total = 0
        self.speed = None
        self.eta = None
        self.filepath = None
        self.error = None
        self.started = None
        self.finished = None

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
            return (f"{phase}{self.percent:.0f}%  {human_size(self.downloaded)} / {human_size(self.total)}"
                    f"  -  {human_size(self.speed)}/s  -  ETA {human_time(self.eta)}")
        if self.status == MERGING:
            return "Merging video and audio..."
        if self.status == DONE:
            size = human_size(os.path.getsize(self.filepath)) if self.filepath and os.path.exists(self.filepath) else ""
            return f"Done in {human_time(self.elapsed)}  {size}".strip()
        if self.status == SKIPPED:
            return "Already downloaded - skipped"
        if self.status == CANCELLED:
            return "Cancelled"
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


# --------------------------------------------------------------------------- manager
class DownloadManager:
    """
    Downloads many links in parallel.

    on_update(job)  - called (from worker threads) whenever a job changes
    on_log(text)    - called with informational messages
    on_finish(jobs) - called once when everything is finished
    """

    def __init__(self, output_dir, quality="best", jobs=3, fragments=8, playlist=False,
                 use_aria2=True, on_update=None, on_log=None, on_finish=None, archive=True):
        if quality not in QUALITIES:
            raise ValueError(f"unknown quality {quality!r}")
        self.output_dir = os.path.abspath(os.path.expanduser(output_dir))
        self.quality = quality
        self.jobs = max(1, int(jobs))
        self.fragments = max(1, int(fragments))
        self.playlist = playlist
        self.use_aria2 = use_aria2
        self.archive = archive
        self.on_update = on_update or (lambda job: None)
        self.on_log = on_log or (lambda msg: None)
        self.on_finish = on_finish or (lambda jobs: None)
        self.all_jobs = []
        self._queue = queue.Queue()
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    # ----- public API
    def start(self, urls):
        """Start in the background and return immediately (for GUIs)."""
        t = threading.Thread(target=self.run, args=(urls,), daemon=True)
        t.start()
        return t

    def run(self, urls):
        """Download everything and block until finished. Returns the list of jobs."""
        os.makedirs(self.output_dir, exist_ok=True)
        workers = [threading.Thread(target=self._worker, daemon=True) for _ in range(self.jobs)]
        for w in workers:
            w.start()
        for url in urls:
            if self._cancel.is_set():
                break
            if PLAYLIST_HINT_RE.search(url):
                for entry in self._expand_playlist(url):
                    self._add_job(entry)
            else:
                self._add_job(url)
        for _ in workers:
            self._queue.put(None)
        for w in workers:
            w.join()
        self.on_finish(self.all_jobs)
        return self.all_jobs

    def cancel(self):
        self._cancel.set()
        self._log("Cancelling... (partial files are kept and resumed next time)")

    @property
    def cancelled(self):
        return self._cancel.is_set()

    # ----- internals
    def _log(self, msg):
        self.on_log(msg)

    def _add_job(self, url):
        with self._lock:
            job = Job(len(self.all_jobs) + 1, url)
            self.all_jobs.append(job)
        self.on_update(job)
        self._queue.put(job)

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
                job = self._queue.get()
                if job is None:
                    return
                if self._cancel.is_set():
                    job.status = CANCELLED
                    self.on_update(job)
                    continue
                self._process(job)
        finally:
            if IS_ANDROID:  # threads that used pyjnius must detach before exiting
                try:
                    from jnius import detach
                    detach()
                except Exception:
                    pass

    def _base_opts(self, job):
        opts = {
            "outtmpl": os.path.join(self.output_dir, "%(title).120B [%(id)s].%(ext)s"),
            "noplaylist": True,
            "concurrent_fragment_downloads": self.fragments,
            "http_chunk_size": 10 * 1024 * 1024,   # 10 MB ranges avoid YouTube throttling
            "retries": 10,
            "fragment_retries": 10,
            "continuedl": True,
            "windowsfilenames": True,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "logger": _Logger(self, job),
            "progress_hooks": [lambda d: self._hook(job, d)],
        }
        if not FFMPEG:
            opts["fixup"] = "never"
        if JS_RUNTIME:
            opts["js_runtimes"] = {"deno": {}, "node": {}}
            opts["remote_components"] = ["ejs:github"]
        if self.use_aria2 and ARIA2 and not YOUTUBE_RE.search(job.url):
            job.external = True
            opts["external_downloader"] = {"default": "aria2c", "m3u8": "native", "dash": "native"}
            opts["external_downloader_args"] = {"aria2c": [
                "-x16", "-s16", "-k1M", "--summary-interval=0", "--console-log-level=error",
                "--file-allocation=none", "--quiet=true"]}
        return opts

    def _hook(self, job, d):
        if self._cancel.is_set():
            raise DownloadCancelled("cancelled by user")
        if d.get("status") != "downloading":
            return
        job.downloaded = d.get("downloaded_bytes") or 0
        job.total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        job.percent = job.downloaded * 100 / job.total if job.total else 0
        job.speed = d.get("speed")
        job.eta = d.get("eta")
        self.on_update(job)

    def _process(self, job):
        job.status, job.started = WORKING, time.time()
        self.on_update(job)
        try:
            base = self._base_opts(job)
            # Extract WITHOUT processing: an unprocessed result can be downloaded
            # later with any format (a processed one gets HTTP 403 from YouTube).
            with yt_dlp.YoutubeDL(base) as ydl:
                info = ydl.extract_info(job.url, download=False, process=False)
                for _ in range(5):                       # follow redirects to the real video
                    if info and info.get("_type") in ("url", "url_transparent"):
                        info = ydl.extract_info(info["url"], download=False, process=False,
                                                ie_key=info.get("ie_key"))
                if not info:
                    raise RuntimeError(job.error or "no video found at this link")
            job.title = info.get("title") or job.url
            if info.get("_type") in ("playlist", "multi_video"):   # e.g. a site we didn't recognise
                for entry in list(info.get("entries") or []):
                    link = entry and (entry.get("webpage_url") or entry.get("url"))
                    if link:
                        self._add_job(link)
                job.status, job.error = SKIPPED, None
                job.title = f"{job.title} (playlist - added its videos)"
                return
            archive = os.path.join(self.output_dir, ".downloaded.txt")
            if self.archive:
                with yt_dlp.YoutubeDL({"download_archive": archive, "quiet": True}) as ydl:
                    if ydl.in_download_archive(info):
                        job.status = SKIPPED
                        return
            job.note = "Downloading with aria2c (16 connections)..." if job.external else "Starting download..."
            self.on_update(job)

            if FFMPEG:
                job.filepath = self._download_with_ffmpeg(job, base, info)
            else:
                job.filepath = self._download_without_ffmpeg(job, base, info)

            if self.archive:
                with yt_dlp.YoutubeDL({"download_archive": archive, "quiet": True}) as ydl:
                    ydl.record_download_archive(info)
            job.status = DONE
            if IS_ANDROID and job.filepath:
                _android_scan_file(job.filepath)
        except DownloadCancelled:
            job.status = CANCELLED
        except Exception as e:
            if os.environ.get("VDL_DEBUG"):
                traceback.print_exc()
            if self._cancel.is_set():
                job.status = CANCELLED
            else:
                job.status = FAILED
                job.error = job.error or str(e).replace("ERROR: ", "").strip() or type(e).__name__
                job.error = job.error.split("\n")[0][:300]
        finally:
            job.finished = time.time()
            job.phase = ""
            self.on_update(job)

    # ----- download strategies
    def _run_format(self, base, info, fmt, outtmpl=None, extra=None):
        """Download one already-extracted video with the given format spec."""
        opts = dict(base, format=fmt)
        if outtmpl:
            opts["outtmpl"] = outtmpl
        opts.update(extra or {})
        with yt_dlp.YoutubeDL(opts) as ydl:
            result = ydl.process_ie_result(copy.deepcopy(info), download=True)
        downloads = result.get("requested_downloads") or [{}]
        return downloads[-1].get("filepath") or result.get("filepath")

    def _download_with_ffmpeg(self, job, base, info):
        extra = {}
        if self.quality == "audio":
            extra["postprocessors"] = [{"key": "FFmpegExtractAudio",
                                        "preferredcodec": "mp3", "preferredquality": "192"}]
        else:
            extra["merge_output_format"] = "mp4"
        return self._run_format(base, info, DESKTOP_FORMATS[self.quality], extra=extra)

    def _download_without_ffmpeg(self, job, base, info):
        formats = info.get("formats") or [info]
        for f in formats:                      # unprocessed results may lack these fields
            if f.get("url"):
                f.setdefault("protocol", determine_protocol(f))
                f.setdefault("ext", determine_ext(f["url"]))
        make_format_ids_unique(formats)
        plan = choose_formats(formats, self.quality, can_mux=IS_ANDROID)

        if plan[0] == "mux":
            _, video_id, audio_id = plan
            part_tmpl = os.path.join(self.output_dir, "%(title).120B [%(id)s].part-%(format_id)s.%(ext)s")
            job.phase = "video"
            vpath = self._run_format(base, info, video_id, part_tmpl)
            job.phase = "audio"
            apath = self._run_format(base, info, audio_id, part_tmpl)
            job.phase, job.status = "", MERGING
            self.on_update(job)
            final = re.sub(r"\.part-[^.]+\.mp4$", ".mp4", vpath)
            from android_muxer import mux
            mux(vpath, apath, final)
            for p in (vpath, apath):
                try:
                    os.remove(p)
                except OSError:
                    pass
            return final

        try:
            return self._run_format(base, info, plan[1])
        except yt_dlp.utils.DownloadError as e:
            if "format is not available" not in str(e):
                raise
            job.error = ("this site only offers separate video and audio streams - "
                         + ("no H.264 + AAC pair was found to merge on Android"
                            if IS_ANDROID else "install ffmpeg to download it"))
            raise


def make_format_ids_unique(formats):
    """
    Videos with several audio languages (e.g. an original track plus YouTube
    auto-dubs) list the same format_id more than once. yt-dlp renames those
    while processing, so an id like "140" would no longer exist. Give the
    duplicates unique ids ourselves ("140-0", "140-1") so they can be selected.
    """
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
        return f.get("height") or 0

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
    h = QUALITIES[quality][1]
    return ("single", f"best[height<={h}]/best" if h else "best")


def _android_scan_file(path):
    """Make a finished download show up in the Gallery / Files apps."""
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        scanner = autoclass("android.media.MediaScannerConnection")
        scanner.scanFile(activity, [path], None, None)
    except Exception:
        pass
