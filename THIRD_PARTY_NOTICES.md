# Third-party software

VDL itself is MIT-licensed (see [LICENSE](LICENSE)). It uses or ships the
following software, each under its own license.

| Component | Used for | License | Source |
|-----------|----------|---------|--------|
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | extracting and downloading videos | Unlicense (public domain) | https://github.com/yt-dlp/yt-dlp |
| [aria2](https://aria2.github.io) 1.37.0 | torrent / magnet downloads, fast HTTP on desktop | GPL-2.0-or-later, with OpenSSL exception | https://github.com/aria2/aria2/releases/tag/release-1.37.0 |
| [Kivy](https://kivy.org) | user interface | MIT | https://github.com/kivy/kivy |
| [python-for-android](https://github.com/kivy/python-for-android) | Android packaging | MIT | https://github.com/kivy/python-for-android |
| [Python](https://www.python.org) | runtime | PSF License | https://www.python.org |
| [certifi](https://github.com/certifi/python-certifi) | HTTPS certificates | MPL-2.0 | https://github.com/certifi/python-certifi |
| [FFmpeg](https://ffmpeg.org) (desktop, optional, not bundled) | merging video + audio | LGPL/GPL | https://ffmpeg.org |
| [AndroidX Media3](https://developer.android.com/media/media3) 1.11.1 (ExoPlayer, UI) | the in-app player (Android) | Apache-2.0 | https://github.com/androidx/media |
| AndroidX libraries used by Media3 (core, annotation, collection, concurrent, lifecycle, recyclerview, customview, exifinterface, arch-core, versionedparcelable) | Android support code | Apache-2.0 | https://android.googlesource.com/platform/frameworks/support |
| [Guava](https://github.com/google/guava) (Android flavour), used by Media3 | utilities | Apache-2.0 | https://github.com/google/guava |
| [Kotlin standard library](https://kotlinlang.org) and JetBrains annotations, used by AndroidX | runtime support | Apache-2.0 | https://github.com/JetBrains/kotlin |

## aria2 in the Android app

The Android APK for 64-bit ARM phones contains the **unmodified official
aria2 Android build** (`aria2-1.37.0-aarch64-linux-android-build1.zip`,
SHA-256 `a22d18b621f06025926f581875b094e89899fda123a7d2286fe5841e1b4e13a1`),
stored as `lib/arm64-v8a/libaria2c.so`. VDL runs it as a separate program and
talks to it over its local XML-RPC interface.

aria2 is free software under the GNU General Public License version 2 or later
(with an exception allowing it to be linked with OpenSSL). Its complete source
code is available at the link above, and the license text is in aria2's
`COPYING` file: https://github.com/aria2/aria2/blob/release-1.37.0/COPYING

## The in-app player (Android, since 2.7.0)

VDL's player screen uses the unmodified AndroidX Media3 libraries
(`androidx.media3:media3-exoplayer` and `androidx.media3:media3-ui` 1.11.1)
and the libraries they depend on, all under the Apache License 2.0:
https://www.apache.org/licenses/LICENSE-2.0
