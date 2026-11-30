# Changelog

## 2.4.1
- Fix (Android): some long YouTube videos failed at the end with "JVM exception
  ... muxer would have stopped already". Android's file reader reports a few
  audio timestamps slightly out of order; VDL now corrects them so the merge
  completes (seen on a 33-minute video at 6:17)
- Merges run one at a time when several downloads finish together
- Correct ETA for Turbo downloads (was showing hours instead of minutes)
- Tap a download card to see its full details and complete error message
- Releases: every APK is verified (complete, signed, right native code, all
  files present) before it is published (tools/verify_release.sh)

## 2.4.0
- **New download-manager layout**: a link field with an **ADD** button - every
  link starts right away, even while others are downloading
- Each download is its own card with its own **Cancel / Retry / Remove** button,
  plus **Cancel all** and **Clear finished**
- Shared links, tapped magnet links and opened .torrent files are added as new
  downloads automatically

## 2.3.0
- **Downloads continue in the background**: switch to WhatsApp, lock the
  screen... VDL keeps downloading, with a progress notification
  ("1 downloading - 1.0 MB/s - 0/1 done") while it works
- Fix: the screen could stay black or frozen when returning to VDL
- Android: downloads and merges happen in private storage; only finished files
  appear in Download/VDL (no half-finished files, no blocked names)

## 2.2.1
- **Add links while downloading**: an **ADD NEW LINKS (n)** button appears next
  to CANCEL; new links join the running downloads right away
- Magnet links tapped / .torrent files opened during downloads are added
  automatically instead of waiting

## 2.2.0
- **IDM-style speed**: single-file downloads from non-YouTube sites (TikTok,
  Instagram, Facebook, direct links...) now use **16 parallel connections**
  through aria2, **on Android too**, with live progress and speed
- **Turbo is on by default** (4 parallel connections x 4 MB pieces for YouTube);
  benchmarked to be no slower than one connection on a saturated line
- CI: Gradle downloads are cached to avoid Maven Central rate limits

## 2.1.1
- Tapping a **magnet link** in Chrome or any app now opens VDL and starts the
  download right away (VDL registers as a magnet / .torrent handler)
- Opening a downloaded **.torrent file** starts it in VDL

## 2.1.0
- **Much smaller Android app**: one APK per CPU type (arm64 / armv7 / x86_64)
  instead of one for all, unused files removed, yt-dlp shipped as a single zip.
  Download 76 MB -> ~25 MB; installed 167 MB -> ~94 MB (measured on Android 14)
- The update bar downloads the APK that matches your phone
- **Torrents**: magnet links and .torrent files (aria2; Android 9+ on 64-bit ARM)
- **Turbo mode**: optional parallel byte-range download of big YouTube files
- Fix: 720p/1080p/480p limits now work for portrait videos (Shorts, TikTok)
- Fix (Android): reinstalling VDL no longer breaks downloads ("Permission
  denied ... .downloaded.txt" / "EEXIST"); the downloaded-videos list now lives
  in the app's private storage and taken file names get a " (1)" suffix

## 2.0.1
- Fix: videos with several audio languages (e.g. YouTube Shorts with an
  original track plus auto-dubs) failed on Android with
  "Requested format is not available"
- Android now picks the **original-language** audio instead of an auto-dub

## 2.0.0
- New graphical app (Kivy) for **Android** and desktop
- About screen with author credits (GitHub, LinkedIn)
- In-app update notification (checks GitHub Releases)
- Release APKs signed with a permanent key so new versions install as updates
- One APK for all phones: arm64-v8a, armeabi-v7a, x86_64 (Android 7.0+)
- Android: up to 1080p without ffmpeg using the built-in MediaMuxer
- Android: share links to VDL from any app (Share menu)
- Shared download engine (`vdl_core.py`) used by the app and the CLI
- Playlist links are expanded into one download per video
- Already-downloaded videos are skipped (`.downloaded.txt` archive)
- GitHub Actions: unit tests and automatic APK builds/releases

## 1.0.0
- Command-line downloader: parallel videos, parallel chunks, aria2c support
