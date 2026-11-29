#!/usr/bin/env python3
"""
Build yt_dlp.zip for the Android app: the newest yt-dlp from PyPI, checksum
verified, compiled to bytecode and packed as ONE zip file. Python imports it
directly from the zip (zipimport), which installs much smaller than ~1000
loose files. Run it with the same Python minor version as the app (3.14),
e.g. inside the kivy/buildozer Docker image (see tools/prepare_android.sh).
"""
import compileall
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile

OUT = sys.argv[1] if len(sys.argv) > 1 else "yt_dlp.zip"

with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=60) as r:
    meta = json.load(r)
version = meta["info"]["version"]
wheel = next(u for u in meta["urls"] if u["packagetype"] == "bdist_wheel"
             and u["filename"].endswith("-py3-none-any.whl"))
with urllib.request.urlopen(wheel["url"], timeout=300) as r:
    data = r.read()
digest = hashlib.sha256(data).hexdigest()
if digest != wheel["digests"]["sha256"]:
    sys.exit(f"checksum mismatch for {wheel['filename']}: {digest}")

with tempfile.TemporaryDirectory() as tmp:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        members = [m for m in zf.namelist() if m.startswith("yt_dlp/")]
        zf.extractall(tmp, members)
    pkg = os.path.join(tmp, "yt_dlp")
    # legacy=True writes foo.pyc next to foo.py, which zipimport can load
    if not compileall.compile_dir(pkg, quiet=1, legacy=True):
        sys.exit("compileall failed")
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for root, dirs, files in os.walk(pkg):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in sorted(files):
                if name.endswith(".py"):          # ship bytecode only
                    continue
                full = os.path.join(root, name)
                out.write(full, os.path.relpath(full, tmp))
print(f"{OUT}: yt-dlp {version} (python {sys.version.split()[0]}), "
      f"{os.path.getsize(OUT) / 1048576:.1f} MB")
