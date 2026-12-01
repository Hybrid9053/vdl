"""
Release text for GitHub: the highlights of VERSION from CHANGELOG.md plus
which APK to download.   python3 tools/release_notes.py 2.6.0 > notes.md
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

APKS = """
### Which file to download
| File | For |
|------|-----|
| `VDL-v{v}-arm64-v8a.apk` | **almost all phones** (pick this if unsure) |
| `VDL-v{v}-armeabi-v7a.apk` | older or very cheap 32-bit phones |
| `VDL-v{v}-x86_64.apk` | Intel tablets, Chromebooks, emulators |
| `VDL-v{v}-all-devices.apk` | every phone, about 2.5x bigger |

Already have VDL? Install the new APK **over** it - your settings and
downloads are kept. Android 7.0 or newer.
"""


def section(text, version):
    """The CHANGELOG section of `version`, without its heading."""
    lines, out, inside = text.splitlines(), [], False
    for line in lines:
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].split(" ")[0] == version
            continue
        if inside:
            out.append(line)
    if not inside and not out:
        raise SystemExit(f"version {version} not found in CHANGELOG.md")
    return "\n".join(out).strip()


def notes(version, changelog):
    body = section(changelog, version)
    short = body.split("**Details", 1)[0].strip()       # highlights only
    more = ("\n\nFull list of changes: [CHANGELOG.md]"
            f"(https://github.com/Hybrid9053/vdl/blob/v{version}/CHANGELOG.md)")
    return short + more + "\n" + APKS.format(v=version)


if __name__ == "__main__":
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as fh:
        print(notes(sys.argv[1], fh.read()))
