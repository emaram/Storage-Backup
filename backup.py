#!/usr/bin/env python3
"""
Storage Backup Tool
    Eugen Marin, 2026-03-12 - ARRC DevOps

Backs up a list of NAS directories (NFS/SMB, pre-mounted) into one compressed
archive per directory, stored in a timestamped snapshot directory.
"""

import argparse
import json
import os
import sys
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn, TimeElapsedColumn
from rich.table import Table

load_dotenv()
console = Console()

DIR_FILTER_FILE = Path(__file__).parent / "directory-filter.txt"


# ─── Directory Filter ─────────────────────────────────────────────────────────

def load_dirs_filter() -> list:
    """
    Read directory-filter.txt and return a list of absolute directory paths.
    Lines starting with '#' and blank lines are ignored.
    Returns an empty list if the file is absent or contains no entries,
    in which case SOURCE_DIRS from .env is used instead.
    """
    if not DIR_FILTER_FILE.exists():
        return []
    dirs = []
    for line in DIR_FILTER_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        dirs.append(line)
    return dirs


# ─── Configuration ────────────────────────────────────────────────────────────

def load_config(args):
    filter_dirs = load_dirs_filter()
    env_dirs = [d.strip() for d in os.getenv("SOURCE_DIRS", "").split(",") if d.strip()]
    source_dirs = filter_dirs or env_dirs

    cfg = {
        "source_dirs": [Path(d) for d in source_dirs],
        "backup_dir":  Path(args.output_dir or os.getenv("BACKUP_DIR", "./backups")),
        "dry_run":     args.dry_run,
    }

    if not cfg["source_dirs"]:
        console.print(
            "[bold red]ERROR:[/] No source directories configured. "
            "Add entries to directory-filter.txt or set SOURCE_DIRS in .env."
        )
        sys.exit(1)

    return cfg


# ─── Helpers ──────────────────────────────────────────────────────────────────

def safe_json_dump(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)


def count_files(path: Path) -> int:
    """Recursively count regular files under path."""
    try:
        return sum(1 for p in path.rglob("*") if p.is_file())
    except Exception:
        return 0


def archive_name_for(src: Path) -> str:
    """
    Derive an archive filename from the full path of src, replacing '/' with '_'
    and stripping the leading '_'.  This guarantees uniqueness for any two
    distinct paths, even when they share the same basename.

    Examples:
      /mnt/nas1/projects  →  mnt_nas1_projects.tar.gz
      /path1/Books        →  path1_Books.tar.gz
      /path2/Books        →  path2_Books.tar.gz
    """
    return str(src).lstrip("/").replace("/", "_") + ".tar.gz"


# ─── Per-Directory Backup ─────────────────────────────────────────────────────

def backup_directory(src: Path, archive_path: Path, dry_run: bool) -> dict:
    """
    Compress a single source directory into its own archive_path (.tar.gz).
    When dry_run=True, no files are written — only validation and file counting occur.
    Returns a result dict.
    """
    start = time.time()
    result = {
        "path": str(src),
        "archive": str(archive_path) if not dry_run else None,
        "status": "ok",
        "file_count": 0,
        "archive_size_mb": 0.0,
        "errors": [],
    }

    if not src.exists():
        result["status"] = "error"
        result["errors"].append(f"Path does not exist: {src}")
        result["duration_seconds"] = round(time.time() - start, 1)
        return result

    if not src.is_dir():
        result["status"] = "error"
        result["errors"].append(f"Not a directory: {src}")
        result["duration_seconds"] = round(time.time() - start, 1)
        return result

    result["file_count"] = count_files(src)

    if dry_run:
        result["duration_seconds"] = round(time.time() - start, 1)
        return result

    try:
        # Strip leading '/' so archive paths are relative (e.g. mnt/nas/projects/...)
        arcname = str(src).lstrip("/")
        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(str(src), arcname=arcname, recursive=True)
        result["archive_size_mb"] = round(archive_path.stat().st_size / (1024 * 1024), 2)
    except Exception as e:
        result["status"] = "error"
        result["errors"].append(str(e))

    result["duration_seconds"] = round(time.time() - start, 1)
    return result


# ─── Summary & Logging ────────────────────────────────────────────────────────

def write_logs(snapshot_dir: Path, log: dict):
    safe_json_dump(snapshot_dir / "backup_log.json", log)

    summary_lines = [
        "Storage Backup Summary",
        "=" * 60,
        f"Started:   {log['started_at']}",
        f"Finished:  {log['finished_at']}",
        f"Duration:  {log['duration_seconds']}s ({log['duration_seconds'] / 60:.1f} min)",
        "",
        f"Directories backed up: {log['totals']['directories']}",
        f"Total files:           {log['totals']['files']}",
        f"Archive size:          {log['totals']['archive_size_mb']:.1f} MB",
        f"Errors:                {log['totals']['errors']}",
        "",
        "─" * 60,
        "Directories:",
    ]
    for d in log["directories"]:
        status_icon = "OK" if d["status"] == "ok" else "ERROR"
        archive_label = Path(d["archive"]).name if d.get("archive") else "—"
        summary_lines.append(
            f"  [{status_icon:7s}] {d['path']}  →  {archive_label}  "
            f"({d.get('file_count', 0)} files, {d.get('archive_size_mb', 0.0):.1f} MB, {d.get('duration_seconds', 0)}s)"
        )
        for err in d.get("errors", []):
            summary_lines.append(f"           ! {err}")

    summary_text = "\n".join(summary_lines)
    (snapshot_dir / "backup_summary.txt").write_text(summary_text, encoding="utf-8")
    return summary_text


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Storage Backup Tool")
    parser.add_argument("--output-dir", help="Override BACKUP_DIR from .env")
    parser.add_argument("--dry-run", action="store_true", help="Discover and log without writing files")
    args = parser.parse_args()

    cfg = load_config(args)

    filter_source = "directory-filter.txt" if load_dirs_filter() else "SOURCE_DIRS (.env)"
    console.print(Panel.fit(
        f"[bold cyan]Storage Backup[/]\n"
        f"Directories : {len(cfg['source_dirs'])} (from {filter_source})\n"
        f"Destination : {cfg['backup_dir']}\n"
        f"Dry-run     : {cfg['dry_run']}",
        title="Configuration"
    ))

    console.print("[bold]Source directories:[/]")
    for src in cfg["source_dirs"]:
        marker = "[green]✓[/]" if src.exists() else "[red]✗ (not found)[/]"
        console.print(f"  {marker}  {src}")
    console.print()

    # Create timestamped snapshot directory
    started_at = datetime.now(timezone.utc)
    ts = started_at.strftime("%Y-%m-%dT%H-%M-%S")
    snapshot_dir = cfg["backup_dir"] / ts
    if not cfg["dry_run"]:
        snapshot_dir.mkdir(parents=True, exist_ok=True)
    console.print(f"Snapshot dir: [green]{snapshot_dir}[/]\n")

    dir_results = []

    console.print(f"[bold]Backing up {len(cfg['source_dirs'])} directories...[/]")

    if cfg["dry_run"]:
        for src in cfg["source_dirs"]:
            archive_path = snapshot_dir / archive_name_for(src)
            result = backup_directory(src, archive_path, dry_run=True)
            dir_results.append(result)
            status_color = "green" if result["status"] == "ok" else "red"
            console.print(
                f"  [dim][dry-run][/]  [{status_color}]{result['status'].upper():7s}[/]  "
                f"{result['path']}  →  {archive_path.name}  "
                f"({result.get('file_count', 0)} files)"
            )
            for err in result.get("errors", []):
                console.print(f"           [dim]! {err}[/]")
    else:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("Directories", total=len(cfg["source_dirs"]))

            for src in cfg["source_dirs"]:
                archive_path = snapshot_dir / archive_name_for(src)
                result = backup_directory(src, archive_path, dry_run=False)
                dir_results.append(result)
                status_color = "green" if result["status"] == "ok" else "red"
                progress.console.print(
                    f"  [{status_color}]{result['status'].upper():7s}[/]  "
                    f"{result['path']}  →  {archive_path.name}  "
                    f"({result.get('file_count', 0)} files, "
                    f"{result.get('archive_size_mb', 0.0):.1f} MB, "
                    f"{result.get('duration_seconds', 0)}s)"
                )
                for err in result.get("errors", []):
                    progress.console.print(f"           [dim]! {err}[/]")
                progress.advance(task)

    finished_at = datetime.now(timezone.utc)
    duration = round((finished_at - started_at).total_seconds(), 1)

    total_files = sum(r.get("file_count", 0) for r in dir_results)
    error_count = sum(1 for r in dir_results if r["status"] == "error")
    total_archive_size_mb = round(sum(r.get("archive_size_mb", 0.0) for r in dir_results), 2)

    log = {
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "duration_seconds": duration,
        "directories": dir_results,
        "totals": {
            "directories": len(cfg["source_dirs"]),
            "files": total_files,
            "archive_size_mb": total_archive_size_mb,
            "errors": error_count,
        },
    }

    if not cfg["dry_run"]:
        write_logs(snapshot_dir, log)

    console.print()
    table = Table(title="Backup Summary", show_header=True, header_style="bold cyan")
    table.add_column("Metric", style="dim")
    table.add_column("Value", justify="right")
    table.add_row("Duration", f"{duration}s ({duration / 60:.1f} min)")
    table.add_row("Directories", str(log["totals"]["directories"]))
    table.add_row("Total Files", str(total_files))
    table.add_row("Total Archive Size", f"{total_archive_size_mb:.1f} MB")
    table.add_row("Errors", str(error_count))
    console.print(table)

    if not cfg["dry_run"]:
        console.print(f"\nLogs saved to [green]{snapshot_dir}[/]")

    sys.exit(0 if error_count == 0 else 1)


if __name__ == "__main__":
    main()
