"""
vdl_sources.py - Live TV > My Sources: adding, refreshing and reading the
user's own playlists and streams. Kivy-free; the network calls block, so the
UI runs them on a background thread.

The user is responsible for having the right to watch what they add (VDL says
so where sources are added). VDL never shares these sources, never adds them
to its own catalogue, and never plays YouTube.
"""

import os
import urllib.error
import urllib.request

import vdl_epg
import vdl_m3u
from vdl_m3u import PlaylistError

TIMEOUT = 20
USER_AGENT = "VDL (Live TV playlist)"


def fetch(url, timeout=TIMEOUT, limit=vdl_m3u.MAX_BYTES, too_large="This playlist is too large (more than 8 MB)."):
    """The bytes at `url` (http/https only, at most `limit`). Raises PlaylistError with a reason."""
    problem = vdl_m3u.stream_problem(url)
    if problem:
        raise PlaylistError(f"This address can't be used: {problem}.")
    context = None
    if url.startswith("https://"):
        try:
            import vdl_core
            context = vdl_core.ssl_context()
        except Exception:
            context = None
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            final = response.geturl()
            if vdl_m3u.stream_problem(final):
                raise PlaylistError("The address leads somewhere VDL can't use.")
            data = response.read(limit + 1)
    except PlaylistError:
        raise
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PlaylistError(f"The server refused access (HTTP {e.code}).") from None
        if e.code == 404:
            raise PlaylistError("Nothing was found at this address (HTTP 404).") from None
        raise PlaylistError(f"The server answered with an error (HTTP {e.code}).") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        raise PlaylistError(f"VDL couldn't reach this address ({_short(reason)}). "
                            "Check the address and your connection.") from None
    if len(data) > limit:
        raise PlaylistError(too_large)
    return data


def _short(reason):
    text = str(reason).strip() or reason.__class__.__name__
    return text[:80]


def read_address(address):
    """A playlist or stream address -> parsed playlist (see vdl_m3u.parse)."""
    return vdl_m3u.parse(vdl_m3u.decode(fetch(address)), address=address)


def read_file(path):
    """A playlist file on this device -> parsed playlist. Single streams need an address."""
    try:
        size = os.path.getsize(path)
        if size > vdl_m3u.MAX_BYTES:
            raise PlaylistError("This playlist is too large (more than 8 MB).")
        with open(path, "rb") as f:
            data = f.read(vdl_m3u.MAX_BYTES + 1)
    except OSError:
        raise PlaylistError("VDL couldn't read that file.") from None
    return vdl_m3u.parse(vdl_m3u.decode(data))


def default_name(address, playlist):
    """A name for a new source when the user gave none."""
    if playlist["kind"] == "stream":
        return playlist["channels"][0]["name"]
    from urllib.parse import urlparse
    if "://" in address:
        return urlparse(address).hostname or "My playlist"
    base = os.path.splitext(os.path.basename(address))[0]
    return base[:60] or "My playlist"


def add(store, address, name="", is_file=False):
    """Read and save a new source -> (source id, playlist). Raises PlaylistError."""
    playlist = read_file(address) if is_file else read_address(address)
    name = vdl_m3u._clean(name, 60) or default_name(address, playlist)
    if playlist["kind"] == "stream" and vdl_m3u._clean(name, 60):
        playlist["channels"][0]["name"] = name           # one stream: the name the user gave it
    stored_address = "" if is_file else address           # a file is read once; it can't be refreshed
    sid = store.add_source(name, stored_address, playlist["kind"], playlist["channels"], playlist["epg"])
    return sid, playlist


def refresh(store, sid):
    """Read a source's address again. Keeps the old channels when that fails. -> playlist."""
    source = store.source(sid)
    if source is None:
        raise PlaylistError("This source no longer exists.")
    if not source["address"]:
        raise PlaylistError("This source was added from a file. Add the file again to update it.")
    try:
        playlist = read_address(source["address"])
    except PlaylistError as e:
        store.set_source_problem(sid, str(e))
        raise
    if playlist["kind"] == "stream":
        playlist["channels"][0]["name"] = source["name"]   # keeps the name the stream was given
    store.replace_channels(sid, playlist["channels"], playlist["epg"])
    return playlist


# ----- programme guides (EPG)
def guide_wanted(store, catalogue=None):
    """{guide address: {guide ids needed (lower case)}} for every source and catalogue channel.
    A guide that none of its channels has an id for is not needed (nothing could match)."""
    wanted = {}
    for src in store.sources() if store else []:
        ids = {c["tvg_id"].lower() for c in store.source_channels(src["id"]) if c["tvg_id"]}
        if ids:
            for url in src["epg"]:
                wanted.setdefault(url, set()).update(ids)
    for channel in (catalogue.channels if catalogue else []):
        if channel.guide_url and channel.tvg_id:
            wanted.setdefault(channel.guide_url, set()).add(channel.tvg_id.lower())
    return wanted


def _guide_fetch(url, limit):
    return fetch(url, timeout=60, limit=limit, too_large="The guide is too large.")


def update_guides(store, guides, catalogue=None, only=None, force=False, now=None, fetcher=None):
    """Read the guides that are due (or all of `only`, a list of addresses, when force).
    Keeps a guide's old programmes when reading it fails. -> [(address, problem)]."""
    wanted = guide_wanted(store, catalogue)
    guides.keep_only(wanted)
    guides.drop_old(now)
    problems = []
    for url, ids in wanted.items():
        if only is not None and url not in only:
            continue
        if not force and not guides.due(url, now):
            continue
        try:
            guide = vdl_epg.read_guide(url, ids, fetcher or _guide_fetch, now)
            guides.save(url, guide, now)
        except (PlaylistError, vdl_epg.GuideError) as e:
            guides.set_problem(url, str(e), now)
            problems.append((url, str(e)))
        except Exception as e:                          # never let a guide break Live TV
            print("VDL: reading a guide failed:", repr(e))
            guides.set_problem(url, "VDL couldn't read this guide.", now)
            problems.append((url, "VDL couldn't read this guide."))
    return problems
