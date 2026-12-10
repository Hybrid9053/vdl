"""
vdl_live.py - the Live TV catalogue (Kivy-free, so it can be tested without a display).

What may be listed (owner decisions, docs/VDL-3.0-LIVE-TV-RESEARCH.md):
  * Only channels VDL may play itself: authorization class "A" - written
    permission, or the broadcaster's published terms explicitly allowing apps
    like VDL - with the evidence (a link) and the date it was checked. A public
    or working stream is NOT permission, so nothing else is listed: no
    "open on the broadcaster's site" hand-offs, no user playlists.
  * No YouTube, ever: a channel whose stream or website is on YouTube is refused.
  * Streams are https only.
Every channel is checked here when the catalogue is read, so a mistake in the
data file can never put an unauthorized stream on screen.

Channel data (this module), the user's Following / recently watched
(vdl_live_store.py) and programme data (vdl_epg.py, only from real published
guides: an optional "guide": {"url": https, "id": guide id} on a channel) are
kept apart.
"""

import datetime
import re
from urllib.parse import urlparse

CATALOGUE_SCHEMA = 1
NEW_DAYS = 30                       # "New in VDL" on the Latest page

# hosts that are YouTube (or serve YouTube video); never allowed in Live TV
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com", "googlevideo.com", "ytimg.com")

_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REGION = re.compile(r"^[A-Z]{2}$")


class Channel:
    """One listed channel (read-only once made)."""
    __slots__ = ("id", "name", "country", "languages", "categories", "logo", "stream", "website",
                 "description", "regions", "added", "evidence", "checked", "has_guide",
                 "source_name", "tvg_id", "guide_url", "source_id")

    def __init__(self, **kw):
        for name in self.__slots__:
            setattr(self, name, kw.get(name))
        self.languages = list(self.languages or [])
        self.categories = list(self.categories or [])
        self.regions = tuple(self.regions or ())

    def plays_in(self, region):
        """False when the broadcaster limits the stream to regions and `region` is not one."""
        if not self.regions:
            return True
        return bool(region) and region.upper() in self.regions

    def is_new(self, today=None):
        try:
            added = datetime.date.fromisoformat(self.added)
        except (TypeError, ValueError):
            return False
        return ((today or datetime.date.today()) - added).days <= NEW_DAYS

    @property
    def mine(self):
        """From the user's own source (My Sources), not VDL's catalogue."""
        return bool(self.source_name)

    def matches(self, query):
        q = (query or "").strip().lower()
        if not q:
            return True
        hay = " ".join([self.name, self.country or "", " ".join(self.languages),
                        " ".join(self.categories), self.description or ""]).lower()
        return all(word in hay for word in q.split())

    def __repr__(self):
        return f"Channel({self.id!r})"


def _is_youtube(url):
    host = (urlparse(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in YOUTUBE_HOSTS)


def _https(url):
    p = urlparse(url or "")
    return p.scheme == "https" and bool(p.hostname)


def _words(value):
    if not isinstance(value, list):
        return None
    out = [str(v).strip() for v in value if isinstance(v, str) and str(v).strip()]
    return out if len(out) == len(value) else None


def check_channel(entry):
    """
    A catalogue entry -> (Channel, None) when it may be listed, else (None, reason).
    The reason is for logs and tests, never shown as a channel.
    """
    if not isinstance(entry, dict):
        return None, "not an object"
    cid = entry.get("id")
    if not isinstance(cid, str) or not _ID.match(cid):
        return None, "bad id"
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip():
        return None, "no name"
    auth = entry.get("authorization")
    if not isinstance(auth, dict) or auth.get("class") != "A":
        return None, "not authorized for playback in VDL (class A)"
    evidence, checked = auth.get("evidence"), auth.get("checked")
    if not _https(evidence):
        return None, "no evidence link"
    if not isinstance(checked, str) or not _DATE.match(checked):
        return None, "no date for the evidence"
    stream = entry.get("stream")
    if not _https(stream):
        return None, "stream is not https"
    website = entry.get("website") or ""
    logo = entry.get("logo") or ""
    for url in (stream, website, logo, evidence):
        if url and _is_youtube(url):
            return None, "YouTube is not allowed in Live TV"
    if website and not _https(website):
        return None, "website is not https"
    if logo and not _https(logo):
        return None, "logo is not https"
    languages = _words(entry.get("languages", []))
    categories = _words(entry.get("categories", []))
    if languages is None or categories is None:
        return None, "bad languages or categories"
    regions = entry.get("regions") or []
    if not isinstance(regions, list) or not all(isinstance(r, str) and _REGION.match(r) for r in regions):
        return None, "bad regions"
    guide = entry.get("guide") or {}
    if not isinstance(guide, dict):
        return None, "bad guide"
    guide_url, guide_id = guide.get("url") or "", guide.get("id") or ""
    if guide_url or guide_id:
        if not _https(guide_url) or _is_youtube(guide_url):
            return None, "guide is not https"
        if not isinstance(guide_id, str) or not guide_id.strip():
            return None, "guide has no id"
    added = entry.get("added") or checked
    if not isinstance(added, str) or not _DATE.match(added):
        return None, "bad date added"
    return Channel(id=cid, name=name.strip(), country=str(entry.get("country") or "").strip(),
                   languages=languages, categories=categories, logo=logo, stream=stream,
                   website=website, description=str(entry.get("description") or "").strip(),
                   regions=tuple(regions), added=added, evidence=evidence, checked=checked,
                   has_guide=bool(guide_url), tvg_id=guide_id.strip() if guide_url else "",
                   guide_url=guide_url), None


class Catalogue:
    """The channels that may be listed, in catalogue order."""

    def __init__(self, data=None):
        self.channels = []
        self.refused = []                   # (id or index, reason) - for logs and tests
        data = data if isinstance(data, dict) else {}
        if data.get("schema", CATALOGUE_SCHEMA) != CATALOGUE_SCHEMA:
            self.refused.append(("catalogue", "unknown schema"))
            return
        seen = set()
        for index, entry in enumerate(data.get("channels") or []):
            channel, reason = check_channel(entry)
            if channel is None:
                label = entry.get("id") if isinstance(entry, dict) else None
                self.refused.append((label or index, reason))
            elif channel.id in seen:
                self.refused.append((channel.id, "listed twice"))
            else:
                seen.add(channel.id)
                self.channels.append(channel)
        self._by_id = {c.id: c for c in self.channels}

    def __len__(self):
        return len(self.channels)

    def get(self, cid):
        return self._by_id.get(cid)

    def categories(self):
        """Every category, in order of first appearance."""
        return list(dict.fromkeys(cat for c in self.channels for cat in c.categories))

    def find(self, query="", category=""):
        return [c for c in self.channels
                if c.matches(query) and (not category or category in c.categories)]

    def new_channels(self, today=None):
        return sorted((c for c in self.channels if c.is_new(today)), key=lambda c: c.added, reverse=True)


def user_channel(entry, source_name=""):
    """A channel from the user's own source (vdl_live_store row) -> Channel. Not part of the
    catalogue and not checked against its rules: the user chose it (vdl_m3u already refused
    YouTube and anything that is not http(s))."""
    return Channel(id=entry["id"], name=entry["name"], country=entry.get("country", ""),
                   languages=[entry["language"]] if entry.get("language") else [],
                   categories=[entry["group"]] if entry.get("group") else [],
                   logo=entry.get("logo", ""), stream=entry["url"], website="",
                   description="", regions=(), added=None, evidence=None, checked=None,
                   has_guide=False, source_name=source_name, tvg_id=entry.get("tvg_id", ""),
                   source_id=entry.get("source_id"))


def load_bundled():
    """The catalogue shipped inside VDL (vdl_live_channels.py)."""
    import vdl_live_channels
    return Catalogue(vdl_live_channels.CATALOGUE)
