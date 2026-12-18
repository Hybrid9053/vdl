# Changelog

## 3.1.1 - Photos, and Pinterest videos fixed
Save photos from Pinterest, Instagram, X and Reddit, and Pinterest videos
download again. Your Library, history, Plan, Spaces, subtitles, Live TV and
settings are kept: the history database is not changed.

**New**
- **Photos.** A post without a video no longer fails with "no video found":
  VDL saves its full-size picture. Works for Pinterest photo pins, Instagram
  photo posts, photo tweets on X and Reddit galleries.
- **Posts with several photos or videos** (an Instagram carousel, a tweet
  with four photos, a Reddit gallery) become one card per item, so you can
  get all of them or only the ones you want. The Playlists setting is not
  needed for this.
- **Photos in the Library**: a new **Photos** filter (after Files). A photo
  shows itself as its Library picture and **Open** shows it in your gallery
  app.
- **Preview** shows a photo as "Photo (JPG)" with its size.

**Fixed**
- **Pinterest videos** stopped part-way with "Conflicting range" on most
  pins. They now download with sound, on the phone and on the computer.
- On the phone, some Pinterest videos failed with "Requested format is not
  available" (their sound track has a space in its name).
- Pinterest links written as `pinterest.com/pin/--1234.../` failed with
  "HTTP Error 404".
- Links to one photo of a tweet (`x.com/.../status/123/photo/2`) now get that
  photo.
- When a site cannot be reached at all, VDL now says so - "VDL could not reach
  x.com. It may be blocked on this network - try another connection or a
  VPN." - instead of a long technical error.

**Known issues**
- **X and Reddit** could not be tested against the real sites before this
  release (both were unreachable from the test network); their photo support
  was checked with sample data only. Reddit videos may still need an account.
- Opening a photo or video with another app does not work when VDL saves to
  its own folder instead of Download/VDL (this happens after VDL was
  uninstalled and installed again). Videos still play in VDL.
- Titles made only of emoji show as a box.
- Still from 3.0.0: the slightly dimmer Library screen after closing the
  keyboard with Back; `.zip` links saved as `.unknown_video`; English only.

**Details**
- History database schema 4, unchanged from 3.1.0. Photos use the new Library
  category "Photos"; nothing is migrated.
- yt-dlp stays 2026.11.23.
- 783 automated tests (739 in 3.1.0).
- Plan and test results: docs/V3.1.1-PHOTOS-PLAN.md.

## 3.1.0 - Live TV
A new **Live TV** tab for watching live channels, including your own
playlists. Your Library, history, Plan, Spaces, subtitles and settings are
kept: the history database is not changed (Live TV keeps its own small
files next to it).

**Highlights**
- **Live TV** (new tab: Collect, Live TV, Plan, Activity, Library). VDL still
  opens on Collect, and Back still leads to Collect.
  - **Discover**: search and categories. **Following**: the channels you
    follow. **Latest**: what you watched recently and what is new in VDL.
  - Each channel has a sheet with **Watch live**, **Follow** and, when the
    broadcaster limits where it can be watched, the countries it plays in.
  - VDL's own list holds only channels whose broadcasters allow it. The first
    three are Washington DC's public channels **DCN, DCC and DKN** (Office of
    Cable Television, Film, Music and Entertainment, CC BY 3.0).
  - **Public channels**: 129 free channels from the open iptv-org directory
    (news, sports, motorsport, fighting, nature and more), in their own
    section labelled **not verified by VDL**. Each stream played on two
    checks before release. A channel that iptv-org removes at a copyright
    holder's request disappears from VDL within a week; a broadcaster can ask
    for removal on GitHub.
- **My Sources**: add your own channel playlists (M3U / M3U8) or a single
  stream, from an address or a file, then update or remove them. Their
  channels can be followed and played like any other. YouTube addresses are
  not accepted.
- **Programme guide**: when a playlist names a guide (XMLTV), a channel's sheet
  shows what is on now and next, with a **Guide** page. Nothing is shown when
  no guide is known.
- **Live playback**
  - On Android, live channels play in VDL's own player, always at the live
    point.
  - When the network drops, VDL shows **Reconnecting...** and tries again
    (up to six times, waiting a little longer each time), then goes back to
    live. On a computer this works in VLC and mpv.
  - Clear messages when a broadcaster refuses the stream (often a country
    limit), when an address no longer works, or when a stream is damaged.
- **Desktop**: magnet and web links clicked in the browser now open in VDL.
  When VDL is already open the link goes to that window.

**Faster, steadier downloads on the desktop**
- A large download no longer stops every few minutes with "Waiting for
  connection" while the connection is fine (a busy line made the desktop's
  connection test time out). It still waits when the connection is really
  gone, and on Android it still stops when the phone switches to mobile data
  with Wi-Fi only on.
- The desktop app keeps one torrent engine running while it is open, like the
  phone, so torrents keep their peers instead of starting cold after every
  pause or batch.
- Torrents find more peers on desktop and Android: VDL keeps looking for
  peers while a torrent is slow and asks 9 public trackers instead of 4.

**Fixed**
- Long channel names are shortened at the end, not in the
  middle.
- A channel whose logo is an SVG image shows the TV placeholder instead of
  a failed logo (this also helps playlists in My Sources).

**Known issues** (already in 3.0.0)
- **Android:** after searching in the Library and closing the keyboard with
  Back, the screen can look slightly dimmer until VDL is restarted.
- **Some direct file links** (for example `.zip` files) are saved with the
  extension `.unknown_video`. Rename the file to its real extension to open
  it.
- VDL is still in English only.

**Details**
- History database schema 4, unchanged from 3.0.0. Live TV keeps follows and
  recently watched channels in `live.db`, and programme guides in `epg.db`.
- Public channels are switched on. The list was rebuilt on 2026-12-17 from
  two new checks: 3 channels that no longer play were removed (132 -> 129).
- 739 automated tests (616 in 3.0.0).

## 3.0.0 - Plan, safer Library, better playback
A new **Plan** tab for what to watch next, a backup of your Library, and
fixes to downloading and playback. Your Library, history, Spaces,
subtitles and settings are kept: the history database is upgraded once
when 3.0.0 first starts (a copy of the old one is kept next to it).

**Highlights**
- **Plan** (new tab: Collect, Plan, Activity, Library): three lists,
  **Continue** (part-watched, or opened in another player today),
  **Up next** (what you saved) and **Done**.
  - Add a download with **Add to Up next** in the Library, or tap
    **Later** on a link in Collect: it waits in Up next and shows **Get**
    until it is downloaded.
  - When you finish something in VDL's player it moves to Done by itself.
    Nothing is added to the Plan unless you add it or watch it in VDL.
  - The Library's Continue Watching strip and the Plan's Continue are the
    same list.
- **Back up and restore your Library**: Settings > Storage > **Back up
  Library** writes one ZIP file (on Android in `Download/VDL backups`).
  **Restore from a backup** adds what is missing and never changes your
  settings; VDL keeps a copy of the database before it restores. The
  backup holds the Library's records, not the downloaded files. Nothing is
  uploaded.
- **Delete file**: a download's menu can now delete the file itself (after
  a confirmation), not only remove it from the Library. VDL deletes only
  its own file in its download folder.
- **Get again**: a download whose file was deleted or moved can be
  downloaded again from the Library or the Plan (**Get again** /
  **Download again**). It keeps its Plan place, Spaces, position and
  subtitle choice.
- **Playback**
  - VDL's player saves your position when you pause, when you leave it and
    every 30 seconds while playing. A crash or a flat battery now loses at
    most 30 seconds.
  - Audio files get a simple screen: the title, the cover picture and the
    controls, always visible.
  - **Subtitles** is also in a Plan item's menu.
- VDL notices files that were deleted or put back while it runs, when you
  open the Library or the Plan and when you come back to VDL.

**Fixed**
- **Android 16:** Back closed VDL (2.9.0 known issue: with a menu sheet
  open; on Android 16 it happened on any screen). Back now works as on
  older Android versions.
- **A paused direct download could be marked complete when it was not**
  (2.9.0 known issue). VDL now checks the file and downloads the missing
  part again; a download that is interrupted (network, server error) keeps
  what it already has when the server supports resuming.
- Positions and backups are written to storage at once, so a sudden power
  loss does not leave an empty backup or lose the last saved position.

**Known issues** (already in 2.9.0)
- **Android:** after searching in the Library and closing the keyboard with
  Back, the screen can look slightly dimmer until VDL is restarted.
- **Some direct file links** (for example `.zip` files) are saved with the
  extension `.unknown_video`. Rename the file to its real extension to open
  it.
- VDL is still in English only; Swahili, planned for 3.0, comes in a later
  version.

**Details**
- History database schema 4 (Plan). Before the upgrade VDL copies the old
  database to `vdl.db.bak-v3`. Going back to 2.9.0 is not supported: 2.9.0
  refuses the newer history and leaves it untouched.
- Library backup format: docs/LIBRARY-BACKUP-FORMAT.md.
- 616 automated tests (395 in 2.9.0).
- Evidence: docs/V3.0-PHASE-1-REPORT.md, docs/V3.0-PHASE-2-REPORT.md,
  docs/V3.0-PHASE-3-REPORT.md, docs/V3.0-PHASE-3-FINAL-AUDIT.md.

## 2.9.0 - Foundation: the same VDL, safer to change
Under-the-hood work for safer updates, and one fix: in-app updates now work
on Android 9 and 10. Your Library, history, Spaces, subtitles and settings
stay exactly as they are (same database, no migration).

**Highlights**
- **In-app updates on Android 9 and 10**: until now VDL refused every update
  there with "The download is not signed by VDL's author", because Android
  9 and 10 did not report who signed the downloaded file. VDL now asks
  Android for the verified signature in the way those versions support and
  still installs only an update signed with VDL's own key. On Android 9 or
  10, install 2.9.0 by hand once (download the APK below and install it
  over VDL; your data is kept); later updates then work inside VDL.
- **Nothing new to learn**: every screen, setting and download works as in
  2.8.0. Only the version number in About changes.
- **Safer to change**: the app's code is split into smaller parts (Android
  start-up; Collect, Activity, Library, Subtitles and Updates each on its own),
  and automated tests compare the moved code with 2.8.0's.
- **Reproducible builds**: the build inputs (build image, python-for-android,
  Android tools, yt-dlp 2026.11.23, Python packages, CI actions) are pinned
  to the exact versions that built 2.8.0. The full list, how each was
  verified and what is not pinned:
  [docs/BUILD.md](https://github.com/Hybrid9053/vdl/blob/v2.9.0/docs/BUILD.md).
- **Ready for translation**: the app's texts go through one translation
  function. VDL stays English in 2.9.0; Swahili is planned for 3.0.

**Known issues** (already in 2.8.0, not caused by 2.9.0; fixes are planned
for 2.9.1)
- **Android 16:** pressing Back while a menu sheet is open closes VDL
  instead of the sheet. Tap outside the sheet to close it.
- **Android:** after searching in the Library and closing the keyboard with
  Back, the screen can look slightly dimmer until VDL is restarted.
- **A paused direct download can be marked complete when it is not.** If you
  pause and then resume a direct download (not YouTube) from a server that
  does not support resuming (HTTP Range requests), VDL may mark it as
  complete even though the file is incomplete. The same may happen when
  such a download is interrupted and continued. This affects 64-bit ARM
  phones and the desktop app. Until 2.9.1, avoid pausing direct downloads;
  if a finished file is smaller than expected or will not open, remove it
  and download it again without pausing.
- **Some direct file links** (for example `.zip` files) are saved with the
  extension `.unknown_video`. Rename the file to its real extension to open
  it.

**Details**
- 395 automated tests (278 in 2.8.0): 2.8.0 -> 2.9.0 upgrade and rollback
  of the history database, every screen compared with 2.8.0, the moved code
  compared with 2.8.0, the build pins, the translation texts, and the
  updater's signature check on old and new Android versions.
- Release check (tools/verify_release.sh): each APK's versionCode must be
  higher than the last published release's, or Android would refuse the
  update; and no file from the build machine may be packed in (launcher
  scripts in a `bin/` folder, or native code for another CPU type).
- Unused launcher scripts that earlier APKs carried (`site-packages/bin/`)
  are no longer packed.
- Evidence: docs/V2.9-TEST-REPORT.md.

## 2.8.0 - Updates inside VDL, and a real desktop layout

**Highlights**
- **Updates inside VDL** (Android): when a new version is out, VDL shows
  "Update available - tap to update". VDL downloads the right APK for your
  phone, checks it (size and the SHA-256 checksum GitHub publishes, the same
  package and signing key as your VDL, a newer version), and hands it to
  Android, which updates VDL in place - your Library, history and settings
  stay. Then just open VDL again.
  - The first time, Android asks you to allow VDL to install apps ("Allow
    from this source"); VDL explains it and opens the switch for you.
  - Depending on your Android version, Android may also show its own
    "Update" confirmation.
  - Updating FROM 2.7.0 still uses 2.7.0's way (the APK opens in your
    browser, tap it to install) - from 2.8.0 on, updates happen inside VDL.
- **Desktop layout**: on a computer (or any window at least 900 dp wide)
  VDL has a side navigation, a two-pane Library (list + details of the
  selected download with its picture, information and all actions), and
  Settings / Collect in a readable centred column. The window opens large
  and fits your screen. Phones keep their layout.

**Tested**
- Update chain on Android 14: v2.7.0 with a download -> 2.8.0 -> an in-app
  update to a newer test build: download, checks, install, data kept, the
  new version found nothing newer after restarting
- Downloads continue while a video plays in VDL (file byte-identical)

## 2.7.0 - Media Experience & Personal Organization
Watch, understand and organise what you downloaded - inside VDL
(design: docs/V2.7-DESIGN.md).

**Highlights**
- **Play in VDL** (Android): a built-in player (AndroidX Media3) with
  play/pause, seeking, fullscreen, playback speed, audio-track and subtitle
  choice. Settings > Play videos: *In VDL* (default), *Ask every time* or
  *In another app*; if a file can't be played, VDL offers another app
- **Continue Watching**: VDL remembers where you stopped and continues from
  there; finished videos leave the list; *Play from the beginning* in the menu
- **Subtitles** from four sources: the video file itself, the uploader's
  subtitles, automatic captions (clearly labelled - they are machine-made)
  and a subtitle file you pick (.srt, .vtt, .ass, .ssa, .ttml). Settings >
  Subtitles: *Ask me* / *Automatic* / *Never*, your languages, and a switch
  for automatic captions. Machine translations are only used when you pick them
- **Spaces**: group downloads your way - Learning, Work, Entertainment and
  Personal to start with; create, rename and delete your own. A download can
  be in several Spaces; deleting a Space never deletes downloads or files
- **New Library**: pictures for every download, a progress line on
  part-watched videos, a **CC** mark when subtitles are available, Play and a
  **More** menu (Play from the beginning, Open with another app, Share,
  Subtitles, Spaces, Details, Remove)
- **Older downloads**: files saved by VDL 2.5 and older can be added to the
  Library once (VDL asks; Settings > Find older downloads). Files are never
  moved, renamed or deleted
- **Desktop**: Play opens your computer's player; subtitles are saved next to
  the video with the same name, so VLC, mpv and most players show them
- **Fix: TikTok downloads** failed with "HTTP Error 403: Forbidden" (and kept
  retrying): TikTok now requires the cookies it sets while a video is read,
  and VDL downloaded in a new session without them. Affects 2.6.0 and earlier
- **Fix (desktop)**: the window no longer opens taller than the screen - it
  fits the free screen area, centred, and can be resized

**Good to know**
- The Android app is about 3.6 MB bigger (the Media3 player library)
- The history database is upgraded once to a new version (a backup of the
  old one is kept as `vdl.db.bak-v1`); everything from 2.6.0 is kept
- The download engine is unchanged

## 2.6.0 - Collect. Understand. Organize. Continue.
VDL becomes a download manager that remembers, recovers and explains
(design: docs/V2.6-DESIGN.md).

**Highlights**
- **New look** with three tabs - **Collect** (bring links in), **Activity**
  (in progress) and **Library** (finished) - plus a Settings screen
- **Preview before downloading**: thumbnail, length, the qualities you can
  get and their size; choose quality per link, Get / Get all; playlists
  expand into their videos; "Already in your Library" for repeats
- **Pause / Resume**, and downloads **continue by themselves** after VDL is
  closed, crashes or the phone restarts - from the data already downloaded
- **Automatic retry** of temporary errors, **waiting for the connection**
  instead of failing, **Wi-Fi only** option, storage check
- **"Ready" notifications** when a download finishes
- **Library**: search, Video / Audio / Torrents / Files filters, **Open** and
  **Share** downloaded files from VDL
- **Fix**: a dropped connection could save a YouTube video with missing
  pieces (yt-dlp skipped what it couldn't fetch) - affects 2.5.0 and earlier
- **Fix (Android 15/16)**: VDL no longer draws under the status bar and the
  gesture bar
- **Fix**: a link shared to VDL while it was still starting could be lost

**Good to know**: the Library starts with 2.6.0 - videos downloaded with an
older version are still in `Download/VDL` but not listed. VDL still knows it
downloaded them and skips them; to get one again, use **Preview**, then **Get**.

**Details, in the order they were built:**

### Step 1 - history database
- **Downloads are remembered**: every download is saved in a local SQLite
  database (`vdl_store.py`, private app storage). After closing and reopening
  VDL the recent downloads (last 100) are shown again, with Remove / Retry
- Downloads interrupted by closing VDL (or a crash / phone restart) come back
  as "Stopped because VDL was closed - tap Retry"; files deleted outside VDL
  show "File was deleted or moved"
- The same link written differently (tracking parameters such as `si=`,
  `utm_*`, `fbclid`; host case; magnet info-hash) is recognised as one download
- Every state change is checked against an allowed-transitions table and logged
  (events table) - groundwork for pause/resume, auto-retry and the Library
- Safety: a damaged history file is set aside and a fresh one started; schema
  upgrades copy the file first; a second desktop window runs without history
  instead of sharing the file; history errors never stop a download
- Release check: `tools/verify_release.sh` also checks `vdl_store` and Python's
  sqlite3 module in every APK (v2.6.0+)
- Tests: 33 new (every state transition, recovery, migrations, damaged file,
  8-thread stress test, engine + history)

### Step 2 - continuity
- **Pause / Resume** on every download card (Pause + Cancel while downloading,
  Resume + Cancel when paused, Retry + Remove when failed). Paused downloads
  keep their partial files and continue where they stopped - also after
  closing VDL
- **Downloads continue by themselves after a restart**: anything that was
  downloading or waiting when VDL was closed, crashed or the phone restarted
  starts again automatically from its partial data. A download interrupted 3
  times in a row is stopped (so VDL can't get stuck in a crash loop)
- Resume / Retry continue the **same** history item (with its own quality),
  instead of adding a new one; adding the link of a paused download resumes it
- Resuming is only promised where it was verified with real downloads
  (`tests/resume_check.py`: pause at ~40 %, resume, file byte-identical):
  single files, 16-connection (aria2) files, YouTube Turbo pieces, torrents.
  Live streams say "will start again from the beginning"
- The details popup tells whether a download continues or restarts
- Android: partial files of paused downloads are kept 7 days (was 3)

### Step 3 - adaptive downloads
- **Errors are sorted** (`classify_error`): temporary problems (timeouts,
  server errors 5xx/429, expired links) are **tried again automatically**
  after 30 s, 2 min and 10 min; permanent ones (removed, private, unsupported,
  404) fail at once with the reason; a full storage pauses the download with
  "free up space and tap Resume"
- **Waiting for the connection**: when the connection drops, the download
  shows "Waiting for connection - continues by itself" and carries on from
  its partial data as soon as the connection is back - also with VDL in the
  background (no retry attempts are used up while offline)
- A scheduler restarts waiting downloads; on Android the background service
  stays on up to 30 min for them ("1 waiting - VDL continues them automatically")
- **"Ready: <title>" notification** when a download finishes (and "Download
  failed" with the reason), separate notification channel; desktop uses
  notify-send when available
- Storage check before starting (pauses under 100 MB free)
- Wi-Fi-only support in the engine (waits on mobile data, stops when the
  phone switches to mobile data); the switch itself arrives with the
  settings screen in step 4
- **Fix (found while testing): a dropped connection could finish a video with
  missing pieces** - yt-dlp skipped pieces it could not fetch. Now a missing
  piece stops the download (partial file kept and resumed), and every part is
  checked against its expected size before it is merged or saved
- Cards: "Try now" + "Cancel" for waiting downloads
- Tests: 27 new (error table, every decision, scheduler, network check,
  complete-file check)

### Step 4 - new look
- **Three destinations** in a bottom tab bar: **Collect** (paste or share
  links, quality, whole playlists), **Activity** (downloading, waiting,
  paused and failed - with a count badge) and **Library** (finished
  downloads from the history: site, size, date; files deleted outside VDL
  are marked). **Settings** behind the gear icon
- **Settings screen**: quality, downloads at the same time, **Wi-Fi only**
  (now switchable), Turbo, whole playlists, notifications on/off, folder,
  About
- New identity: near-black, graphite, silver and white, red only for errors;
  VDL's own line icons (no icon font or third-party artwork)
- Lists use RecycleView (smooth with hundreds of downloads - audit item M12)
- Links can be pasted several at once (multi-line box); adding links or
  sharing to VDL switches to Activity; "Pause all" replaces "Cancel all"
- Android back key: Settings -> previous tab -> Collect before leaving VDL
- UI code moved to `vdl_ui.py`

### Step 5 - Library
- **Search** the Library as you type (title, site, channel or file name;
  every word must match)
- **Category filters** with counts: All / Video / Audio / Torrents / Files
- **Open** a download with the phone's player / default app, **Share** it
  (Android share sheet), or show its **Folder** (desktop). On Android the file
  is handed over through the system media index (content:// address with
  read permission for the chosen app only); torrents open their largest file
- Tap a download for details with Open / Share / Remove (Remove only takes it
  off VDL's list - the file is kept). A file deleted outside VDL is marked
  "deleted or moved" when found missing
- "Already downloaded before" is shown as a message instead of a second
  Library entry
- Fixes: list buttons could keep the size/colour of a recycled row (invisible
  "Open", squeezed "Remove"); tapping a button also opened the details;
  restored downloads showed a wrong "Done in" time
- Tests: 12 new (search incl. wildcards, filters, counts, file helpers)

### Step 6 - Collect (preview before downloading)
- **Preview** button next to Download: links go to a "Collected" list and are
  read in the background - thumbnail, title, site, length, channel and the
  **qualities you can get with an estimated size** (the same format choice
  the download makes: on Android the estimate was within 0.2 % of the real
  file)
- **Quality per link** (tap the chip), **Get** one or **Get all**, Remove,
  Clear; the total estimated size is shown
- Playlists expand into their videos (titles, lengths, thumbnails)
- **Already in your Library**: a link you downloaded before is marked, with
  Open and "Get again"; unreadable links say why and offer "Try again"
- Collected links survive restarts (links not read yet are read again)
- Setting **"Shared links start right away"** (on by default, as before);
  off = links shared to VDL wait in Collect for a preview. Tapped magnet
  links / .torrent files always start
- Friendly site names everywhere ("YouTube", or the web address of a direct
  file); direct files show their size (asked from the server, no download)
- New modules: `vdl_sense.py` (read a link), `vdl_collect.py` (Collect)
- Tests: 18 new (size estimates for Android / desktop / no-ffmpeg, labels,
  previews, playlists, duplicates, errors, restarts, Get)

### Step 7 - release checks
Found and fixed while testing the release candidate on Android 14 and 16,
including as an update over the published 2.5.0:
- Android 15+ draws apps edge to edge: the header and tabs now keep clear of
  the status bar and gesture bar (system bar sizes read from Android)
- Links shared while VDL was starting were dropped by python-for-android
  before VDL listened; they are now kept (`tools/patch_p4a.sh` fix 4) and
  handled at start-up, once
- "Get" in Collect downloads even if VDL downloaded the video before (2.5.0's
  "already downloaded" list no longer blocks a deliberate choice); the
  "already downloaded" message says how to get it again
- The background service no longer starts before Android's classes are ready
- Longer subtitles are shortened at the end; GitHub release text now comes
  from this CHANGELOG (`tools/release_notes.py`); `verify_release.sh --dir`
  can run the install tests too
- Checked: 153 unit tests on Python 3.10 and 3.13, real-network resume test,
  command-line download, signed APKs (signature, release key, contents) and
  fresh + update installs on Android 14 and 16 emulators

## 2.5.0 - Reliability release
Fixes from the engineering audit (docs/AUDIT.md):
- **No duplicate downloads**: the same link or video added twice (double tap,
  shared twice, Retry while still running) is downloaded once; the second
  attempt shows "Already downloading"
- **Android background service fixed**: it is now run by its own thread, so the
  notification keeps updating while VDL is in the background and the service
  (and its wake lock) stops as soon as the last download finishes - previously
  it was tied to the screen refresh, which pauses in the background
- Android 15+: handle the foreground-service time limit (onTimeout) instead of crashing
- **"Playlists: OFF" is respected**: a playlist / channel link shows a clear
  message instead of downloading every video; TikTok/Instagram video links are
  no longer mistaken for channels
- Desktop "Audio only" from non-YouTube sites converts to MP3 again
- Cancel works in more stages; the batch-wide aria2 mode inside yt-dlp (which
  could not be cancelled) was removed - files still use 16 connections
- Storage: merges happen in private storage (no broken half-merged videos in
  Download/VDL), free space is checked before saving, failed copies are removed,
  leftovers older than 3 days are pruned
- aria2: 15 s time limit on every call (a stalled aria2 no longer blocks all
  downloads), RPC secret moved from the command line to a private file,
  resumes only its own partial files
- Status race fixed (only the download thread changes a job's state); Retry
  removes the old card only once the new download was accepted; error details
  escape titles; .torrent files over 50 MB are refused instead of truncated;
  a link is not re-added when VDL is reopened from Recents; Android auto-backup off
- Finished downloads no longer re-scan their folder on every screen refresh
- CI: the APK build runs the unit tests, refuses to publish a release without
  the signing key, and the tests also run on Python 3.14
- Found and fixed while testing on Android 14 and 16 emulators:
  - aria2 (torrents / 16-connection files) could hang while starting when
    another download was running: Python starts programs by cloning the app
    process, which can freeze on Android. aria2 is now started once when the app
    opens, via Android's own ProcessBuilder, with a 20 s safety limit
  - the background service could not be found from a background thread
    (ClassNotFoundException); the class is now loaded at startup
  - the screen could stay black when returning to VDL after downloads finished
    in the background; VDL now repaints itself on return
- Tested: Android 14 + Android 16 emulators (64-bit ARM APK): background
  downloads with live notification, auto-stop when finished, two downloads at
  once, duplicates, playlist message, screen after return, update from v2.4.1
- 51 unit tests (13 new)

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
