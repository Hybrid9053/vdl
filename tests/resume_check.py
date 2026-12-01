"""
Real-network check that each download method continues after Pause instead of
starting over (the methods marked True in vdl_core.METHOD_RESUMES).

    python tests/resume_check.py [ytdlp] [aria2-file] [ytdlp-turbo] [torrent]

For every method: download once without interruption (reference), then again
with Pause at ~40 % and Resume from the history item. It passes when
  * the resumed download starts from the bytes it already had (not from 0),
  * the finished file is byte-identical to the reference (SHA-256),
  * the history item went  ... -> paused -> queued -> ... -> done.
Torrents are not downloaded to the end (a whole ISO); they pass when the
resumed download continues from the data it already had - aria2 verifies every
piece against the torrent's hashes, so continuing cannot corrupt the file.
Not part of the offline unit tests (needs internet, takes a few minutes).
"""

import hashlib
import os
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["VDL_NO_FFMPEG"] = "1"      # single files, so results can be compared byte for byte
import vdl_core as core  # noqa: E402
import vdl_store as st  # noqa: E402

FILE_URL = "https://download.blender.org/peach/trailer/trailer_1080p.mov"     # 30.8 MB, Range support
YOUTUBE_URL = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"                  # Big Buck Bunny
TORRENT_URL = ("https://cdimage.debian.org/debian-cd/current/amd64/bt-cd/"
               "debian-13.8.0-amd64-netinst.iso.torrent")

CASES = {
    #  name           url          manager options                      quality
    "ytdlp":        (FILE_URL,    dict(use_aria2=False, turbo=False), "best"),
    "aria2-file":   (FILE_URL,    dict(use_aria2=True, turbo=False),  "best"),
    "ytdlp-turbo":  (YOUTUBE_URL, dict(use_aria2=False, turbo=True),  "480"),
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def manager(folder, store, opts, quality, on_update=None):
    return core.DownloadManager(os.path.join(folder, "out"), quality=quality, jobs=1, archive=False,
                                store=store, state_dir=os.path.join(folder, "state"),
                                on_update=on_update, **opts)


def check(name, url, opts, quality, ref_cache):
    print(f"\n== {name}")
    work = tempfile.mkdtemp(prefix=f"vdl-resume-{name}-")
    try:
        # 1. reference (uninterrupted), shared by methods downloading the same file
        if url not in ref_cache:
            ref_dir = os.path.join(work, "ref")
            store = st.Store(os.path.join(ref_dir, "vdl.db"))
            job = manager(ref_dir, store, opts, quality).run([url])[0]
            store.close()
            if job.status != core.DONE:
                return False, f"reference download failed: {job.error}"
            ref_cache[url] = (sha256(job.filepath), os.path.getsize(job.filepath))
        ref_hash, ref_size = ref_cache[url]

        # 2. interrupted: pause at ~40 %
        run_dir = os.path.join(work, "run")
        store = st.Store(os.path.join(run_dir, "vdl.db"))

        def pause_at_40(job):
            if job.status == core.WORKING and job.total and job.percent >= 40 and not job.pause_requested:
                job.pause_requested = job.stop_requested = True
        job = manager(run_dir, store, opts, quality, pause_at_40).run([url])[0]
        if job.status != core.PAUSED:
            return False, f"expected paused, got {job.status} ({job.error})"
        item = store.get(job.item_id)
        paused_bytes = item["bytes_done"]
        print(f"   paused at {item['bytes_done']}/{item['bytes_total']} bytes, method={item['method']}")
        if item["method"] != name:
            return False, f"method used was {item['method']}, not {name}"

        # 3. resume the same history item
        first = []

        def note_first(job):
            if job.status == core.WORKING and job.downloaded and not first:
                first.append(job.downloaded)
        job = manager(run_dir, store, opts, quality, note_first).run([item])[0]
        if job.status != core.DONE:
            return False, f"resume failed: {job.status} {job.error}"
        size, digest = os.path.getsize(job.filepath), sha256(job.filepath)
        states = [e["to_state"] for e in store.events(job.item_id)]
        store.close()
        print(f"   resumed from {first[0] if first else '?'} bytes; file {size} bytes")
        if not first or first[0] < paused_bytes * 0.8:
            return False, f"started again from {first[0] if first else 0}, had {paused_bytes}"
        if (digest, size) != (ref_hash, ref_size):
            return False, "finished file differs from the uninterrupted download"
        if states[-5:] != [st.PAUSED, st.QUEUED, st.STARTING, st.DOWNLOADING, st.DONE]:
            return False, f"unexpected history: {states}"
        return True, f"continued from {first[0]}/{size} bytes, file identical"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_torrent():
    print("\n== torrent")
    work = tempfile.mkdtemp(prefix="vdl-resume-torrent-")
    try:
        store = st.Store(os.path.join(work, "vdl.db"))
        target = 15 * 1024 * 1024

        def pause_early(job):
            if job.downloaded >= target and not job.pause_requested:
                job.pause_requested = job.stop_requested = True
        job = manager(work, store, {}, "best", pause_early).run([TORRENT_URL])[0]
        if job.status != core.PAUSED:
            return False, f"expected paused, got {job.status} ({job.error})"
        item = store.get(job.item_id)
        had = item["bytes_done"]
        print(f"   paused at {had} bytes, method={item['method']}")
        seen = []

        def watch(job):
            if job.downloaded and job.status == core.WORKING:
                seen.append(job.downloaded)
                if job.downloaded >= had + 10 * 1024 * 1024:
                    job.stop_requested = True          # enough: stop (cancel) the rest
        m = manager(work, store, {}, "best", watch)
        threading.Timer(600, m.cancel).start()
        m.run([item])
        store.close()
        if not seen:
            return False, "no progress after resume"
        print(f"   first progress after resume: {seen[0]} bytes; reached {seen[-1]}")
        if seen[0] < had * 0.8:
            return False, f"started again from {seen[0]}, had {had}"
        return True, f"continued from {seen[0]} bytes (had {had}); pieces checked by aria2"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(names):
    names = names or list(CASES) + ["torrent"]
    results, refs = {}, {}
    for name in names:
        t = time.time()
        if name == "torrent":
            ok, msg = check_torrent()
        else:
            ok, msg = check(name, *CASES[name], refs)
        results[name] = ok
        print(f"   {'PASS' if ok else 'FAIL'} ({time.time() - t:.0f} s): {msg}")
    print("\nSummary:", ", ".join(f"{n}={'PASS' if ok else 'FAIL'}" for n, ok in results.items()))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
