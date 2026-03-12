# Storage Backup & Restore

Back up a list of NAS directories (NFS/SMB, pre-mounted) into one compressed archive per directory, stored in a local snapshot directory, then restore them to any destination.

---

## Overview

```
NAS volumes (pre-mounted)         Local snapshot                    Restore destination
──────────────────────────        ──────────────                    ───────────────────
/mnt/nas1/projects   ──┐
/mnt/nas2/media      ──┼──backup.py──► backups/        ──restore.py──► /mnt/restore/
/mnt/nas3/documents  ──┘                └── 2026-03-10T15-00-00/         ├── mnt/nas1/projects/
                                             ├── mnt_nas1_projects.tar.gz │   └── ...
                                             ├── mnt_nas2_media.tar.gz    ├── mnt/nas2/media/
                                             ├── mnt_nas3_documents.tar.gz│   └── ...
                                             ├── backup_log.json          └── mnt/nas3/documents/
                                             └── backup_summary.txt           └── ...
```

---

## Prerequisites

- **Python 3.10+**
- Source directories must be **pre-mounted** into the environment (Kubernetes pod volumes for NFS/SMB shares)

---

## Setup

```bash
# 1. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure
cp .env.example .env             # then edit .env with your values
```

> **Security:** `.env` is listed in `.gitignore` and will never be committed. Do not remove it from `.gitignore`.

---

## Configuration

All settings live in `.env`. CLI flags override `.env` values where available.

| Variable | Required | Description |
|---|---|---|
| `SOURCE_DIRS` | Yes* | Comma-separated absolute paths of directories to back up |
| `BACKUP_DIR` | No | Destination path for snapshots (default: `./backups`) |
| `RESTORE_BACKUP_DIR` | Yes* | Snapshot directory to restore from |
| `RESTORE_DIR` | Yes* | Destination root where files will be extracted |

*`SOURCE_DIRS` is only required if `directory-filter.txt` has no entries. `RESTORE_BACKUP_DIR` and `RESTORE_DIR` are only required when running `restore.py` without CLI flags.

`.env.example`:
```dotenv
# ─── Source Directories ───────────────────────────────────────────────────────
# Comma-separated list of absolute paths to back up.
# Overridden by directory-filter.txt if that file has entries.
SOURCE_DIRS=/mnt/nas1/projects,/mnt/nas2/media

# ─── Backup Settings ──────────────────────────────────────────────────────────
BACKUP_DIR=./backups

# ─── Restore Settings ─────────────────────────────────────────────────────────
RESTORE_BACKUP_DIR=./backups/2026-03-10T15-00-00
RESTORE_DIR=./restored
```

---

## Filtering with `directory-filter.txt`

By default all directories listed in `SOURCE_DIRS` are backed up. To manage the list in a file instead, edit `directory-filter.txt`:

```
# Back up these directories
/mnt/nas1/projects
/mnt/nas2/media
/mnt/nas3/documents
```

- Lines starting with `#` are comments and are ignored.
- When the file has entries it takes precedence over `SOURCE_DIRS` in `.env`.
- Leave the file empty (or with only comments) to fall back to `SOURCE_DIRS`.

---

## Backup

### Running the backup

```bash
python backup.py [OPTIONS]

Options:
  --output-dir DIR    Override BACKUP_DIR from .env
  --dry-run           Discover and count files without writing any data
```

Examples:

```bash
# Full backup using .env settings
python backup.py

# Test run — see what would be backed up without touching the filesystem
python backup.py --dry-run

# Write the snapshot to a custom directory
python backup.py --output-dir /mnt/backup/storage
```

### Output directory layout

Each run creates a timestamped snapshot directory. One `.tar.gz` archive is created per source directory, named after its full path with `/` replaced by `_`:

```
backups/
└── 2026-03-10T15-00-00/
    ├── mnt_nas1_projects.tar.gz    ← archive for /mnt/nas1/projects
    ├── mnt_nas2_media.tar.gz       ← archive for /mnt/nas2/media
    ├── mnt_nas3_documents.tar.gz   ← archive for /mnt/nas3/documents
    ├── backup_log.json             ← machine-readable log
    └── backup_summary.txt          ← human-readable report
```

Inside each archive, the source directory is stored with its full path (leading `/` stripped), e.g. `mnt_nas1_projects.tar.gz` contains:

```
mnt/nas1/projects/
mnt/nas1/projects/file1.txt
mnt/nas1/projects/subdir/file2.txt
```

This guarantees unique archive names even when two source directories share the same basename (e.g. `/path1/Books` and `/path2/Books` → `path1_Books.tar.gz` and `path2_Books.tar.gz`).

### Log files

**`backup_log.json`** — machine-readable:

```json
{
  "started_at": "2026-03-10T15:00:00+00:00",
  "finished_at": "2026-03-10T15:14:30+00:00",
  "duration_seconds": 870,
  "directories": [
    { "path": "/mnt/nas1/projects", "archive": "/backups/2026-03-10T15-00-00/mnt_nas1_projects.tar.gz", "status": "ok", "file_count": 4821, "archive_size_mb": 1536.2, "duration_seconds": 510, "errors": [] },
    { "path": "/mnt/nas2/media",    "archive": "/backups/2026-03-10T15-00-00/mnt_nas2_media.tar.gz",    "status": "ok", "file_count": 312,  "archive_size_mb": 512.3,  "duration_seconds": 360, "errors": [] }
  ],
  "totals": { "directories": 2, "files": 5133, "archive_size_mb": 2048.5, "errors": 0 }
}
```

**`backup_summary.txt`** — human-readable:

```
Storage Backup Summary
============================================================
Started:   2026-03-10T15:00:00+00:00
Finished:  2026-03-10T15:14:30+00:00
Duration:  870s (14.5 min)

Directories backed up: 2
Total files:           5133
Archive size:          2048.5 MB
Errors:                0

────────────────────────────────────────────────────────────
Directories:
  [OK     ] /mnt/nas1/projects  →  mnt_nas1_projects.tar.gz  (4821 files, 1536.2 MB, 510s)
  [OK     ] /mnt/nas2/media  →  mnt_nas2_media.tar.gz  (312 files, 512.3 MB, 360s)
```

Exit codes: `0` = all directories OK, `1` = one or more directories had `status: error`.

---

## Restore

### Running the restore

```bash
python restore.py [OPTIONS]

Options:
  --backup-dir PATH   Path to a snapshot directory. Overrides RESTORE_BACKUP_DIR from .env
  --restore-dir PATH  Destination root for extracted files. Overrides RESTORE_DIR from .env
  --force             Overwrite existing files (default: skip them)
  --dry-run           Show what would be extracted without writing files
```

Examples:

```bash
# Restore using .env settings
python restore.py

# Restore a specific snapshot to a specific location
python restore.py --backup-dir backups/2026-03-10T15-00-00 --restore-dir /mnt/restore

# Preview what would be extracted
python restore.py --backup-dir backups/2026-03-10T15-00-00 --restore-dir /mnt/restore --dry-run

# Re-run and overwrite existing files
python restore.py --backup-dir backups/2026-03-10T15-00-00 --restore-dir /mnt/restore --force
```

Restore is **idempotent** by default: files that already exist at the destination are skipped unless `--force` is passed.

### What gets restored

All `.tar.gz` archives found in the snapshot directory are extracted automatically. The full path hierarchy stored inside each archive is recreated under `RESTORE_DIR`:

```
/mnt/restore/
├── mnt/
│   ├── nas1/
│   │   └── projects/       ← restored from mnt_nas1_projects.tar.gz
│   │       └── ...
│   └── nas2/
│       └── media/          ← restored from mnt_nas2_media.tar.gz
│           └── ...
└── restore_summary.txt     ← written after restore completes
```

### Restore summary

**`restore_summary.txt`** — written to the restore directory:

```
Storage Restore Summary
============================================================
Started:    2026-03-10T16:00:00+00:00
Finished:   2026-03-10T16:12:10+00:00
Duration:   730s (12.2 min)

Archives processed: 2
Files extracted:    5133
Files skipped:      0
Errors:             0

────────────────────────────────────────────────────────────
Archives:
  [OK     ] mnt_nas1_projects.tar.gz  (4821 extracted, 0 skipped, 510s)
  [OK     ] mnt_nas2_media.tar.gz  (312 extracted, 0 skipped, 220s)
```

Exit codes: `0` = all archives OK, `1` = one or more archives had `status: error`.

---

## Known Limitations

| Limitation | Behaviour |
|---|---|
| Missing source directory | Recorded as `status: error`; remaining directories continue |
| Large files / memory | Uses Python's `tarfile` streaming — does not load files into memory |
| NFS/SMB authentication | Handled entirely by the Kubernetes volume mount; the script requires no credentials |
| File permissions and ownership | Restored files take the permissions of the extracting process; original ownership is not preserved |
