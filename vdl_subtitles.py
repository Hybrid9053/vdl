"""
vdl_subtitles.py - subtitles for downloaded videos (v2.7).

Four kinds, always labelled so the user knows what they are getting:
  embedded  - tracks inside the video file (listed by the player itself)
  uploader  - subtitles the uploader provided on the source site (yt-dlp "subtitles")
  auto      - machine-generated captions from the source site (yt-dlp
              "automatic_captions"); "<lang>-orig" is the original speech
              recognition, other languages are machine translations of it
  file      - a subtitle file the user picked (or placed next to the video)
  provider  - reserved for subtitle services (none in v2.7; see PROVIDERS)

Files are saved NEXT TO THE VIDEO with the same name, so desktop players
(VLC, mpv...) find them too:  "<video name>.<lang>[.auto].<ext>"
Nothing is re-encoded or embedded into the video.
"""

import os
import re
import shutil
import tempfile

SUB_EXTS = (".srt", ".vtt", ".ass", ".ssa", ".ttml")
SOURCE_FORMATS = "srt/vtt/ttml"            # formats the Android player reads (no conversion needed)
MAX_SIZE = 5 * 1024 * 1024
MODES = ("ask", "auto", "never")           # Ask me (default) / Automatic / Never
DEFAULT_MODE = "ask"
DEFAULT_LANGUAGES = ("en", "sw")

LANGUAGE_NAMES = {
    "en": "English", "sw": "Swahili", "fr": "French", "ar": "Arabic", "es": "Spanish", "pt": "Portuguese",
    "de": "German", "it": "Italian", "hi": "Hindi", "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
    "ru": "Russian", "tr": "Turkish", "nl": "Dutch", "so": "Somali", "am": "Amharic", "rw": "Kinyarwanda",
    "lg": "Luganda", "yo": "Yoruba", "ha": "Hausa", "zu": "Zulu", "id": "Indonesian", "ur": "Urdu",
}


# ----------------------------------------------------------------- names
def base_language(code):
    """'en-US' -> 'en', 'en-orig' -> 'en', 'swa'/'swahili' -> 'sw'."""
    code = (code or "").strip().lower().replace("_", "-")
    code = {"eng": "en", "english": "en", "swa": "sw", "swh": "sw", "swahili": "sw", "kiswahili": "sw"}.get(code, code)
    return code.split("-")[0] if code else ""


def language_name(code):
    base = base_language(code)
    return LANGUAGE_NAMES.get(base, base.upper() if base else "Unknown language")


def label(language, kind, site=None, translated=False):
    """What the user sees in the player and the menus - never hides machine-made captions."""
    name = language_name(language)
    if kind == "uploader":
        return f"{name} (from {site})" if site else f"{name} (subtitles)"
    if kind == "auto":
        if translated is None:                  # the site doesn't say which is the original
            return f"{name} (automatic captions, may be machine-translated)"
        return f"{name} (machine-translated)" if translated else f"{name} (automatic captions)"
    if kind == "file":
        return f"{name} (file)"
    if kind == "provider":
        return f"{name} (downloaded subtitles)"
    return name


def sidecar_path(video_path, language, ext, auto=False):
    """'<folder>/<video name>.<lang>[.auto].<ext>' - never overwrites an existing file."""
    stem = os.path.splitext(video_path)[0]
    ext = ext if ext.startswith(".") else "." + ext
    lang = re.sub(r"[^a-z0-9-]", "", (language or "und").lower()) or "und"
    base = f"{stem}.{lang}{'.auto' if auto else ''}"
    path, n = base + ext, 2
    while os.path.exists(path):
        path, n = f"{base}.{n}{ext}", n + 1
    return path


def find_sidecars(video_path):
    """
    Subtitle files next to the video with its name: [{"path", "language",
    "kind", "format"}]. Language and "auto" come from the file name.
    """
    folder, name = os.path.split(video_path)
    stem = os.path.splitext(name)[0]
    out = []
    try:
        names = sorted(os.listdir(folder or "."))
    except OSError:
        return out
    for other in names:
        ext = os.path.splitext(other)[1].lower()
        if ext not in SUB_EXTS or not other.startswith(stem + ".") and other != stem + ext:
            continue
        middle = other[len(stem):-len(ext)].strip(".").split(".") if other != stem + ext else []
        auto = "auto" in middle
        lang = next((p for p in middle if p not in ("auto",) and not p.isdigit()), "")
        out.append({"path": os.path.join(folder, other), "language": base_language(lang) or None,
                    "kind": "auto" if auto else "file", "format": ext[1:]})
    return out


# ----------------------------------------------------------------- files
_SRT_TIME = re.compile(r"\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}")


def read_text(path):
    """The file's text (UTF-8, UTF-8 with BOM, or a Western 8-bit encoding)."""
    with open(path, "rb") as fh:
        data = fh.read(MAX_SIZE + 1)
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
            if encoding == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def validate(path):
    """(ok, reason). Checks size, readability and that the file looks like its format."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUB_EXTS:
        return False, "VDL can use .srt, .vtt, .ass, .ssa and .ttml subtitle files"
    try:
        size = os.path.getsize(path)
    except OSError:
        return False, "The file can't be read"
    if size == 0:
        return False, "The subtitle file is empty"
    if size > MAX_SIZE:
        return False, "The subtitle file is too large (over 5 MB)"
    try:
        text = read_text(path)
    except OSError:
        return False, "The file can't be read"
    head = text.lstrip()[:200].upper()
    if ext == ".srt":
        ok = bool(_SRT_TIME.search(text))
    elif ext == ".vtt":
        ok = head.startswith("WEBVTT")
    elif ext in (".ass", ".ssa"):
        ok = "[EVENTS]" in text.upper() and "DIALOGUE:" in text.upper()
    else:
        ok = "<TT" in text[:2000].upper()
    return (True, "") if ok else (False, f"This doesn't look like a {ext[1:].upper()} subtitle file")


def import_file(src_path, video_path, language=None):
    """
    Copy a subtitle file the user picked next to the video. Raises ValueError
    with a user-readable reason. Returns the new file's path.
    """
    ok, reason = validate(src_path)
    if not ok:
        raise ValueError(reason)
    ext = os.path.splitext(src_path)[1].lower()
    if not language:
        language = guess_language_from_name(os.path.basename(src_path))
    dest = sidecar_path(video_path, language or "und", ext)
    shutil.copyfile(src_path, dest)
    return dest


# Language words in subtitle file names
_LANGUAGE_WORDS = {
    "english": "en", "eng": "en", "swahili": "sw", "kiswahili": "sw", "swa": "sw", "swh": "sw",
    "french": "fr", "fre": "fr", "fra": "fr", "francais": "fr", "spanish": "es", "spa": "es", "espanol": "es",
    "arabic": "ar", "ara": "ar", "portuguese": "pt", "por": "pt", "german": "de", "ger": "de", "deu": "de",
    "italian": "it", "ita": "it", "hindi": "hi", "hin": "hi", "chinese": "zh", "chi": "zh", "zho": "zh",
    "japanese": "ja", "jpn": "ja", "korean": "ko", "kor": "ko", "russian": "ru", "rus": "ru",
    "turkish": "tr", "tur": "tr", "dutch": "nl", "dut": "nl", "nld": "nl", "somali": "so", "som": "so",
    "amharic": "am", "amh": "am", "kinyarwanda": "rw", "kin": "rw", "luganda": "lg", "lug": "lg",
    "yoruba": "yo", "yor": "yo", "hausa": "ha", "hau": "ha", "zulu": "zu", "zul": "zu",
    "indonesian": "id", "ind": "id", "urdu": "ur", "urd": "ur",
}
# Tags that describe the subtitles, not their language ("Movie.en.hi.srt" =
# English for the hard of hearing; "hi" alone is read as Hindi only if asked)
_SUBTITLE_TAGS = {"sdh", "cc", "forced", "default", "full", "sub", "subs", "subtitle", "subtitles", "hi"}
# Two-letter codes that are also ordinary words / tags: never trusted on their own
_AMBIGUOUS = {"it", "so", "id", "am", "hi", "is", "no", "be", "to", "in", "an", "as", "or", "my", "he", "me",
              "us", "do", "at", "on", "we", "ha", "yo", "lg", "ur", "ko", "ja"}


def _language_token(token):
    """(base language, reliable) for one name part, or (None, False)."""
    if token in _LANGUAGE_WORDS:
        return _LANGUAGE_WORDS[token], True
    m = re.fullmatch(r"([a-z]{2})-[a-z0-9]{2,4}", token)           # "pt-br", "en-us"
    if m and m.group(1) in LANGUAGE_NAMES:
        return m.group(1), True
    if len(token) == 2 and token in LANGUAGE_NAMES:
        return token, token not in _AMBIGUOUS
    return None, False


def language_from_name(name):
    """
    The language a subtitle file name says -> (code or None, sure).
    Only the last few parts of the name are looked at (that is where
    "Movie.en.srt" / "Movie.EN.SDH.srt" put it). sure is True only when
    exactly one reliable language word is there; otherwise the code (if any)
    is just a suggestion for the user to confirm.
    """
    parts = [p for p in re.split(r"[._\s\[\]()]+", os.path.splitext(name)[0].lower()) if p]
    tail = parts[-4:] if len(parts) > 1 else []                     # "Movie.srt": nothing to read
    reliable, unsure = [], []
    for token in tail:
        code, ok = _language_token(token)
        if code is None:
            continue
        (reliable if ok else unsure).append((token, code))
    reliable_codes = {c for _, c in reliable}
    # tags such as "hi" (hearing impaired) after a real language are not a language
    unsure = [(t, c) for t, c in unsure if not (t in _SUBTITLE_TAGS and reliable_codes)]
    if len(reliable_codes) == 1 and all(c in reliable_codes for _, c in unsure):
        return reliable[-1][1], True
    if reliable:
        return reliable[-1][1], False
    if unsure:
        return unsure[-1][1], False
    return None, False


def guess_language_from_name(name):
    """The language of a subtitle file name, only when sure (else None - ask the user)."""
    code, sure = language_from_name(name)
    return code if sure else None


# ----------------------------------------------------------------- source subtitles (yt-dlp)
def source_tracks(info):
    """
    What the source offers, by base language (first code wins):
      uploader   - subtitles the uploader gave
      auto       - automatic captions in the video's OWN language (original speech recognition)
      translated - automatic captions machine-translated from it
      unsure     - automatic captions where the site gives no way to tell
    Evidence used, in order: YouTube's "<lang>-orig" track; the video's
    language (info["language"]); a single automatic track. Without evidence
    several languages are "unsure" - never picked automatically.
    """
    out = {"uploader": {}, "auto": {}, "translated": {}, "unsure": {}}
    for code in (info.get("subtitles") or {}):
        if code == "live_chat":
            continue
        out["uploader"].setdefault(base_language(code), code)
    auto = info.get("automatic_captions") or {}
    originals = {base_language(c[:-5]) for c in auto if c.endswith("-orig")}
    evidence = "orig" if originals else None
    if not originals and base_language(info.get("language")) and \
            any(base_language(c) == base_language(info.get("language")) for c in auto):
        originals, evidence = {base_language(info.get("language"))}, "language"
    if not originals and len({base_language(c) for c in auto}) == 1:
        originals, evidence = {base_language(c) for c in auto}, "single"
    for code in auto:
        base = base_language(code)
        if evidence is None:
            out["unsure"].setdefault(base, code)
        elif base in originals:
            if code.endswith("-orig") or base not in out["auto"]:
                out["auto"][base] = code                 # the original speech recognition
        else:
            out["translated"].setdefault(base, code)     # machine translation of it
    return out


def choose(tracks, languages, allow_auto=True):
    """
    Automatic mode: for each preferred language, uploader subtitles first,
    else the ORIGINAL automatic captions. Machine translations are never
    chosen automatically. -> [(code, kind)]
    """
    picked = []
    for lang in languages:
        base = base_language(lang)
        if base in tracks["uploader"]:
            picked.append((tracks["uploader"][base], "uploader"))
        elif allow_auto and base in tracks["auto"]:
            picked.append((tracks["auto"][base], "auto"))
    return picked


def summary(tracks, languages):
    """Short text for the Preview card: 'CC: English, Swahili (automatic)' or ''."""
    parts = []
    for lang in languages:
        base = base_language(lang)
        if base in tracks["uploader"]:
            parts.append(language_name(base))
        elif base in tracks["auto"]:
            parts.append(f"{language_name(base)} (automatic)")
    return "CC: " + ", ".join(parts) if parts else ""


def fetch_source_subtitles(url, video_path, picks, ydl_opts=None, info=None):
    """
    Download the chosen source subtitles next to the video (no video
    download). picks: [(code, kind)]. Returns (saved, problem): saved =
    [{"path", "language", "kind", "format"}] for the files actually saved,
    problem = a user-readable reason when some could not be fetched, else None.
    """
    import yt_dlp
    if not picks:
        return [], None
    saved, problem = [], None
    work = tempfile.mkdtemp(prefix="vdl-subs-")
    try:
        for kind in ("uploader", "auto"):
            codes = [code for code, k in picks if k == kind]
            if not codes:
                continue
            opts = dict(ydl_opts or {}, skip_download=True, quiet=True, no_warnings=True, noprogress=True,
                        writesubtitles=kind == "uploader", writeautomaticsub=kind == "auto",
                        subtitleslangs=codes, subtitlesformat=SOURCE_FORMATS,
                        outtmpl=os.path.join(work, f"{kind}.%(ext)s"), noplaylist=True)
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    if info is not None:
                        import copy
                        ydl.process_ie_result(copy.deepcopy(info), download=True)
                    else:
                        ydl.extract_info(url, download=True)
            except Exception as e:                       # keep what was saved, explain the rest
                problem = explain(e)
            for name in os.listdir(work):
                if not name.startswith(kind + "."):
                    continue
                parts = name.split(".")                  # kind.<code>.<ext>
                if len(parts) < 3 or "." + parts[-1].lower() not in SUB_EXTS:
                    continue
                code, ext = ".".join(parts[1:-1]), parts[-1].lower()
                src = os.path.join(work, name)
                if not validate(src)[0]:
                    continue
                dest = sidecar_path(video_path, base_language(code), ext, auto=kind == "auto")
                shutil.move(src, dest)
                saved.append({"path": dest, "language": base_language(code), "kind": kind, "format": ext})
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return saved, problem


def explain(error):
    """A short reason for a failed subtitle download."""
    text = str(error)
    if "429" in text:
        return "The site is limiting requests - try again later"
    if "403" in text or "401" in text:
        return "The site refused the subtitle download"
    if any(w in text.lower() for w in ("timed out", "resolve", "unreachable", "connection")):
        return "No connection - try again when you are online"
    return "The subtitles could not be downloaded"


# ----------------------------------------------------------------- providers (none in v2.7)
class SubtitleProvider:
    """
    A legitimate subtitle service (e.g. OpenSubtitles' official API) plugs in
    here later. search() returns candidates with a confidence; only "exact"
    matches (e.g. a file-hash match) may ever be attached without asking.
    """
    name = "provider"

    def available(self):
        return False

    def search(self, video_path, title=None, languages=()):
        """-> [{"language", "title", "match": "exact" | "probable", "fetch": callable -> path}]"""
        return []


PROVIDERS = []      # OpenSubtitles is deferred (v2.7 decision); nothing is searched online


# ----------------------------------------------------------------- background fetcher
class Fetcher:
    """
    Gets source subtitles for finished downloads in the background (one at a
    time), so downloads and the screen never wait for it. The download engine
    is not involved: the video's page is read again only for its subtitles.

    request(item_id, picks=None): picks = [[code, kind, translated]] chosen by
    the user (Collect / subtitle menu), or None = Automatic mode by the
    user's preferences. on_done(item_id, saved, problem) is called afterwards.
    """

    WIFI_ONLY = "Wi-Fi only is on - connect to Wi-Fi to get subtitles"

    def __init__(self, store, preferences, on_done=None, extract=None, network_ok=None):
        import queue
        import threading
        self.store = store
        self.network_ok = network_ok or (lambda: True)     # False: Wi-Fi only and on mobile data
        self.preferences = preferences          # () -> {"languages": [...], "auto_captions": bool}
        self.on_done = on_done or (lambda item_id, saved, problem: None)
        self.extract = extract or _extract_info
        self._queue = queue.Queue()
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    def request(self, item_id, picks=None):
        self._queue.put((item_id, picks))

    def wait_idle(self, timeout=30):
        """Tests: block until queued requests are done."""
        import time
        end = time.time() + timeout
        while (self._queue.unfinished_tasks and time.time() < end):
            time.sleep(0.05)

    def _work(self):
        while True:
            item_id, picks = self._queue.get()
            try:
                self._fetch(item_id, picks)
            except Exception as e:                 # never let one video stop the others
                print("VDL: subtitles:", e)
                self.on_done(item_id, [], explain(e))
            finally:
                self._queue.task_done()

    def _fetch(self, item_id, picks):
        item = self.store.get(item_id)
        video = (item or {}).get("file_path")
        if not item or not video or not os.path.isfile(video) or item["url"].startswith(("file:", "magnet:")):
            return
        if not self.network_ok():
            self.on_done(item_id, [], self.WIFI_ONLY)             # no mobile data used
            return
        info = self.extract(item["url"])
        tracks = source_tracks(info or {})
        prefs = self.preferences()
        translated, unsure = set(), set()
        if picks is None:
            chosen = choose(tracks, prefs.get("languages") or DEFAULT_LANGUAGES,
                            allow_auto=prefs.get("auto_captions", True))
        else:
            chosen = [(code, kind) for code, kind, *_ in picks]
            translated = {code for code, kind, *rest in picks if rest and rest[0]}
            unsure = {code for code, kind, *rest in picks if rest and rest[0] is None}
        have = {(s["language"], s["kind"]) for s in self.store.item_subtitles(item_id)}
        chosen = [(c, k) for c, k in chosen if (base_language(c), k) not in have]
        saved, problem = fetch_source_subtitles(item["url"], video, chosen, info=info)
        for sub in saved:
            code = next((c for c, k in chosen if base_language(c) == sub["language"] and k == sub["kind"]), "")
            self.store.add_subtitle(item_id, sub["path"], sub["kind"], sub["language"], sub["format"],
                                    match="translated" if code in translated else
                                    "unsure" if code in unsure else "exact")
        self.on_done(item_id, saved, problem)


def _extract_info(url):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "socket_timeout": 20}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False, process=False)
        for _ in range(5):
            if info and info.get("_type") in ("url", "url_transparent"):
                info = ydl.extract_info(info["url"], download=False, process=False, ie_key=info.get("ie_key"))
    return info


def subtitles_for_player(store_rows, video_path, site=None):
    """
    The subtitle files to hand to the player, labelled by source: what the
    history knows (files VDL made: vdl_file=True) plus files placed next to
    the video by hand (vdl_file=False), except the ones the user hid.
    -> [{"path", "language", "label", "vdl_file"}]
    """
    out, seen = [], set()
    for row in store_rows:
        if not row.get("path") or not os.path.exists(row["path"]):
            continue
        seen.add(os.path.abspath(row["path"]))
        if row.get("match") == "hidden":                 # the user hid it (their own file)
            continue
        out.append({"path": row["path"], "language": row.get("language"), "vdl_file": True,
                    "label": label(row.get("language"), row.get("kind"), site=site,
                                   translated=None if row.get("match") == "unsure"
                                   else row.get("match") == "translated")})
    for sub in find_sidecars(video_path):
        if os.path.abspath(sub["path"]) in seen:
            continue
        out.append({"path": sub["path"], "language": sub["language"], "vdl_file": False,
                    "label": label(sub["language"], sub["kind"])})
    return out
