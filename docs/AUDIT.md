# VDL engineering audit — v2.4.1 (2026-11-30)

> **Status (v2.6.0):** M12 (long lists) is fixed (RecycleView); the feature gaps
> in section 3 are covered by v2.6.0 except bandwidth limit, queue priority and
> torrent file selection. See docs/V2.6-DESIGN.md and CHANGELOG 2.6.0.
>
> **Status (v2.5.0):** H1–H4, M5–M11, M13 and the listed Low items are fixed
> (see CHANGELOG 2.5.0). Still open: M12 RecycleView for very long lists,
> torrents downloading straight into the public folder, pinning of the build
> supply chain (planned for v2.8.0), and the feature gaps in section 3.

Scope: every source file (`vdl_core.py`, `main.py`, `vdl_torrent.py`, `android_muxer.py`,
`vdl.py`, `VdlDownloadService.java`, `tools/*`, `buildozer.spec`, workflows, tests).
Method: an independent read-only code review, cross-checked against the code and against
emulator/device tests done during development. Each finding is marked **verified**
(reproduced or confirmed by testing) or **code review** (confirmed by reading the code,
not yet reproduced). Baseline: 38/38 offline tests pass; all CI runs green; v2.4.1
release APKs verified (fresh + update install on Android 14 emulator).

## 1. Architecture

```
            ┌──────────── main.py (Kivy GUI, desktop + Android) ───────────┐
links ───▶  │ link field + ADD · job cards · intents (share/magnet/.torrent)│
            │ 0.4 s refresh tick · drives foreground-service notification   │
            └──────────────┬────────────────────────────────────────────────┘
vdl.py (CLI) ──────────────┤
                           ▼
              vdl_core.DownloadManager  (N worker threads, job queue, add()/cancel_job())
                 │ extract once (yt-dlp, process=False) ─► choose strategy:
                 ├─ desktop + ffmpeg : yt-dlp format select + ffmpeg merge
                 ├─ Android          : H.264 + AAC parts ─► android_muxer (MediaMuxer)
                 ├─ non-YouTube file : aria2 x16 via RPC (vdl_torrent.Aria2)
                 ├─ Turbo            : YouTube files as parallel byte-range fragments
                 └─ magnet/.torrent  : aria2 via XML-RPC
              Android: work in private storage ─► move to Download/VDL ─► media scan
VdlDownloadService.java : same-process foreground service (notification + wake lock)
Release: buildozer (Docker) ─► universal APK ─► split per CPU + re-sign ─► verify ─► GitHub
```

## 2. Problems found (prioritised)

### High
| # | Problem | Where | Status |
|---|---------|-------|--------|
| H1 | Same link added twice (double-tap, shared twice, Retry while still running, playlist duplicates) → two workers write the same files at once → corrupt file or spurious failure | `DownloadManager._add_job`, archive only written after success | code review |
| H2 | Foreground-service notification is driven by the Kivy UI tick, which pauses in the background: notification text freezes, and when downloads finish in the background the service + wake lock stay on until the app is reopened | `Root._refresh`, `VDLApp.on_pause` | code review (consistent with the background test) |
| H3 | Android 15+: `dataSync` foreground services get ~6 h/24 h; without `onTimeout()` → `stopSelf()` the app crashes when the limit is reached | `VdlDownloadService.java` | code review (documented Android behaviour) |
| H4 | Update-check thread calls pyjnius and never detaches → possible native abort on some devices | `Root._check_update` | code review, unverified |

### Medium
| # | Problem | Where | Status |
|---|---------|-------|--------|
| M5 | "Playlists: OFF" still downloads whole playlist/channel links; the `/@` hint also matches every TikTok video (extra extraction per link) | `_expand_playlist`, `PLAYLIST_HINT_RE`, playlist branch in `_process` | code review |
| M6 | Desktop "Audio only" from non-YouTube sites skips the MP3 conversion (aria2 fast path runs before yt-dlp post-processing) | `_run_format` → `_download_file_with_aria2` | code review |
| M7 | Cancel can't interrupt extraction / playlist expansion / yt-dlp's external aria2c; UI declares a cancelled batch over after 8 s and stops the service while work may continue | `_process`, `_batch_over` | code review |
| M8 | Storage: failed merge leaves a partial .mp4 in Download/VDL; cross-filesystem move needs 2× space and can leave partial copies; private `work/` never cleaned; torrents bypass the private work dir | `merge_to_free_name`, `move_to_free_name` | **verified** (42 MB partial file after the Story Book failure) |
| M9 | XML-RPC calls to aria2 have no timeout and run under a lock → a stalled aria2 blocks all jobs and Cancel | `vdl_torrent.Aria2._call` | code review |
| M10 | Release: a tag build without signing secrets would publish a debug APK; supply chain not pinned (Actions by tag, `kivy/buildozer:latest`, p4a `master`, newest yt-dlp); build workflow doesn't run tests; test matrix lacks Python 3.14 (what the app ships) | `.github/workflows/*`, `tools/*` | code review |
| M11 | aria2 RPC secret on the command line is readable by other local users on multi-user desktops | `Aria2.start` | code review |
| M12 | Performance: every 0.4 s each card recomputes status (incl. folder size walk for finished torrents); plain GridLayout → slow with hundreds of jobs | `Root._refresh`, `path_size` | code review |
| M13 | Race: UI writes `job.status=CANCELLED` while the worker may set WORKING → Retry on a still-running job (feeds H1) | `cancel_job` | code review |

### Low (selection)
Batch that fails before workers start still accepts `add()`; stale `job.error` can hide the real error;
titles/errors not escaped in markup labels; launch intent re-processed when reopened from Recents;
`.torrent` files > 20 MB truncated and read on the UI thread; aria2 stderr never drained; new aria2
process per batch; `allow_backup=True`; CLI NameError on very early Ctrl-C.

### Testing / quality gaps
- 38 unit tests cover helper logic well (format choice, timestamps, names, add/cancel), but **no
  tests exercise the real download paths, the GUI, or the CLI**.
- Tested on Android 14 (emulator) and Android 16 (maintainer's phone) only. **Untested:** Android 7–13,
  real 32-bit ARM phones, low-storage devices.
- Missing project files: CONTRIBUTING, SECURITY policy, issue/PR templates, Dependabot, pyproject.

## 3. Missing download-manager features
Pause/resume (implicit resume only) · persistent queue & history (lost on restart) · bandwidth limit ·
scheduling / Wi-Fi-only · duplicate detection for active jobs · per-download quality · auto-retry with
backoff · queue priority · torrent file selection · thumbnails · completion notifications ·
disk-space pre-check · log export.

## 4. Risk assessment
| Area | Risk | Why |
|------|------|-----|
| Engine fixes (H1, M5–M9, M13) | Low–medium | Contained in `vdl_core.py`; covered by new unit tests |
| Android service (H2, H3) | Medium | Lifecycle code; must be tested on emulator API 34 + 36 and the real phone |
| Persistent history / pause | Medium | New on-disk state → migration, corruption handling |
| UI redesign (dashboard, themes, thumbnails) | Medium–high | Large visible change; risk of regressions on small screens; must keep beginner flow |
| Supply-chain pinning | Low | But pinned versions must be bumped deliberately (yt-dlp breaks often) |
| Windows/macOS packaging | Medium | Can only be built/tested in CI (no local machines) |

## 5. Implementation plan (each stage = one release, tested before publishing)
1. **v2.5.0 — Reliability:** H1–H4, M5–M9, M13 + Low fixes; tests for each; Android 14/16 + emulator API 36 testing.
2. **v2.6.0 — Download-manager features:** persistent queue & history, pause/resume, auto-retry with backoff, bandwidth limit, duplicate detection, completion notifications, disk-space check.
3. **v2.7.0 — UI:** black-and-silver design system, dashboard (active / history / search & filters), thumbnails, per-download quality, settings screen, light/dark themes — keeping the one-field + ADD flow for beginners.
4. **v2.8.0 — Platforms & quality:** CI hardening (pinned actions/images/versions, tests in build, Python 3.14, Dependabot, security scanning), Windows/macOS packaging plan + CI builds, browser-extension design, emulator test matrix (API 24/29/34/36).
5. **Presentation:** README rewrite, screenshots, demo video, install guide, CONTRIBUTING, SECURITY, release notes template, project website (GitHub Pages).
