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
| [pyjnius](https://github.com/kivy/pyjnius) | Python <-> Android (Java) | MIT | https://github.com/kivy/pyjnius |
| [SDL2](https://www.libsdl.org) | window, input, graphics (via Kivy) | zlib | https://github.com/libsdl-org/SDL |
| [AndroidX Media3](https://developer.android.com/media/media3) and its dependencies (table below) | the in-app player (Android) | Apache-2.0 | https://github.com/androidx/media |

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

VDL's player screen uses these libraries **unmodified**, exactly as resolved by
the 2.7.0 build (`android.gradle_dependencies` in `buildozer.spec`: Media3
exoplayer + ui; the rest are their dependencies). All are licensed under the
**Apache License 2.0** - the full text is in [`LICENSES/Apache-2.0.txt`](LICENSES/Apache-2.0.txt).
None of them ships a NOTICE file. Inside the app the same list and the full
licence text are under **About > Open-source licences** (`vdl_notices.py`).

| Library | Version |
|---------|---------|
| androidx.media3: media3-exoplayer, media3-ui, media3-common, media3-container, media3-database, media3-datasource, media3-decoder, media3-extractor | 1.11.1 |
| androidx.core:core | 1.7.0 |
| androidx.core:core-ktx | 1.5.0 |
| androidx.recyclerview:recyclerview | 1.3.0 |
| androidx.annotation:annotation-jvm | 1.6.0 |
| androidx.annotation:annotation-experimental | 1.3.1 |
| androidx.arch.core: core-common, core-runtime | 2.1.0 |
| androidx.lifecycle: lifecycle-common, lifecycle-runtime | 2.3.1 |
| androidx.collection:collection | 1.0.0 |
| androidx.concurrent:concurrent-futures | 1.0.0 |
| androidx.customview:customview | 1.0.0 |
| androidx.customview:customview-poolingcontainer | 1.0.0 |
| androidx.exifinterface:exifinterface | 1.3.6 |
| androidx.versionedparcelable:versionedparcelable | 1.1.1 |
| com.google.guava:guava | 33.3.1-android |
| com.google.guava:failureaccess | 1.0.2 |
| com.google.guava:listenablefuture | 9999.0-empty-to-avoid-conflict-with-guava (empty placeholder) |
| org.jetbrains.kotlin:kotlin-stdlib | 2.2.10 |
| org.jetbrains:annotations | 13.0 |

Sources: https://github.com/androidx/media, https://android.googlesource.com/platform/frameworks/support,
https://github.com/google/guava, https://github.com/JetBrains/kotlin, https://github.com/JetBrains/java-annotations
