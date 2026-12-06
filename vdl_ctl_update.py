"""
vdl_ctl_update.py - the update bar and the in-app update on Root: check for
a new version, show it, download the APK (size + SHA-256 checked by
vdl_update), hand it to Android's installer and resume after the "install
unknown apps" settings screen.

v2.9.0 (WP4): moved unchanged from Root in main.py. UpdateMixin is a plain
mixin of Root: the methods run with the same `self` (the Root widget) as
before; it has no state, no __init__ and no Kivy properties of its own.
The update logic itself is unchanged in vdl_update.py and VdlUpdater.java.
"""

import os
import threading

from kivy.app import App
from kivy.clock import Clock, mainthread

import vdl_core as core
import vdl_update
from vdl_android import _JAVA, android_abi, open_url
from vdl_i18n import tr


class UpdateMixin:
    """Root's update bar and in-app update (moved unchanged from main.py)."""

    def _check_update(self):             # background thread
        try:
            info = core.check_for_update(abi=android_abi() if core.IS_ANDROID else None)
            if info:
                self._show_update(info)
        finally:
            if core.IS_ANDROID:                # pyjnius: detach before the thread ends
                try:
                    from jnius import detach
                    detach()
                except Exception:
                    pass

    @mainthread
    def _show_update(self, info):
        self._update = info
        if core.IS_ANDROID and info.get("asset"):
            self.update_text = tr("Update available: VDL {version}  -  tap to update", version=info['version'])
        else:
            self.update_text = tr("Update available: v{version}  -  tap to download", version=info['version'])

    def _updates_dir(self):
        return os.path.join(App.get_running_app().user_data_dir, "updates")

    def open_update(self):
        """Tap on the update bar. Android: download, check and install inside VDL
        (v2.8); desktop: the release page."""
        info = self._update
        if not info:
            return
        if not core.IS_ANDROID or not info.get("asset") or "updater" not in _JAVA:
            open_url(info.get("apk_url") or info["page_url"])
            return
        if self._update_busy:
            return
        ready = getattr(self, "_update_file", None)
        if ready and os.path.exists(ready):
            self._install_update(ready)               # already downloaded and checked
            return
        self._update_busy = True
        self.update_text = tr("Downloading VDL {version}...", version=info['version'])
        threading.Thread(target=self._download_update, args=(info,), daemon=True).start()

    def _download_update(self, info):                 # background thread
        last = [0]

        def progress(done, total):
            pct = int(done * 100 / total) if total else 0
            if pct != last[0]:
                last[0] = pct
                self._update_progress(info["version"], pct, done)
        try:
            path = vdl_update.download(info["asset"], self._updates_dir(), info["version"], progress=progress)
        except vdl_update.UpdateError as e:
            self._update_failed(str(e))
            return
        except Exception as e:
            print("VDL: update download:", repr(e))
            self._update_failed(tr("The update could not be downloaded - try again"))
            return
        self._update_downloaded(path)

    @mainthread
    def _update_progress(self, version, pct, done):
        self.update_text = (tr("Downloading VDL {version}...  {pct}%", version=version, pct=pct) if pct
                            else tr("Downloading VDL {version}...  {size}", version=version,
                                    size=core.human_size(done)))

    @mainthread
    def _update_failed(self, reason):
        self._update_busy = False
        self.say(reason, 8)
        if self._update:
            self._show_update(self._update)

    @mainthread
    def _update_downloaded(self, path):
        self._update_busy = False
        self._update_file = path
        self._install_update(path)

    def _install_update(self, path):
        """Check it is VDL (package, signing key, newer) and hand it to Android."""
        updater, activity = _JAVA["updater"], _JAVA["activity"]
        reason = updater.check(activity, path)
        if reason:
            vdl_update.clean(self._updates_dir())
            self._update_file = None
            self._update_failed(reason)
            return
        if not updater.canInstall(activity):
            self._pending_install = path
            self._sheet(tr("Allow VDL to install its updates"), [
                (tr("Open settings"), lambda: updater.openInstallSettings(activity), "primary"),
                (tr("Not now"), lambda: self._show_update(self._update), "ghost")],
                note=tr("Android asks once: turn on \"Allow from this source\" for VDL, then come back. "
                        "The update then installs over this VDL - your Library, history and settings stay."))
            self.update_text = tr("Update ready - allow installs for VDL, then come back")
            return
        self._pending_install = None
        self.update_text = tr("Installing the update - confirm with Update if Android asks")
        updater.install(activity, path)
        self._update_watch = Clock.schedule_interval(self._watch_install, 1)

    def _watch_install(self, dt):
        status = str(_JAVA["updater"].status or "")
        if status.startswith("failure"):
            Clock.unschedule(self._update_watch)
            reason = status.split(":", 1)[1] if ":" in status else ""
            self._update_failed(tr("Update cancelled") if reason == "cancelled"
                                else tr("Android could not install the update")
                                + (f" ({reason})" if reason else ""))
        elif status == "success":
            Clock.unschedule(self._update_watch)
            self.update_text = tr("Updated - please reopen VDL")

    def resume_update(self):
        """Back from Android's settings: install if VDL may now install apps."""
        path = getattr(self, "_pending_install", None)
        if path and os.path.exists(path) and _JAVA["updater"].canInstall(_JAVA["activity"]):
            self._install_update(path)
