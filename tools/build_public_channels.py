"""
Build vdl_public_channels.py: VDL's "Public channels" list (owner decision 2026-12-10).

These are common free channels found in the open iptv-org directory on GitHub. They are
NOT the authorized catalogue (vdl_live_channels.py) and are shown apart, labelled "not
verified by VDL". Only streams that passed every check below are kept:

  * https, not YouTube, not a bare IP address, no special user-agent / referrer;
  * not on iptv-org's blocklist (copyright-holder requests, NSFW), not closed;
  * not marked Geo-blocked (VDL never works around regional limits);
  * the stream is served from the broadcaster's own website domain, OR it is one of the
    broadcaster streams checked by hand in the research registry;
  * it played on two separate test passes;
  * the broadcaster has NOT published terms that explicitly forbid apps (DENY below),
    and it is not a re-stream of someone else's shows.

Usage (owner / maintainer only, never at run time):
  python3 -I tools/build_public_channels.py SNAPSHOT_DIR REGISTRY_JSON OUT.py
SNAPSHOT_DIR holds iptv-org's channels/streams/feeds/logos/languages/blocklist.json and the
probe results (probe-discovered*.jsonl, probe*-2026-12-10.jsonl); REGISTRY_JSON is the
research registry (candidate-registry.json).
"""

import datetime
import json
import os
import pprint
import re
import sys
from urllib.parse import urlparse

# Broadcasters whose own terms explicitly forbid playback in other apps without written
# permission (research round 4, quotes checked by hand), and state media under sanctions.
DENY_PREFIXES = ("AlJazeera", "France24", "CGTN", "Bloomberg", "BBC", "arte", "CPAC",
                 "Russia", "Channel1Russia", "NTV.ru", "Rossiya")
DENY_RE = re.compile(r"^RT(News|Documentary|Arabic|Espanol|France|DE|UK|America|Doc)?\.")   # RT (Russia Today), not RTNB/RTVE
DENY_HOSTS = ("smotrim.ru", "aljazeera", "getaj.net", "france24.com", "cgtn.com", "bloomberg.com",
              "bbc.co.uk", "akamaized.net/x=4/i=urn:bbc", "arte.tv", "artesimulcast")
# re-streams of other studios' shows or anonymous hosts (registry: rejected)
QUESTIONABLE = ("CartoonCartoons", "NickOnline", "JapanimTV", "BTBInfo", "JTBSClassic", "Atlas")
MAX_CHANNELS = 150
LOGO_HOSTS = ("upload.wikimedia.org",)

MULTI_TLD = ("co.ke", "co.tz", "go.tz", "or.tz", "co.ug", "go.ug", "or.ke", "go.ke", "co.uk", "org.uk",
             "com.au", "gov.rw", "co.za", "org.za", "go.jp", "or.jp", "co.jp", "com.br", "gob.mx",
             "gov.br", "gob.ar", "com.ar", "ac.th", "go.kr", "co.kr", "or.kr", "edu.kh", "nic.in")


def base(host):
    host = (host or "").lower().split(":")[0]
    for t in MULTI_TLD:
        if host.endswith("." + t):
            return host[: -len(t) - 1].split(".")[-1] + "." + t
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "channel"


def probes(snap):
    runs = {}
    for name in os.listdir(snap):
        if name.startswith("probe") and name.endswith(".jsonl"):
            for line in open(os.path.join(snap, name)):
                d = json.loads(line)
                runs.setdefault(d["url"], []).append(bool(d.get("ok")))
    return runs


def main(snap, registry_path, out_path):
    load = lambda n: json.load(open(os.path.join(snap, n + ".json")))
    chans = {c["id"]: c for c in load("channels")}
    blocked = {b["channel"] for b in load("blocklist")}
    feeds = {(f["channel"], f["id"]): f for f in load("feeds")}
    main_feed = {f["channel"]: f for f in load("feeds") if f.get("is_main")}
    langs = {l["code"]: l["name"] for l in load("languages")}
    logos = {}
    for lg in load("logos"):
        host = (urlparse(lg["url"]).hostname or "").lower()
        site = urlparse((chans.get(lg["channel"]) or {}).get("website") or "").hostname
        if lg["url"].startswith("https://") and (host in LOGO_HOSTS or (site and base(host) == base(site))):
            logos.setdefault(lg["channel"], lg["url"])
    runs = probes(snap)
    registry = json.load(open(registry_path))
    hand_checked = {r["stream_url"] for r in registry["channels"]
                    if r["status"] in ("technically tested", "permission required")
                    and not r["terms_class"].startswith(("prohibited", "rejected", "excluded"))}
    approved = {r["stream_url"] for r in registry["channels"] if r["status"] == "approved"}

    picked, seen_ids, seen_names = [], set(), set()
    for s in load("streams"):
        c = chans.get(s.get("channel") or "")
        u = s["url"]
        p = urlparse(u)
        if not c or c["id"] in blocked or c.get("is_nsfw") or c.get("closed") or u in approved:
            continue
        if p.scheme != "https" or "youtu" in u.lower() or re.fullmatch(r"[\d.]+", p.hostname or ""):
            continue
        if s.get("user_agent") or s.get("referrer") or "Geo-blocked" in (s.get("labels") or []):
            continue
        if (c["id"].startswith(DENY_PREFIXES + QUESTIONABLE) or DENY_RE.match(c["id"])
                or any(h in u for h in DENY_HOSTS)):
            continue
        site = urlparse(c.get("website") or "").hostname
        own = bool(site) and base(site) == base(p.hostname)
        if not (own or u in hand_checked):
            continue
        r = runs.get(u, [])
        if len(r) < 2 or not all(r):                       # must have played on both passes
            continue
        key = (c["name"].lower(), c["country"])
        if c["id"] in seen_ids or key in seen_names:       # one stream per channel
            continue
        seen_ids.add(c["id"]); seen_names.add(key)
        feed = feeds.get((c["id"], s.get("feed"))) or main_feed.get(c["id"]) or {}
        languages = [langs.get(code, code) for code in feed.get("languages", [])][:3]
        cats = [x.capitalize() for x in (c.get("categories") or [])][:3] or ["General"]
        picked.append({
            "id": "pub-" + slug(c["id"]), "name": c["name"], "country": c["country"],
            "languages": languages, "categories": cats, "stream": u,
            "website": c["website"] if (c.get("website") or "").startswith("https://") else "",
            "logo": logos.get(c["id"], ""), "iptv_org_id": c["id"],
            "not_24_7": "Not 24/7" in (s.get("labels") or []),
        })
    # most useful first: hand-checked broadcasters, then 24/7 channels, then by country/name
    picked.sort(key=lambda e: (e["stream"] not in hand_checked, e["not_24_7"], e["country"], e["name"]))
    picked = picked[:MAX_CHANNELS]
    data = {"schema": 1, "generated": datetime.date.today().isoformat(),
            "source": "iptv-org (github.com/iptv-org) - discovery only; streams are the broadcasters'",
            "channels": picked}
    with open(out_path, "w") as f:
        f.write('"""\nvdl_public_channels.py - VDL\'s "Public channels" (GENERATED by '
                'tools/build_public_channels.py; do not edit by hand).\n\n'
                'Common free channels found in the open iptv-org directory. NOT authorized for VDL:\n'
                'shown apart from vdl_live_channels.py and labelled "not verified by VDL".\n'
                'A broadcaster can ask for removal (README / GitHub issues); remove the entry and\n'
                'add it to DENY in the tool.\n"""\n\n')
        f.write("PUBLIC = " + pprint.pformat(data, width=110, sort_dicts=False) + "\n")
    print(len(picked), "public channels written to", out_path)


if __name__ == "__main__":
    main(*sys.argv[1:4])
