# VDL Library backup format (format version 1)

Introduced in VDL 3.0 (Phase 1, data safety). Written and read by `vdl_backup.py`.
VDL 3.0 Phase 2 adds the Plan (`plan_items`, database schema 4) to the same format;
the format version stays 1 (see "Database schema versions" below).

A backup is **one ZIP file** that the user keeps. VDL saves it on the device and
never uploads it anywhere. The default location is the `VDL backups` folder inside
VDL's download folder:

| Platform | Location |
|---|---|
| Android | `Download/VDL/VDL backups/` (stays when VDL is uninstalled), or VDL's app folder if `Download/VDL` belongs to an earlier installation. The app folder is deleted on uninstall, and VDL warns about this and offers Share. |
| Desktop | `<download folder>/VDL backups/` (default `~/Downloads/Videos/VDL backups/`) |

File name: `VDL-library-YYYY-MM-DD-HHMMSS.zip` (local time). A second backup in the
same second gets the suffix ` (2)`.

## Contents

| Member | What it is |
|---|---|
| `manifest.json` | Describes the backup (see below). |
| `library.json` | The data: every row of VDL's history database plus a copy of the app settings. UTF-8 JSON. |
| `README.txt` | The same information in plain words, for a person who opens the ZIP. Not read by VDL. |

### manifest.json

```json
{
  "format": "vdl-library-backup",
  "format_version": 1,
  "app": "VDL",
  "app_version": "3.0.0",
  "platform": "android",
  "created_at": "2026-12-08T07:15:08Z",
  "created_at_ts": 1796714108.2,
  "schema_version": 4,
  "counts": {"items": 120, "events": 950, "spaces": 5, "space_items": 40,
             "playback": 12, "subtitles": 30, "removed_files": 4, "settings": 0,
             "plan_items": 9},
  "library_json": {"sha256": "<hex>", "bytes": 182344},
  "settings": "included",
  "not_included": ["The downloaded files themselves ...", "..."]
}
```

- `format` must be `vdl-library-backup`.
- `format_version` is an integer. A VDL that knows version N refuses a backup with a higher version ("made by a newer VDL").
- `schema_version` is the history database schema the rows come from. A schema newer than the running VDL's is refused.
- `counts` must match the number of rows in `library.json` exactly.
- `library_json.sha256` and `library_json.bytes` must match `library.json` exactly. Any change or truncation is detected.
- `settings` is one of:
  - `included`;
  - `none saved yet`;
  - `included as text (the file was not valid JSON)`.
- `not_included` lists, in words, what the backup does not contain.

### library.json

```json
{
  "schema_version": 4,
  "tables": {
    "items": [ {row}, ... ],
    "events": [...], "spaces": [...], "space_items": [...], "playback": [...],
    "subtitles": [...], "removed_files": [...], "settings": [...], "plan_items": [...]
  },
  "settings_json": { ...the app's settings.json... }
}
```

Each table is a list of rows. Each row is an object holding **exactly** that table's
columns from `vdl_store.py` (the backup's schema), with values as stored: numbers, strings or
null. Timestamps are Unix seconds. `items.meta` is a JSON string. `vdl_backup.COLUMNS`
lists every column and the kinds of value it may hold.

### Database schema versions

A backup holds exactly the tables of the database schema it was made from:

| `schema_version` | Tables |
|---|---|
| 3 (VDL 3.0 Phase 1) | items, events, spaces, space_items, playback, subtitles, removed_files, settings |
| 4 (VDL 3.0 Phase 2) | the same, plus `plan_items` (the Plan: Continue, Up next, Done) |

`plan_items` rows are `{"item_id", "added_at", "started_at", "done_at"}`: the entry
(`items.id`), when it entered the Plan, when it was last opened from the Plan (or `null`),
and when it was finished (or `null`). Which section an entry is in is not stored; VDL works
it out from this row and the entry's playback position (`vdl_plan.py`). The three times
are seconds since 1970: each one that is not `null` must be a finite number from 0 to
4 000 000 000 (the year 2096), or the backup is damaged and refused.

A schema-3 backup is restored as an empty Plan. A schema-3 backup that has `plan_items`,
or a schema-4 backup without it, is damaged and refused. The format version stays 1: the
format itself did not change, and a VDL that knows only schema 3 refuses a schema-4
backup ("made by a newer VDL"), as for any newer schema.

## What is not included

- The downloaded files themselves (videos, music, torrents, other files). Each entry keeps its file path, so a restored entry finds its file when the file is still at that path.
- Library pictures (thumbnails). VDL makes them again from each download's picture link.
- Partly downloaded files.
- Subtitle files themselves. Only the records of which subtitle belongs to which download are included.

## Restoring

VDL checks the whole backup before changing anything:
- it is a ZIP no larger than 100 MB;
- the manifest, format, versions and checksum are valid;
- `library.json` unpacks to no more than 256 MB;
- every table and column is present, with values of the right kind;
- the states are known;
- every reference points to a row in the backup.

If any check fails, the backup is refused with a short reason, and nothing changes.

A restore only **adds** to the current Library. It never removes or changes what is
already there.

- **Safety copy first.** Before anything is added, a consistent copy of the current database is saved next to it as `vdl.db.before-restore-YYYYMMDD-HHMMSS`.
- **All or nothing.** Everything is added in one transaction. If anything fails, nothing is added.
- **Duplicates are skipped.** A backup entry is a duplicate when:
  - its file path is already in the Library;
  - it is the same download (same link, same creation time);
  - its link is already queued or downloading;
  - its link is already collected.

  Restoring the same backup twice adds nothing the second time.
- **Removed entries stay removed.** If the Library records that an entry was removed after the backup was made, the entry is not restored.
- **Nothing starts downloading by itself.** Downloads that were queued, downloading, paused or waiting come back as *failed* with "Restored from a backup - tap Retry to download it again".
- **Missing files are marked.** Finished downloads whose file is not on this device are marked *file was deleted or moved*.
- **Spaces are merged by name.** Memberships and playback positions merge onto the matching entries. An existing playback position is never replaced.
- **The Plan merges like playback positions.** A backup's Plan entry goes onto the matching entry (added or already there). An entry already in the Plan keeps its own section; it is never changed.
- **Settings are not changed.** The current app settings stay as they are. The backup's copy of `settings.json` is kept in the file for reference. Rows from the database's own settings table are added only for keys that are not set yet.

Before restoring, VDL shows exactly what will happen. It does a trial run that it then
rolls back: how many entries will be added and skipped, how many are missing their
file, and how many were unfinished. Then it asks for confirmation.

On Android, the backup is chosen with the system file picker. A new installation
cannot open files that an earlier installation saved, so VDL copies the chosen file
into its own folder first and deletes that copy afterwards. On the desktop, VDL lists
the backups in its backup folder.
