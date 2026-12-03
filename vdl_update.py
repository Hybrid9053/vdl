"""
vdl_update.py - in-app updates (v2.8).

Open VDL -> "Update available" -> tap -> VDL downloads the APK for this phone
from the GitHub release, checks its size and the SHA-256 that GitHub
publishes for it, and hands it to Android's installer (VdlUpdater.java,
which also checks package name, signing certificate and version). Android
then updates VDL in place: settings, history and Library stay.

Nothing here needs Kivy, so it is tested anywhere (tests/test_update.py).
"""

import hashlib
import os
import re
import urllib.request

CHUNK = 256 * 1024
MAX_APK = 200 * 1024 * 1024          # far above VDL's ~65 MB: anything bigger is not VDL


class UpdateError(Exception):
    """A short reason for the user ("The download was interrupted - try again")."""


def release_asset(assets, abi=None):
    """
    The APK for this phone from a release's asset list: this CPU type's APK,
    else the all-devices APK, else any APK -> {"name", "url", "size", "sha256"}
    (sha256 from GitHub's "digest", None when the release has none), or None.
    """
    apks = [a for a in assets or [] if str(a.get("name", "")).endswith(".apk")]
    chosen = None
    for wanted in ([f"-{abi}.apk"] if abi else []) + ["-all-devices.apk"]:
        chosen = next((a for a in apks if a["name"].endswith(wanted)), None)
        if chosen:
            break
    chosen = chosen or (apks[0] if apks else None)
    if not chosen or not chosen.get("browser_download_url"):
        return None
    digest = str(chosen.get("digest") or "")
    sha = digest[7:].lower() if digest.lower().startswith("sha256:") else None
    if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
        sha = None
    size = chosen.get("size")
    return {"name": chosen["name"], "url": chosen["browser_download_url"],
            "size": size if isinstance(size, int) and size > 0 else None, "sha256": sha}


def file_name(version):
    return f"VDL-v{re.sub(r'[^0-9A-Za-z.-]', '', str(version))}.apk"


def download(asset, folder, version, progress=None, cancelled=None, opener=None, timeout=30):
    """
    Download the release APK into `folder` and check it. Returns the path.
    progress(done_bytes, total_bytes) is called while downloading;
    cancelled() -> True stops it. Raises UpdateError with a plain reason.
    The file only gets its final name once size and SHA-256 match.
    """
    if not asset or not str(asset.get("url", "")).startswith("https://"):
        raise UpdateError("No update file for this phone in the release")
    os.makedirs(folder, exist_ok=True)
    final = os.path.join(folder, file_name(version))
    part = final + ".part"
    expected = asset.get("size")
    opener = opener or _open
    digest = hashlib.sha256()
    done = 0
    try:
        with opener(asset["url"], timeout) as response, open(part, "wb") as out:
            total = expected or int(response.headers.get("Content-Length") or 0) or None
            while True:
                if cancelled and cancelled():
                    raise UpdateError("Update cancelled")
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                done += len(chunk)
                if done > MAX_APK or (expected and done > expected):
                    raise UpdateError("The update file is larger than expected")
                digest.update(chunk)
                out.write(chunk)
                if progress:
                    progress(done, total)
    except UpdateError:
        _remove(part)
        raise
    except OSError as e:
        _remove(part)
        if getattr(e, "errno", None) == 28:
            raise UpdateError("Not enough free storage for the update") from e
        raise UpdateError("The download was interrupted - check your connection and try again") from e
    if expected and done != expected:
        _remove(part)
        raise UpdateError("The download was incomplete - try again")
    if asset.get("sha256") and digest.hexdigest() != asset["sha256"]:
        _remove(part)
        raise UpdateError("The downloaded update is damaged (checksum mismatch) - try again")
    os.replace(part, final)
    return final


def clean(folder, keep=None):
    """Remove old update files (after an update, or a cancelled one)."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        if keep and os.path.abspath(path) == os.path.abspath(keep):
            continue
        if name.endswith((".apk", ".apk.part")):
            _remove(path)


def _open(url, timeout):
    import vdl_core
    request = urllib.request.Request(url, headers={"User-Agent": f"VDL/{vdl_core.__version__}"})
    return urllib.request.urlopen(request, timeout=timeout, context=vdl_core.ssl_context())


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
