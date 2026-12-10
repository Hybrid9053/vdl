"""
vdl_live_channels.py - the Live TV channels shipped with VDL.

Only the owner adds a channel here, and only with class "A" evidence: written
permission for VDL, or the broadcaster's published terms explicitly allowing
apps like VDL to play the live stream (vdl_live.check_channel refuses anything
else). A working or public stream is not permission.

Entry format:
    {"id": "example-tv", "name": "Example TV", "country": "TZ",
     "languages": ["Swahili"], "categories": ["News"],
     "stream": "https://.../live.m3u8", "website": "https://...",
     "logo": "https://.../logo.png", "description": "...",
     "regions": [],                  # [] = everywhere, else e.g. ["TZ", "KE"]
     "added": "2026-12-10",
     "authorization": {"class": "A", "evidence": "https://... (permission or terms)",
                       "checked": "2026-12-10"}}

Empty until the first channel's permission is confirmed (owner decision 2026-12-10).
"""

CATALOGUE = {
    "schema": 1,
    "channels": [],
}
