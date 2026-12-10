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

2026-12-10: first channels, DC government (OCTFME). Evidence: DC.gov's published
terms put site content under Creative Commons Attribution 3.0 (third-party
content excepted), and the owner reports OCTFME confirmed by reply that VDL may
list DCN, DCC and DKN. The written reply is not on file yet; keep it in the
private research folder when it arrives. CC BY needs credit, so every
description names OCTFME and the licence.
"""

_DC_TERMS = "https://entertainment.dc.gov/page/terms-and-conditions-use"
_DC_CREDIT = ("Courtesy of the DC Office of Cable Television, Film, Music & Entertainment (OCTFME), "
              "entertainment.dc.gov. Licensed under Creative Commons Attribution 3.0.")


def _dc(cid, name, code, categories, website, about):
    return {"id": cid, "name": name, "country": "US", "languages": ["English"],
            "categories": categories, "stream": f"https://video.oct.dc.gov/out/u/{code}.m3u8",
            "website": website, "description": f"{about} {_DC_CREDIT}", "regions": [],
            "added": "2026-12-10",
            "authorization": {"class": "A", "evidence": _DC_TERMS, "checked": "2026-12-10"}}


CATALOGUE = {
    "schema": 1,
    "channels": [
        _dc("dc-dcn", "DCN - District of Columbia Network", "DCN", ["Government", "Culture"],
            "https://entertainment.dc.gov/page/district-columbia-network-dcn",
            "Washington DC's government channel: city news, public affairs and local culture."),
        _dc("dc-dcc", "DCC - DC Council Channel", "DCC", ["Government"],
            "https://entertainment.dc.gov/service/dcc-services-dc-council-channel",
            "Live and recorded meetings and hearings of the Council of the District of Columbia."),
        _dc("dc-dkn", "DKN - District Knowledge Network", "DKN", ["Education"],
            "https://entertainment.dc.gov/page/district-knowledge-network-dkn",
            "Washington DC's education channel."),
    ],
}
