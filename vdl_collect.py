"""
vdl_collect.py - Collect ("Dropzone" + "Sense"): links waiting for a decision.

Links added for preview become 'pending' history items. Two background
threads read each link (vdl_sense.probe): title, site, length, thumbnail,
qualities with sizes. A playlist becomes one pending item per video. A video
that is already in the Library is marked as a duplicate. "Get" hands the
item (with its chosen quality) to the download engine; pending items survive
restarts and are read again if they had not been read yet.
"""

import os
import queue
import threading

import vdl_core as core
import vdl_sense
import vdl_store as st


class Collector:
    def __init__(self, store, thumbs_dir, on_change=None, probe=None, workers=2):
        self.store = store
        self.thumbs_dir = thumbs_dir
        self.on_change = on_change or (lambda: None)
        self.probe = probe or vdl_sense.probe
        self._queue = queue.Queue()
        self._queued = set()
        self._lock = threading.Lock()
        self._workers = workers
        self._threads = []

    # ----- public
    def start(self):
        """Start the readers; links collected earlier but not read yet are read now."""
        for _ in range(self._workers):
            t = threading.Thread(target=self._work, daemon=True)
            t.start()
            self._threads.append(t)
        pending = self.store.pending()
        for item in pending:
            if not (item.get("meta") or {}).get("probed"):
                self._enqueue(item["id"])
        self._prune_thumbs({i["id"] for i in pending})
        return self

    def _prune_thumbs(self, keep):
        """Thumbnails are only needed while a link waits in Collect."""
        try:
            names = os.listdir(self.thumbs_dir)
        except OSError:
            return
        for name in names:
            stem = name.split(".")[0]
            if stem.isdigit() and int(stem) not in keep:
                try:
                    os.remove(os.path.join(self.thumbs_dir, name))
                except OSError:
                    pass

    def add(self, urls, quality="best"):
        """Collect links for preview. Returns (added, already_collected)."""
        added, existing = 0, 0
        for url in urls:
            if self.store.find_pending(url):
                existing += 1
                continue
            item_id = self.store.create_item(url, state=st.PENDING, quality=quality,
                                             kind="torrent" if core.vdl_torrent.is_torrent_link(url) else "unknown",
                                             meta={"probed": False})
            self._enqueue(item_id)
            added += 1
        if added:
            self.on_change()
        return added, existing

    def items(self):
        """Links waiting in Collect: pending, and not kept for later in the Plan
        (v3.0 Phase 2: "Later" moves a link to Plan > Up next - one link, one place)."""
        planned = self.store.planned_ids()
        return [i for i in self.store.pending() if i["id"] not in planned]

    def set_quality(self, item_id, quality):
        if quality in core.QUALITIES:
            self.store.update(item_id, quality=quality)
            self.on_change()

    def remove(self, *item_ids):
        for item_id in item_ids:
            self._remove_thumb(item_id)
        self.store.delete(*item_ids)
        self.on_change()

    def ready(self, item_ids=None):
        """Pending items to hand to the engine (all when item_ids is None)."""
        items = self.items()
        if item_ids is not None:
            wanted = set(item_ids)
            items = [i for i in items if i["id"] in wanted]
        return items

    def retry(self, item_id):
        """Read a link again (e.g. after an error)."""
        item = self.store.get(item_id)
        if item and item["state"] == st.PENDING:
            meta = dict(item.get("meta") or {}, probed=False, error=None)
            self.store.update(item_id, meta=meta)
            self._enqueue(item_id)
            self.on_change()

    def thumb_path(self, item_id):
        return os.path.join(self.thumbs_dir, f"{item_id}.jpg")

    # ----- workers
    def _enqueue(self, item_id):
        with self._lock:
            if item_id in self._queued:
                return
            self._queued.add(item_id)
        self._queue.put(item_id)

    def _work(self):
        while True:
            item_id = self._queue.get()
            try:
                self._read(item_id)
            except Exception as e:                     # never let one link stop the readers
                print("VDL: collect:", e)
            finally:
                with self._lock:
                    self._queued.discard(item_id)
                self.on_change()

    def _read(self, item_id):
        item = self.store.get(item_id)
        if not item or item["state"] != st.PENDING:
            return                                     # removed or started meanwhile
        result = self.probe(item["url"])
        if self.store.get(item_id) is None:
            return
        if result.get("kind") == "playlist" and result.get("entries"):
            return self._expand(item, result)
        self._apply(item, result)

    def _apply(self, item, result, thumb_url=None):
        meta = {"probed": True, "kind": result.get("kind"), "error": result.get("error"),
                "qualities": result.get("qualities") or [],
                "subtitles": result.get("subtitles") or {"uploader": {}, "auto": {}, "translated": {}}}
        fields = {}
        for key, column in (("title", "title"), ("site", "site"), ("uploader", "uploader"),
                            ("duration", "duration_s"), ("thumbnail", "thumbnail_url")):
            if result.get(key):
                fields[column] = result[key]
        kind = result.get("kind")
        if kind == "torrent":
            fields["kind"], fields["category"] = "torrent", "Torrents"
        elif kind in ("video", "live"):
            fields["kind"] = "video"
        source = st.source_key(result.get("extractor"), result.get("video_id"))
        if source:
            fields["source_key"] = source
            done = [d for d in self.store.find_done(source) if d.get("file_path")
                    and os.path.exists(d["file_path"])]
            if done:
                meta["duplicate"] = {"id": done[0]["id"], "file_path": done[0]["file_path"]}
        offered = {q["key"] for q in meta["qualities"]}
        if offered and item.get("quality") not in offered:
            fields["quality"] = "best"                 # e.g. 1080p asked, video only has 720p
        thumb = vdl_sense.download_thumbnail(thumb_url or result.get("thumbnail"), self.thumb_path(item["id"]))
        if thumb:
            meta["thumb"] = thumb
        self.store.update(item["id"], meta=meta, **fields)

    def _expand(self, item, result):
        """A playlist: one pending item per video (titles and lengths from the list)."""
        planned = self._planned(item["id"])      # (v3.0 Phase 2) saved for later: its videos stay in the Plan
        for entry in result["entries"]:
            known = self.store.find_pending(entry["url"])
            if known:
                if planned:
                    self.store.plan_add(known["id"], added_at=planned["added_at"])
                continue
            new_id = self.store.create_item(
                entry["url"], state=st.PENDING, quality=item.get("quality") or "best",
                title=entry.get("title"), duration_s=entry.get("duration"),
                site=result.get("site"), kind="video",
                meta={"probed": True, "kind": "video", "qualities": [],
                      "playlist": result.get("title")})
            if planned:
                self.store.plan_add(new_id, added_at=planned["added_at"])
            thumb = vdl_sense.download_thumbnail(entry.get("thumbnail"), self.thumb_path(new_id))
            if thumb:
                item_meta = dict(self.store.get(new_id)["meta"], thumb=thumb)
                self.store.update(new_id, meta=item_meta)
            self.on_change()
        self._remove_thumb(item["id"])
        self.store.delete(item["id"])

    def _planned(self, item_id):
        try:
            return self.store.plan_get(item_id)
        except Exception:                          # (a history without the Plan: nothing planned)
            return None

    def _remove_thumb(self, item_id):
        try:
            os.remove(self.thumb_path(item_id))
        except OSError:
            pass
