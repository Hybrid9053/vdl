# Buildozer configuration for the VDL Android app.
# Build with Docker (no local SDK setup needed):
#   ./build-apk.sh            (signed release APK, see README "Releasing")
# or a quick debug build (temporary key - cannot update an installed release):
#   docker run --rm -v "$HOME/.buildozer":/home/user/.buildozer \
#       -v "$PWD":/home/user/hostcwd kivy/buildozer android debug
# The APK appears in ./bin/

[app]

# App name shown under the icon
title = VDL

# Package id becomes org.vdlapp.vdl
package.name = vdl
package.domain = org.vdlapp

source.dir = .
source.include_exts = py,png
source.exclude_dirs = tests, bin, .venv, venv, .github, .buildozer, docs, screenshots, android_res
source.exclude_patterns = vdl.py

# Version is read from vdl_core.py (__version__ = "x.y.z")
version.regex = __version__ = ['"](.*)['"]
version.filename = %(source.dir)s/vdl_core.py

# yt-dlp is pure Python; certifi gives it up-to-date HTTPS certificates
requirements = python3,kivy,pyjnius,android,yt-dlp,certifi,sqlite3,openssl

icon.filename = %(source.dir)s/assets/icon.png
presplash.filename = %(source.dir)s/assets/presplash.png
android.presplash_color = #0F1115

orientation = portrait
fullscreen = 0

# Storage permissions are only needed (and only requested) on Android 10 and older.
android.permissions = android.permission.INTERNET, android.permission.ACCESS_NETWORK_STATE, android.permission.WAKE_LOCK, (name=android.permission.WRITE_EXTERNAL_STORAGE;maxSdkVersion=29), (name=android.permission.READ_EXTERNAL_STORAGE;maxSdkVersion=32)

android.minapi = 24
android.accept_sdk_license = True

# Appear in Android's "Share" menu for links; reuse the open app when sharing
android.manifest.intent_filters = android_res/intent_filters.xml
android.manifest.launch_mode = singleTask

# ARM 64/32-bit = every Android phone; x86_64 = Intel phones, Chromebooks, emulators
android.archs = arm64-v8a, armeabi-v7a, x86_64
android.allow_backup = True
android.debug_artifact = apk
# Release builds produce an installable APK (not an .aab bundle)
android.release_artifact = apk

[buildozer]
log_level = 2
warn_on_root = 1
