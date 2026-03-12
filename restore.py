#!/usr/bin/env python3
"""
Storage Restore Tool
    Eugen Marin, 2026-03-12 - ARRC DevOps

Restores a Storage backup snapshot (created by backup.py) by extracting each
.tar.gz archive into a destination directory, recreating the original hierarchy.
"""

import argparse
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


# ─── Configuration ────────────────────────────────────────────────────────────

def load_config(args):
    backup_dir = Path(args.backup_dir or os.getenv("RESTORE_BACKUP_DIR", ""))
    restore_dir = Path(args.restore_dir or os.getenv("RESTORE_DIR", ""))

    if not backup_dir or not str(backup_dir):
        console.print(
            "[bold red]ERROR:[/] No backup directory specified. "
            "Use --backup-dir or set RESTORE_BACKUP_DIR in .env."
        )
        sys.exit(1)
    if not restore_dir or not str(restore_dir):
        console.print(
            "[bold red]ERROR:[/] No restore directory specified. "
            "Use --restore-dir or set RESTORE_DIR in .env."
        )
        sys.exit(1)
    if not backup_dir.exists():
        console.print(f"[bold red]ERROR:[/] Backup directory does not exist: {backup_dir}")
        sys.exit(1)

    return {
        "backup_dir":  backup_dir,
        "restore_dir": restore_dir,
        "force":       args.force,
        "dry_run":     args.dry_run,
    }


# ─── Helpers ──────────────────────────────────────────────────────────────────

def find_archives(backup_dir: Path) -> list:
    """Return all .tar.gz files in the snapshot directory, sorted by name."""
    return sorted(backup_dir.glob("*.tar.gz"))


# ─── Per-Archive Restore ──────────────────────────────────────────────────────

def restore_archive(archive_path: Path, restore_dir: Path, force: bool, dry_run: bool) -> dict:
    """
    Extract a single .tar.gz archive into restore_dir, preserving the full
    path hierarchy stored inside the archive.

    Without --force: members whose destination already exists are skipped.
    With --force: existing files are overwritten.

    Returns a result dict.
    """
    start = time.time()
    result = {
        "archive":         archive_path.name,
        "status":          "ok",
        "files_extracted": 0,
        "files_skipped":   0,
        "errors":          [],
    }

    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            members = tar.getmembers()
            files = [m for m in members if m.isfile()]

            for member in files:
                dest = restore_dir / member.name

                if dest.exists() and not force:
                    result["files_skipped"] += 1
                    continue

                if dry_run:
                    action = "overwrite" if dest.exists() else "extract"
                    console.print(f"    [dim][dry-run] Would {action}: {dest}[/]")
                    result["files_extracted"] += 1
                    continue

                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as src_f, open(dest, "wb") as dst_f:
                        dst_f.write(src_f.read())
                    result["files_extracted"] += 1
                except Exception as e:
                    result["errors"].append(f"{member.name}: {e}")

    except Exception as e:
        result["status"] = "error"
        result["errors"].append(f"Cannot open archive: {e}")
        result["duration_seconds"] = round(time.time() - start, 1)
        return result

    if result["errors"]:
        result["status"] = "partial"
    result["duration_seconds"] = round(time.time() - start, 1)
    return result


# ─── Summary & Logging ────────────────────────────────────────────────────────

def write_summary(restore_dir: Path, log: dict):
    summary_lines = [
        "Storage Restore Summary",
        "=" * 60,
        f"Started:    {log['started_at']}",
        f"Finished:   {log['finished_at']}",
        f"Duration:   {log['duration_seconds']}s ({log['duration_seconds'] / 60:.1f} min)",
        "",
        f"Archives processed: {log['totals']['archives']}",
        f"Files extracted:    {log['totals']['files_extracted']}",
        f"Files skipped:      {log['totals']['files_skipped']}",
        f"Errors:             {log['totals']['errors']}",
        "",
        "─" * 60,
        "Archives:",
    ]
    for a in log["archives"]:
        status_icon = "OK" if a["status"] == "ok" else ("PARTIAL" if a["status"] == "partial" else "ERROR")
        summary_lines.append(
            f"  [{status_icon:7s}] {a['archive']}  "
            f"({a.get('files_extracted', 0)} extracted, "
            f"{a.get('files_skipped', 0)} skipped, "
            f"{a.get('duration_seconds', 0)}s)"
        )
        for err in a.get("errors", []):
            summary_lines.append(f"           ! {err}")

    summary_text = "\n".join(summary_lines)
    restore_dir.mkdir(parents=True, exist_ok=True)
    (restore_dir / "restore_summary.txt").write_text(summary_text, encoding="utf-8")
    return summary_text


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Storage Restore Tool")
    parser.add_argument("--backup-dir",  help="Path to a snapshot directory (e.g. backups/2026-03-10T15-00-00). Overrides RESTORE_BACKUP_DIR from .env")
    parser.add_argument("--restore-dir", help="Destination root for extracted files. Overrides RESTORE_DIR from .env")
    parser.add_argument("--force",   action="store_true", help="Overwrite existing files (default: skip them)")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be extracted without writing files")
    args = parser.parse_args()

    cfg = load_config(args)

    archives = find_archives(cfg["backup_dir"])
    if not archives:
        console.print(f"[bold red]ERROR:[/] No .tar.gz archives found in {cfg['backup_dir']}")
        sys.exit(1)

    console.print(Panel.fit(
        f"[bold cyan]Storage Restore[/]\n"
        f"Backup dir  : {cfg['backup_dir']}\n"
        f"Restore dir : {cfg['restore_dir']}\n"
        f"Archives    : {len(archives)}\n"
        f"Force       : {cfg['force']}\n"
        f"Dry-run     : {cfg['dry_run']}",
        title="Configuration"
    ))

    console.print("[bold]Archives to restore:[/]")
    for a in archives:
        console.print(f"  {a.name}")
    console.print()

    if not cfg["dry_run"]:
        cfg["restore_dir"].mkdir(parents=True, exist_ok=True)

    started_at = datetime.now(timezone.utc)
    archive_results = []

    console.print(f"[bold]Restoring {len(archives)} archives...[/]")

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Archives", total=len(archives))

        for archive_path in archives:
            result = restore_archive(archive_path, cfg["restore_dir"], cfg["force"], cfg["dry_run"])
            archive_results.append(result)
            status_color = "green" if result["status"] == "ok" else (
                "yellow" if result["status"] == "partial" else "red"
            )
            progress.console.print(
                f"  [{status_color}]{result['status'].upper():7s}[/]  "
                f"{result['archive']}  "
                f"({result.get('files_extracted', 0)} extracted, "
                f"{result.get('files_skipped', 0)} skipped, "
                f"{result.get('duration_seconds', 0)}s)"
            )
            for err in result.get("errors", []):
                progress.console.print(f"           [dim]! {err}[/]")
            progress.advance(task)

    finished_at = datetime.now(timezone.utc)
    duration = round((finished_at - started_at).total_seconds(), 1)

    total_extracted = sum(r.get("files_extracted", 0) for r in archive_results)
    total_skipped   = sum(r.get("files_skipped",   0) for r in archive_results)
    error_count     = sum(1 for r in archive_results if r["status"] == "error")

    log = {
        "started_at":       started_at.isoformat(),
        "finished_at":      finished_at.isoformat(),
        "duration_seconds": duration,
        "backup_dir":       str(cfg["backup_dir"]),
        "restore_dir":      str(cfg["restore_dir"]),
        "archives":         archive_results,
        "totals": {
            "archives":        len(archives),
            "files_extracted": total_extracted,
            "files_skipped":   total_skipped,
            "errors":          error_count,
        },
    }

    if not cfg["dry_run"]:
        write_summary(cfg["restore_dir"], log)

    console.print()
    table = Table(title="Restore Summary", show_header=True, header_style="bold cyan")
    table.add_column("Metric", style="dim")
    table.add_column("Value", justify="right")
    table.add_row("Duration",        f"{duration}s ({duration / 60:.1f} min)")
    table.add_row("Archives",        str(len(archives)))
    table.add_row("Files extracted", str(total_extracted))
    table.add_row("Files skipped",   str(total_skipped))
    table.add_row("Errors",          str(error_count))
    console.print(table)

    if not cfg["dry_run"]:
        console.print(f"\nRestored to [green]{cfg['restore_dir']}[/]")
        console.print(f"Summary saved to [green]{cfg['restore_dir'] / 'restore_summary.txt'}[/]")

    sys.exit(0 if error_count == 0 else 1)


if __name__ == "__main__":
    main()
