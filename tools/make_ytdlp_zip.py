#!/usr/bin/env python3
"""
Build yt_dlp.zip for the Android app: the yt-dlp version pinned in
tools/pins.env (YTDLP_VERSION), downloaded from PyPI and checked against the
pinned wheel checksum (YTDLP_WHEEL_SHA256), compiled to bytecode and packed as
ONE zip file. Python imports it directly from the zip (zipimport), which
installs much smaller than ~1000 loose files. Run it with the same Python minor
version as the app (3.14), e.g. inside the pinned build image (see
tools/prepare_android.sh).

To move VDL to a newer yt-dlp, change YTDLP_VERSION and YTDLP_WHEEL_SHA256 in
tools/pins.env (see docs/BUILD.md); this script never picks a version itself.
"""
import compileall
import hashlib
import io
import json
import os
import sys
import tempfile
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PINS = os.path.join(HERE, "pins.env")


def load_pins(path=PINS):
    """KEY=VALUE lines of tools/pins.env (comments and blank lines ignored)."""
    pins = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                key, _, value = line.partition("=")
                pins[key.strip()] = value.strip()
    return pins


def pick_wheel(meta, version):
    """The pure-Python wheel of exactly `version` from PyPI's JSON for that release."""
    got = meta["info"]["version"]
    if got != version:
        raise SystemExit(f"PyPI answered for yt-dlp {got}, expected the pinned {version}")
    wheels = [u for u in meta["urls"] if u["packagetype"] == "bdist_wheel"
              and u["filename"].endswith("-py3-none-any.whl")]
    if len(wheels) != 1:
        raise SystemExit(f"expected one py3-none-any wheel for yt-dlp {version}, found {len(wheels)}")
    return wheels[0]


def check_wheel(data, pinned_sha256, pypi_sha256, filename):
    """The downloaded bytes must match the pinned checksum (and what PyPI states)."""
    digest = hashlib.sha256(data).hexdigest()
    if digest != pinned_sha256:
        raise SystemExit(f"checksum mismatch for {filename}: got {digest}, pinned {pinned_sha256}")
    if digest != pypi_sha256:
        raise SystemExit(f"checksum mismatch for {filename}: got {digest}, PyPI states {pypi_sha256}")
    return digest


def main(out):
    pins = load_pins()
    version, pinned_sha = pins["YTDLP_VERSION"], pins["YTDLP_WHEEL_SHA256"]
    url = f"https://pypi.org/pypi/yt-dlp/{version}/json"
    with urllib.request.urlopen(url, timeout=60) as r:
        meta = json.load(r)
    wheel = pick_wheel(meta, version)
    with urllib.request.urlopen(wheel["url"], timeout=300) as r:
        data = r.read()
    digest = check_wheel(data, pinned_sha, wheel["digests"]["sha256"], wheel["filename"])

    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            members = [m for m in zf.namelist() if m.startswith("yt_dlp/")]
            zf.extractall(tmp, members)
        pkg = os.path.join(tmp, "yt_dlp")
        # legacy=True writes foo.pyc next to foo.py, which zipimport can load
        if not compileall.compile_dir(pkg, quiet=1, legacy=True):
            raise SystemExit("compileall failed")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zout:
            for root, dirs, files in os.walk(pkg):
                dirs[:] = [d for d in dirs if d != "__pycache__"]
                for name in sorted(files):
                    if name.endswith(".py"):          # ship bytecode only
                        continue
                    full = os.path.join(root, name)
                    zout.write(full, os.path.relpath(full, tmp))
    print(f"{out}: yt-dlp {version} (python {sys.version.split()[0]}), "
          f"{os.path.getsize(out) / 1048576:.1f} MB, wheel sha256 {digest}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "yt_dlp.zip")
