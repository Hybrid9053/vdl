<div align="center">

<img src="assets/icon.png" width="110" alt="VDL icon">

# VDL — Fast Video Downloader

**Paste many video links → download them all at once, fast.**
Android app · Desktop app · Command line

Made by **[Ibrahim Abdalla Sharif](https://www.linkedin.com/in/ibrahimabdallasharif/)** ([@Hybrid9053](https://github.com/Hybrid9053))

[![Tests](https://github.com/Hybrid9053/vdl/actions/workflows/tests.yml/badge.svg)](https://github.com/Hybrid9053/vdl/actions/workflows/tests.yml)
[![Build APK](https://github.com/Hybrid9053/vdl/actions/workflows/build-apk.yml/badge.svg)](https://github.com/Hybrid9053/vdl/actions/workflows/build-apk.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-purple.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Platforms](https://img.shields.io/badge/platform-Android%20%7C%20Linux%20%7C%20Windows%20%7C%20macOS-lightgrey)

<img src="docs/screenshot.png" width="320" alt="VDL app screenshot">

</div>

---

## Features

- **Download manager**: paste a link and tap **ADD** - it starts right away, even while others are downloading. Every download has its own **Cancel / Retry / Remove** button (plus **Cancel all** and **Clear finished**). Pasting several links at once also works
- **Fast, like IDM**:
  - several videos download **at the same time**
  - files from most sites download over **16 parallel connections** (aria2), on Android and desktop, with live speed and ETA
  - **Turbo** (on by default) splits big YouTube files into 4 parallel pieces
  - streaming formats (HLS/DASH) download their pieces **in parallel**
- **Torrents**: tap a **magnet link** in your browser (VDL opens and starts it, like a torrent app), open a **.torrent** file, or paste either. Powered by aria2. Downloads stop when they finish (no seeding)
- **Quality choice**: Best, 1080p, 720p, 480p or Audio only
- **Works on 1000+ sites**: YouTube, TikTok, Instagram, Facebook, X/Twitter, Vimeo, Dailymotion, SoundCloud… (everything [yt-dlp supports](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md))
- **Playlists**: optionally expand a playlist link into all of its videos
- **Android app**:
  - full HD (up to 1080p) without ffmpeg, using Android's built-in video merger
  - appears in the **Share** menu: share a video from the YouTube app straight to VDL
  - files are saved to `Download/VDL` and show up in your Gallery
- **Resume and skip**: interrupted downloads resume; videos you already downloaded are skipped
- **Live progress**: per-video progress bars with speed and ETA
- **About screen** with the author's GitHub and LinkedIn links
- **Update notifications**: the app tells you when a new version is released, and offers the right APK for your phone

## Download the Android app

1. Go to the [**Releases**](https://github.com/Hybrid9053/vdl/releases/latest) page and download the APK for your phone:

   | File | For |
   |------|-----|
   | `VDL-vX.Y.Z-arm64-v8a.apk` | **almost all phones** from the last ~8 years (pick this if unsure) |
   | `VDL-vX.Y.Z-armeabi-v7a.apk` | older or very cheap 32-bit phones |
   | `VDL-vX.Y.Z-x86_64.apk` | Intel tablets, Chromebooks, emulators |
   | `VDL-vX.Y.Z-all-devices.apk` | works everywhere, but about 2.5x bigger |

   The per-phone APKs are about **22–26 MB** to download and use about **95 MB** after installing.

2. Open it on your phone. If Android asks, allow **Install unknown apps** for your browser or file manager.
3. Open **VDL**, paste a link and tap **ADD** (or share a link to VDL from another app). Add more links any time.

> Downloads **keep running in the background**: switch to other apps or lock the screen and watch the progress in VDL's notification. On Android 13+ allow notifications when asked so you can see it.

**Works on Android 7.0 or newer.** Torrent downloads need Android 9+ on a 64-bit ARM phone, which covers most phones in use today.

> **"Unsafe app" / Play Protect warning?** Android shows this for any app installed outside the Play Store from a developer Google has not verified yet. It does not mean anything was found. You can tap **Scan app** (it is safe) or install anyway.

### Updates

When a new version is published, VDL shows a green **"Update available – tap to download"** bar when you open it.
Tap it, download the new APK and install it **over** the old one. You don't need to uninstall, and your settings are kept.
(The update check only contacts `api.github.com` to read the latest release number.)

## Desktop usage

### 1. Install

```bash
git clone https://github.com/Hybrid9053/vdl.git
cd vdl
pip install -r requirements.txt          # command-line version
pip install -r requirements-gui.txt      # + graphical app
```

Recommended extras for the best quality and speed:

| Tool | Why | Install (Debian/Ubuntu/Kali) |
|------|-----|------------------------------|
| **ffmpeg** | merges best video + audio, MP3 conversion | `sudo apt install ffmpeg` |
| **aria2** | torrents / magnet links, 16-connection downloads for non-YouTube sites | `sudo apt install aria2` |
| **Node.js / Deno** | full YouTube support in yt-dlp | `sudo apt install nodejs` |

Windows: `winget install ffmpeg aria2.aria2`. macOS: `brew install ffmpeg aria2`.

### 2a. Graphical app

```bash
python3 main.py
```

### 2b. Command line

```bash
python3 vdl.py                         # interactive: paste links, press Enter on an empty line
python3 vdl.py URL1 URL2 URL3          # links as arguments
python3 vdl.py -f links.txt            # links from a text file
python3 vdl.py -q 720 -j 5 -o ~/Videos -f links.txt
python3 vdl.py -q audio URL            # MP3
python3 vdl.py "magnet:?xt=urn:btih:..."   # torrent (needs aria2)
python3 vdl.py --no-turbo URL          # YouTube over a single connection
```

| Option | Meaning | Default |
|--------|---------|---------|
| `-q` | `best`, `1080`, `720`, `480`, `audio` | `best` |
| `-j` | videos downloaded at the same time | `3` |
| `-n` | parallel chunks per video | `8` |
| `-o` | output folder | `~/Downloads/Videos` |
| `-p` | download whole playlists | off |
| `-t`, `--turbo` / `--no-turbo` | 4 parallel pieces for big YouTube files | on |
| `--no-aria2` | never use aria2c | |
| `--no-archive` | re-download videos downloaded before | |

**Run `vdl` from anywhere (Linux/macOS):**

```bash
chmod +x vdl.py
ln -s "$PWD/vdl.py" ~/.local/bin/vdl     # make sure ~/.local/bin is in your PATH
vdl --help
```

## How quality works on each platform

| Platform | What gets downloaded | Max quality |
|----------|---------------------|-------------|
| Desktop + ffmpeg | best video + best audio, merged by ffmpeg | 4K / 8K |
| Android app | best H.264 video + AAC audio, merged by Android's MediaMuxer | 1080p |
| Desktop without ffmpeg | best single file containing video and audio | depends on the site |

## Build the APK yourself

### Option 1: GitHub Actions (easiest, nothing to install)

1. Push this repository to GitHub.
2. Open the **Actions** tab → **Build Android APK** → **Run workflow**.
3. After about 30–60 minutes, download the APK from the run's **Artifacts**.

Pushing a version tag also builds the APK and attaches it to a GitHub Release automatically:

```bash
git tag v2.0.0
git push origin v2.0.0
```

### Option 2: Local build with Docker

Signed release APK (needs your keystore, see [Releasing](#releasing-a-new-version)):

```bash
./build-apk.sh                     # -> dist/VDL-v<version>-<cpu>.apk (+ all-devices)
```

Quick debug APK (temporary key, so it can't update an installed release):

```bash
docker run --rm \
  -v "$HOME/.buildozer":/home/user/.buildozer \
  -v "$PWD":/home/user/hostcwd \
  kivy/buildozer android debug
```

Debug APKs are written to `bin/`. Install it on a phone connected with USB debugging using `adb install -r bin/*.apk`.
The first build downloads the Android SDK/NDK (~3 GB); later builds are much faster.

## Releasing a new version

Maintainer checklist:

1. Change `__version__` in `vdl_core.py` (e.g. `"2.1.0"`) and add a line to `CHANGELOG.md`.
2. Commit, then tag and push:
   ```bash
   git commit -am "Release v2.1.0"
   git tag v2.1.0
   git push && git push origin v2.1.0
   ```
3. GitHub Actions builds the APK, signs it with the release key (stored in the repository secrets) and publishes it on the Releases page.
   Every installed copy of VDL then shows the update bar.

> **Signing key:** every release must be signed with the **same** key, or Android refuses to install it as an update.
> Keep a backup of the keystore and its password somewhere safe (not in this repository). If the key is lost, users must uninstall and reinstall.

## Project structure

```
vdl/
├── main.py              # Graphical app (Kivy) – Android + desktop
├── vdl.py               # Command-line app
├── vdl_core.py          # Shared download engine (parallel jobs, format choice, progress)
├── android_muxer.py     # Merges video+audio on Android with MediaMuxer (no ffmpeg)
├── buildozer.spec       # Android build configuration
├── vdl_torrent.py       # Torrent / magnet downloads through aria2 (XML-RPC)
├── build-apk.sh         # Local signed release build (Docker)
├── tools/
│   ├── prepare_android.sh  # p4a fixes + aria2 (checksum-verified) + yt_dlp.zip
│   ├── patch_p4a.sh        # Fixes two python-for-android bugs in multi-CPU builds
│   ├── make_ytdlp_zip.py   # Packs yt-dlp as one zip (smaller Android install)
│   └── split_apk.py        # Makes small per-CPU APKs from the universal one
├── android_res/         # Share-menu intent filter, size blacklist
├── assets/              # App icon and splash screen
├── tests/               # Offline unit tests
└── .github/workflows/   # CI: tests + APK build/release
```

## Troubleshooting

| Problem | Fix |
|---------|-----|
| A site suddenly stops working | Sites change often. Desktop: `pip install -U yt-dlp`. Android: re-run the **Build Android APK** workflow (it bundles the newest yt-dlp) and install the new APK. |
| `HTTP Error 403` on YouTube | Update yt-dlp; on desktop install Node.js or Deno. |
| Desktop video has low quality | Install **ffmpeg** so the best separate video and audio streams can be merged. |
| Android: files not in `Download/VDL` | On some phones the app falls back to its own folder. The path is shown at the bottom of the app. |
| Downloads stop in the background | Make sure VDL's notification is allowed. Some phones (e.g. Samsung, Xiaomi) also need **Settings → Apps → VDL → Battery → Unrestricted**. |
| Downloads are slow | VDL already uses parallel connections like IDM, so it reaches your connection's full speed; no app can go faster than your line. Check your speed at fast.com. "3 at a time" shares the speed between 3 videos: use "1 at a time" for one urgent video. |
| Torrent stuck at "Getting torrent info" | Nobody is sharing that torrent right now, or your network blocks BitTorrent. Try another link or network. |
| "Torrent downloads need Android 9..." | aria2's Android build needs Android 9+ on a 64-bit ARM phone. Video downloads still work. |

Run the tests with:

```bash
python3 -m unittest discover -s tests -v
```

## Legal

VDL is a tool for downloading content **you have the right to download**: your own uploads, public-domain and Creative Commons videos, free software (e.g. Linux ISOs over BitTorrent), or anything the owner allows. Respect copyright and each website's terms of service. Downloading copyrighted material without permission, including over torrents, may be illegal where you live. The authors are not responsible for misuse.

## Author

<table>
<tr>
<td><img src="https://github.com/Hybrid9053.png" width="90" alt="Ibrahim Abdalla Sharif"></td>
<td>

**Ibrahim Abdalla Sharif**<br>
Creator and maintainer of VDL

[![GitHub](https://img.shields.io/badge/GitHub-Hybrid9053-181717?logo=github)](https://github.com/Hybrid9053)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Ibrahim%20Abdalla%20Sharif-0A66C2?logo=linkedin)](https://www.linkedin.com/in/ibrahimabdallasharif/)

If VDL is useful to you, please ⭐ star the repo and follow me for updates.
</td>
</tr>
</table>

The app's **About** screen also links to these profiles.

## Credits

- [yt-dlp](https://github.com/yt-dlp/yt-dlp): the extraction and download engine
- [Kivy](https://kivy.org) and [python-for-android](https://github.com/kivy/python-for-android): UI and Android packaging
- [aria2](https://aria2.github.io/): torrents and fast downloads (bundled in the Android app; GPL-2.0, see [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES.md))
- [FFmpeg](https://ffmpeg.org/): merging video and audio on desktop

## License

[MIT](LICENSE) © 2026 [Ibrahim Abdalla Sharif](https://github.com/Hybrid9053)
