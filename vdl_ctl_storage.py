"""
vdl_ctl_storage.py - data safety on Root (v3.0 Phase 1): Library backup and
restore, deleting a download's file, and the storage line in Settings.

The work is done by Kivy-free modules (vdl_backup.py, vdl_storage.py); this
mixin only asks, explains and reports, with VDL's existing sheets and
messages. StorageMixin is a plain mixin of Root like the others: no state,
no __init__ and no Kivy properties of its own.
"""

import os
import sys
import threading
import time

from kivy.app import App
from kivy.clock import Clock

import vdl_backup
import vdl_core as core
import vdl_files
import vdl_storage
import vdl_thumbs
from vdl_android import android_public_dir
from vdl_i18n import tr


def _size(n):
    return core.human_size(n) if n else "0 B"


def _in_background(work, done):
    """Run work() on a thread; done(result, error) on the main thread."""
    def run():
        try:
            result, error = work(), None
        except Exception as e:                 # (reported to the user by done)
            result, error = None, e
        Clock.schedule_once(lambda dt: done(result, error), 0)
    threading.Thread(target=run, daemon=True).start()


class StorageMixin:
    """Root's Library backup / restore, file deletion and storage figures (v3.0 Phase 1)."""

    # ----- where things are
    def _settings_file(self):
        return os.path.join(App.get_running_app().user_data_dir, "settings.json")

    def _backup_dir(self):
        """Where backups are saved. Android: Download/VDL backups - a folder this installation
        makes itself, so backups stay when VDL is uninstalled, can be shared and are found
        with the system file picker (Download/VDL may belong to an earlier installation).
        Desktop: the VDL backups folder in the download folder."""
        if core.IS_ANDROID:
            try:
                public = android_public_dir()          # Download/VDL
            except Exception:
                public = None
            if public:
                return os.path.join(os.path.dirname(os.path.abspath(public)), vdl_backup.BACKUP_FOLDER)
        return vdl_backup.backup_folder(self.folder)

    def _app_backup_dir(self):
        """Android only, when Download can't be used: VDL's own folder (deleted on uninstall)."""
        return vdl_backup.backup_folder(self.folder)

    def _backup_dir_is_temporary(self, path):
        """Android: a backup in VDL's own app folder is deleted when VDL is uninstalled,
        and Android can't share it (the media index never lists that folder)."""
        if not core.IS_ANDROID:
            return False
        return os.path.abspath(os.path.dirname(path)) != os.path.abspath(self._backup_dir())

    def _backup_where(self, folder):
        """The backup folder as the user knows it."""
        if core.IS_ANDROID and os.path.abspath(folder) == os.path.abspath(self._backup_dir()):
            return "Download/" + vdl_backup.BACKUP_FOLDER
        return folder

    # ----- backup
    def backup_library(self):
        if self.history is None:
            self.say(tr("Your Library can't be opened right now, so it can't be backed up"))
            return
        self.say(tr("Backing up your Library..."))
        history, folder, settings = self.history, self._backup_dir(), self._settings_file()
        fallback = self._app_backup_dir() if core.IS_ANDROID else None
        platform = "android" if core.IS_ANDROID else sys.platform

        def work():
            try:
                return vdl_backup.export_library(history, folder, settings, core.__version__, platform)
            except vdl_backup.BackupError as e:
                if fallback is None or e.code == "no-space" or os.path.abspath(fallback) == os.path.abspath(folder):
                    raise
                print("VDL: could not save the backup in Download, using VDL's own folder:", repr(e))
                return vdl_backup.export_library(history, fallback, settings, core.__version__, platform)
        _in_background(work, self._backup_done)

    def _backup_done(self, result, error):
        if error is not None:
            print("VDL: backup failed:", repr(error))
            code = getattr(error, "code", "failed")
            note = {"no-space": tr("There isn't enough free space to save the backup. Free some space "
                                   "and try again."),
                    "not-writable": tr("VDL isn't allowed to save files in {folder}.",
                                       folder=self._backup_where(self._backup_dir()))}.get(
                code, tr("Nothing was changed. Please try again."))
            self._sheet(tr("The backup could not be made"), [(tr("OK"), lambda: None, "primary")], note=note)
            return
        counts, path = result["counts"], result["path"]
        temporary = self._backup_dir_is_temporary(path)
        note = tr("Saved as {name} ({size}) in {where}.", name=os.path.basename(path),
                  size=_size(result["size"]), where=self._backup_where(os.path.dirname(path)))
        note += "\n\n" + tr("Included: {items} downloads and history entries, {spaces} Spaces, your Plan "
                            "(Continue, Up next, Done), playback positions, subtitle choices and your "
                            "settings.",
                            items=counts["items"], spaces=counts["spaces"])
        note += "\n" + tr("Not included: the downloaded files themselves (videos, music and other files) "
                          "and Library pictures.")
        if temporary:
            note += "\n\n" + tr("Android didn't let VDL save it in Download, so it is in VDL's own folder. "
                                "Android deletes that folder if VDL is uninstalled.")
        else:
            note += "\n\n" + tr("Keep a copy somewhere safe, such as another device or a memory card. "
                                "VDL never uploads it.")
        buttons = [] if temporary else [(tr("Share") if core.IS_ANDROID else tr("Show in folder"),
                                         lambda: self._open_backup(path), "ghost")]
        buttons.append((tr("OK"), lambda: None, "primary"))
        self._sheet(tr("Library backed up"), buttons, note=note)
        self.refresh_storage_info()

    def _open_backup(self, path):
        try:
            if core.IS_ANDROID:
                vdl_files.share_file(path)
            else:
                vdl_files.show_in_folder(path)
        except Exception as e:
            print("VDL: could not open the backup:", repr(e))
            self.say(tr("Could not open the file"))

    # ----- restore
    def restore_library(self):
        if self.history is None:
            self.say(tr("Your Library can't be opened right now, so nothing can be restored"))
            return
        safe = tr("Restoring adds the backup's downloads to your Library. Nothing in your Library is "
                  "removed or changed.")
        if core.IS_ANDROID:
            self._sheet(tr("Restore from a backup"), [
                (tr("Choose a backup file"), self._pick_backup, "primary"),
                (tr("Cancel"), lambda: None, "ghost")],
                note=tr("Choose a VDL backup file (VDL-library-...zip). VDL saves them in "
                        "Download > VDL backups. If the file picker doesn't show it (for example after "
                        "VDL was reinstalled), open the picker's menu, choose your phone's storage, then "
                        "Download > VDL backups.") + "\n\n" + safe)
            return
        folder = self._backup_dir()
        backups = vdl_backup.list_backups(folder)
        buttons = [(f"{b['name']}  -  {_size(b['size'])}", lambda b=b: self._check_backup(b["path"]), "ghost")
                   for b in backups[:10]]
        buttons.append((tr("Cancel"), lambda: None, "ghost"))
        note = (tr("Choose a backup from {folder}. To restore a backup made somewhere else, copy the file "
                   "into that folder first.", folder=folder) if backups else
                tr("No backups found in {folder}. To restore a backup made somewhere else, copy the file "
                   "into that folder first.", folder=folder))
        self._sheet(tr("Restore from a backup"), buttons, note=note + "\n\n" + safe)

    def _pick_backup(self):
        def picked(path, name, problem=None):
            if problem:
                self.say(problem, 8)
            elif path:
                self._check_backup(path, picked=True)
        vdl_files.pick_file(picked, "*/*", limit=vdl_backup.MAX_BACKUP_BYTES,
                            too_large=tr("That file is too large to be a VDL backup"))

    def _forget_picked(self, path, picked):
        if picked:
            vdl_files.discard_picked(path)          # VDL's temporary copy of the picked file (Android)

    def _check_backup(self, path, picked=False):
        self.say(tr("Checking the backup..."))
        history = self.history

        def work():
            backup = vdl_backup.read_backup(path)
            return backup, vdl_backup.plan_restore(history, backup)

        def done(result, error):
            if error is not None:
                self._forget_picked(path, picked)
                self._restore_problem(error)
                return
            self._confirm_restore(path, picked, *result)
        _in_background(work, done)

    def _restore_problem(self, error):
        print("VDL: restore refused:", repr(error))
        code = getattr(error, "code", "failed")
        note = {
            "unreadable": tr("VDL couldn't open that file."),
            "not-zip": tr("That file isn't a VDL Library backup."),
            "not-vdl": tr("That file isn't a VDL Library backup."),
            "too-large": tr("That file is too large to be a VDL Library backup."),
            "newer": tr("This backup was made by a newer version of VDL. Update VDL, then restore it."),
            "damaged": tr("This backup is damaged or incomplete, so it can't be used."),
        }.get(code, tr("Something went wrong while restoring."))
        self._sheet(tr("Can't restore this backup"), [(tr("OK"), lambda: None, "primary")],
                    note=note + " " + tr("Nothing in your Library was changed."))

    def _confirm_restore(self, path, picked, backup, plan):
        manifest = backup["manifest"]
        made = manifest.get("created_at_ts")
        when = time.strftime("%d %b %Y, %H:%M", time.localtime(made)) if made else "?"
        counts = manifest.get("counts") or {}
        lines = [tr("Backup made {when} with VDL {version}: {items} downloads and history entries, "
                    "{spaces} Spaces.", when=when, version=manifest.get("app_version") or "?",
                    items=counts.get("items", 0), spaces=counts.get("spaces", 0))]
        adds = plan["added"] or plan["spaces_added"] or plan["memberships_added"] or plan["playback_added"] \
            or plan["subtitles_added"] or plan.get("plan_added")
        if not adds:
            self._forget_picked(path, picked)
            self._sheet(tr("Nothing to restore"), [(tr("OK"), lambda: None, "primary")],
                        note=lines[0] + "\n\n" + tr("Everything in this backup is already in your Library."))
            return
        lines.append(tr("Restoring adds {added} to your Library.", added=plan["added"]) + (
            " " + tr("{already} already there are skipped.", already=plan["already"]) if plan["already"] else ""))
        if plan["removed_since"]:
            lines.append(tr("{n} you removed from the Library after this backup was made stay removed.",
                            n=plan["removed_since"]))
        if plan["missing_files"]:
            lines.append(tr("{n} will show \"file was deleted or moved\": backups don't contain the files "
                            "themselves, and these files are not on this device.", n=plan["missing_files"]))
        if plan["interrupted"]:
            lines.append(tr("{n} unfinished downloads come back as failed - tap Retry to download them.",
                            n=plan["interrupted"]))
        if plan["spaces_added"]:
            lines.append(tr("{n} new Spaces are added; Spaces with the same name are combined.",
                            n=plan["spaces_added"]))
        if plan.get("plan_added"):
            lines.append(tr("{n} go back into your Plan (Continue, Up next, Done).", n=plan["plan_added"]))
        lines.append(tr("Nothing in your Library is removed or changed, and your settings stay as they are. "
                        "VDL saves a copy of your current Library first."))
        chosen = []

        def go():
            chosen.append(1)
            self._do_restore(path, picked, backup)
        self._sheet(tr("Restore this backup?"), [(tr("Restore"), go, "primary"),
                                                 (tr("Cancel"), lambda: None, "ghost")],
                    note="\n\n".join(lines),
                    on_dismiss=lambda: None if chosen else self._forget_picked(path, picked))

    def _do_restore(self, path, picked, backup):
        self.say(tr("Restoring..."))
        history = self.history

        def done(result, error):
            self._forget_picked(path, picked)
            if error is not None:
                self._restore_problem(error)
                return
            self.say(tr("Restored: {n} added to your Library", n=result["added"]), 8)
            self._search_now()
            self.refresh_storage_info()
        _in_background(lambda: vdl_backup.restore(history, backup), done)

    # ----- deleting a download's file
    def confirm_delete_file(self, key):
        entry = self.library_items.get(key)
        if not isinstance(entry, dict) or self.history is None:
            return
        path = entry.get("file_path")
        torrent = entry.get("category") == "Torrents" or entry.get("kind") == "torrent"
        real, reason = vdl_storage.check_deletable(path, self._download_folders()[0], torrent)
        if reason == "missing":
            self.say(tr("The file was already deleted or moved"))
            self._mark_missing(entry)
            return
        if real is None:
            self._sheet(tr("VDL can't delete this file"), [
                (tr("Remove from Library"), lambda: self._act(key, "Remove"), "ghost"),
                (tr("OK"), lambda: None, "primary")],
                note=tr("VDL only deletes files inside its own download folder, so nothing else on your "
                        "device can be deleted by mistake. You can remove the entry from your Library and "
                        "delete the file yourself."))
            return
        size = vdl_storage.size_of(real)
        what = tr("This folder and everything in it") if os.path.isdir(real) else tr("This file")
        note = tr("{what} will be deleted from your device and removed from your Library. This can't be "
                  "undone.", what=what) + f"\n\n{os.path.basename(real)}  -  {_size(size)}"
        self._confirm_danger(tr("Delete permanently?"), note, tr("Delete file"),
                             lambda: self._delete_file(entry, torrent))

    def _delete_file(self, entry, torrent):
        roots = self._download_folders()[0]
        try:
            own = [s["path"] for s in self.history.item_subtitles(entry["id"])
                   if s.get("match") != "hidden" and s.get("kind") != "embedded"]
        except Exception:
            own = []

        def done(result, error):
            if error is not None or result.status in ("refused", "failed"):
                print("VDL: could not delete the file:", repr(error or result))
                reason = getattr(result, "reason", "")
                if reason == "permission" and core.IS_ANDROID:
                    note = tr("Android didn't let VDL delete this file - it was probably saved by an earlier "
                              "installation of VDL. Delete it in your Files app (Download > VDL).")
                elif reason == "partly":
                    note = tr("Some of the files could not be deleted.")
                else:
                    note = tr("The file could not be deleted.")
                self._sheet(tr("Not deleted"), [(tr("OK"), lambda: None, "primary")],
                            note=note + " " + tr("The entry stays in your Library."))
                return
            try:
                self.history.remove_from_library(entry["id"])
            except Exception as e:
                print("VDL: could not update history:", e)
            picture = vdl_thumbs.usable(entry.get("library_thumb"))
            if picture:                             # VDL's own small picture
                try:
                    os.remove(picture)
                except OSError:
                    pass
            self.say(tr("File deleted ({size} freed) and removed from your Library", size=_size(result.freed))
                     if result.status == "deleted" else tr("Removed from the Library (the file was already gone)"))
            self._sidecars, self._hidden_subs = {}, None
            self._search_now()
        _in_background(lambda: vdl_storage.delete_media(entry.get("file_path"), roots, torrent, own), done)

    # ----- Settings > Storage
    def refresh_storage_info(self):
        label = self.ids.get("storage_info")
        if label is None:
            return
        history, folders, backups = self.history, self._download_folders()[0], self._backup_dir()

        def work():
            rows = history.storage_rows() if history is not None else []
            return vdl_storage.summary(rows, folders, backups)

        def done(s, error):
            if error is not None:
                print("VDL: could not measure storage:", repr(error))
                label.text = ""
                return
            free = _size(s["free"]) if s["free"] is not None else tr("unknown")
            lines = [tr("Downloads: {files} file{s}, {size}  -  Free space: {free}", files=s["files"],
                        s="s" if s["files"] != 1 else "", size=_size(s["bytes"]), free=free)]
            if s["partial_count"]:
                lines.append(tr("Unfinished downloads: {n}  -  partly downloaded files: {size}",
                                n=s["unfinished"], size=_size(s["partial_bytes"])))
            elif s["unfinished"]:
                lines.append(tr("Unfinished downloads: {n}", n=s["unfinished"]))
            if s["missing"]:
                lines.append(tr("Entries whose file was deleted or moved: {n}", n=s["missing"]))
            if s["backups"]:
                lines.append(tr("Library backups: {n} ({size})", n=s["backups"], size=_size(s["backup_bytes"])))
            label.text = "\n".join(lines)
        _in_background(work, done)
