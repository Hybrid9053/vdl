# Changelog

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
