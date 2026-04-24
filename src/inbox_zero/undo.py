"""Undo the last execute run by re-adding archived messages to the inbox."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import typer
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from rich.console import Console
from rich.progress import Progress, BarColumn, TextColumn, TimeElapsedColumn

from inbox_zero.config import load_config
from inbox_zero.logging_config import get_logger, set_verbose, setup_logging
from inbox_zero.models import UndoRecord

app = typer.Typer()
console = Console()
log = get_logger(__name__)

BATCH_MODIFY_LIMIT = 1000


def get_credentials() -> Credentials:
    raw = subprocess.check_output(
        ["gws", "auth", "export", "--unmasked"], stderr=subprocess.DEVNULL
    )
    data = json.loads(raw)
    return Credentials(
        token=None,
        refresh_token=data["refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=data["client_id"],
        client_secret=data["client_secret"],
    )


def find_latest_undo_file(undo_dir: Path) -> Path | None:
    files = sorted(undo_dir.glob("undo_*.json"), reverse=True)
    return files[0] if files else None


def chunk(lst, size):
    for i in range(0, len(lst), size):
        yield lst[i : i + size]


@app.command()
def main(
    undo_file: Path = typer.Option(None, help="Specific undo file; defaults to most recent"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
    verbose: bool = typer.Option(False, "--verbose"),
):
    setup_logging("undo")
    set_verbose(verbose)
    config = load_config()

    if undo_file is None:
        undo_file = find_latest_undo_file(config.undo_dir)
        if undo_file is None:
            console.print("[red]No undo files found in logs/undo/[/red]")
            raise typer.Exit(1)

    record = UndoRecord.model_validate_json(undo_file.read_text())

    console.print(f"\nUndo record: [bold]{undo_file.name}[/bold]")
    console.print(f"  Executed at:  {record.executed_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")
    console.print(f"  Archived:     {len(record.archived_ids):,} messages")
    console.print(f"  Flagged:      {len(record.flagged_ids):,} messages")
    console.print(f"  Unsubscribed: {len(record.unsubscribed_senders)} senders")

    if record.unsubscribed_senders:
        console.print(
            "\n[yellow]Note: Unsubscriptions cannot be reversed automatically. "
            "You will need to re-subscribe manually to:[/yellow]"
        )
        for sender in record.unsubscribed_senders:
            console.print(f"  - {sender}")

    if not yes:
        typer.confirm(
            f"\nRestore {len(record.archived_ids):,} messages to inbox?",
            abort=True,
        )

    creds = get_credentials()
    service = build("gmail", "v1", credentials=creds)

    if record.archived_ids:
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            TimeElapsedColumn(),
        ) as progress:
            task = progress.add_task("Restoring to inbox...", total=len(record.archived_ids))
            for batch in chunk(record.archived_ids, BATCH_MODIFY_LIMIT):
                service.users().messages().batchModify(
                    userId="me",
                    body={"ids": batch, "addLabelIds": ["INBOX"]},
                ).execute()
                progress.advance(task, len(batch))
        log.info("Restored %d messages to inbox", len(record.archived_ids))
        console.print(f"[green]✓[/green] Restored {len(record.archived_ids):,} messages to inbox")

    if record.flagged_ids:
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            TimeElapsedColumn(),
        ) as progress:
            task = progress.add_task("Removing importance flags...", total=len(record.flagged_ids))
            for batch in chunk(record.flagged_ids, BATCH_MODIFY_LIMIT):
                service.users().messages().batchModify(
                    userId="me",
                    body={"ids": batch, "removeLabelIds": ["IMPORTANT"]},
                ).execute()
                progress.advance(task, len(batch))
        log.info("Removed IMPORTANT label from %d messages", len(record.flagged_ids))
        console.print(f"[green]✓[/green] Removed importance flags from {len(record.flagged_ids):,} messages")

    console.print("\n[bold green]Undo complete.[/bold green]")


if __name__ == "__main__":
    app()
