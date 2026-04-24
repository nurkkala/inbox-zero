"""Execute inbox recommendations: archive, flag, and unsubscribe via Gmail API."""

from __future__ import annotations

import json
import re
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import typer
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from rich.console import Console
from rich.progress import Progress, BarColumn, TextColumn, TimeElapsedColumn, SpinnerColumn

from inbox_zero.config import load_config
from inbox_zero.logging_config import get_logger, set_verbose, setup_logging
from inbox_zero.models import (
    Action, RecommendationsReport, StatSnapshot, UndoRecord,
    UnsubscribeAttempt, UnsubscribeMethod, UnsubscribeStatus,
)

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


def chunk(lst, size):
    for i in range(0, len(lst), size):
        yield lst[i : i + size]


def batch_modify(service, ids: list[str], add_labels: list[str], remove_labels: list[str]) -> int:
    count = 0
    for batch in chunk(ids, BATCH_MODIFY_LIMIT):
        service.users().messages().batchModify(
            userId="me",
            body={"ids": batch, "addLabelIds": add_labels, "removeLabelIds": remove_labels},
        ).execute()
        count += len(batch)
    return count


def parse_unsubscribe_header(header_value: str) -> list[tuple[str, str]]:
    """Return list of (type, value): 'http' or 'mailto'."""
    results = []
    for match in re.finditer(r"<([^>]+)>", header_value):
        val = match.group(1).strip()
        if val.startswith("http://") or val.startswith("https://"):
            results.append(("http", val))
        elif val.startswith("mailto:"):
            results.append(("mailto", val[7:]))
    return results


def fetch_unsubscribe_header(service, message_id: str) -> tuple[str, str]:
    """Fetch List-Unsubscribe and List-Unsubscribe-Post headers for one message."""
    response = service.users().messages().get(
        userId="me",
        id=message_id,
        format="metadata",
        metadataHeaders=["List-Unsubscribe", "List-Unsubscribe-Post"],
    ).execute()
    headers = {
        h["name"].lower(): h["value"]
        for h in response.get("payload", {}).get("headers", [])
    }
    return (
        headers.get("list-unsubscribe", ""),
        headers.get("list-unsubscribe-post", ""),
    )


def do_http_unsubscribe(url: str, one_click: bool) -> bool:
    try:
        if one_click:
            data = b"List-Unsubscribe=One-Click"
            req = urllib.request.Request(url, data=data, method="POST")
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        else:
            req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status < 400
    except Exception as exc:
        log.warning("HTTP unsubscribe failed for %s: %s", url, exc)
        return False


def do_mailto_unsubscribe(service, to_address: str, sender: str) -> bool:
    try:
        import base64
        from email.mime.text import MIMEText
        msg = MIMEText("")
        msg["to"] = to_address
        msg["subject"] = "Unsubscribe"
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        service.users().messages().send(
            userId="me", body={"raw": raw}
        ).execute()
        log.info("Sent mailto unsubscribe to %s (sender: %s)", to_address, sender)
        return True
    except Exception as exc:
        log.warning("mailto unsubscribe failed for %s: %s", to_address, exc)
        return False


def load_unsubscribe_log(path: Path) -> dict[str, UnsubscribeAttempt]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    return {k: UnsubscribeAttempt.model_validate(v) for k, v in raw.items()}


def save_unsubscribe_log(log_data: dict[str, UnsubscribeAttempt], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({k: v.model_dump(mode="json") for k, v in log_data.items()}, indent=2)
    )


def unsubscribe_sender(
    service,
    sender: str,
    message_ids: list[str],
    list_unsubscribe: str,
    unsub_log: dict[str, UnsubscribeAttempt],
    log_path: Path,
) -> bool:
    """Attempt to unsubscribe from a sender. Records result in unsub_log."""
    unsub_header = list_unsubscribe
    unsub_post = ""

    if not unsub_header and message_ids:
        unsub_header, unsub_post = fetch_unsubscribe_header(service, message_ids[0])
        log.debug("Fetched List-Unsubscribe for %s: %s", sender, unsub_header)

    if not unsub_header:
        log.warning("No List-Unsubscribe header for sender: %s", sender)
        unsub_log[sender] = UnsubscribeAttempt(
            sender=sender, attempted_at=datetime.now(timezone.utc),
            method=UnsubscribeMethod.none, status=UnsubscribeStatus.no_header,
        )
        save_unsubscribe_log(unsub_log, log_path)
        return False

    one_click = "List-Unsubscribe=One-Click" in unsub_post
    options = parse_unsubscribe_header(unsub_header)

    # Prefer HTTP
    for kind, value in options:
        if kind == "http":
            success = do_http_unsubscribe(value, one_click)
            unsub_log[sender] = UnsubscribeAttempt(
                sender=sender, attempted_at=datetime.now(timezone.utc),
                method=UnsubscribeMethod.http, url=value,
                status=UnsubscribeStatus.success if success else UnsubscribeStatus.failed,
            )
            save_unsubscribe_log(unsub_log, log_path)
            if success:
                log.info("HTTP unsubscribe succeeded for %s", sender)
                return True

    # Fall back to mailto
    for kind, value in options:
        if kind == "mailto":
            success = do_mailto_unsubscribe(service, value, sender)
            unsub_log[sender] = UnsubscribeAttempt(
                sender=sender, attempted_at=datetime.now(timezone.utc),
                method=UnsubscribeMethod.mailto, url=value,
                status=UnsubscribeStatus.success if success else UnsubscribeStatus.failed,
            )
            save_unsubscribe_log(unsub_log, log_path)
            if success:
                return True

    return False


def append_stat_snapshot(report: RecommendationsReport, config) -> None:
    from inbox_zero.models import ClassifiedMessage
    import json as _json
    try:
        raw = _json.loads(config.classified_file.read_text())
        messages = [ClassifiedMessage.model_validate(m) for m in raw]
        from collections import Counter
        by_cat = Counter(m.category.value for m in messages)
        unread = sum(1 for m in messages if "UNREAD" in m.labels)
        snap = StatSnapshot(
            timestamp=datetime.now(timezone.utc),
            inbox_total=len(messages),
            unread=unread,
            by_category=dict(by_cat),
        )
        config.stats_file.parent.mkdir(exist_ok=True)
        with open(config.stats_file, "a") as f:
            f.write(snap.model_dump_json() + "\n")
    except Exception as exc:
        log.warning("Could not append stat snapshot: %s", exc)


@app.command()
def main(
    input: Path = typer.Option(None, help="Recommendations JSON"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview actions without modifying Gmail"),
    skip_unsubscribe: bool = typer.Option(False, "--skip-unsubscribe"),
    verbose: bool = typer.Option(False, "--verbose"),
):
    setup_logging("execute")
    set_verbose(verbose)
    config = load_config()
    if input is None:
        input = config.recommendations_file

    report = RecommendationsReport.model_validate_json(input.read_text())
    log.info("Loaded recommendations: %s", report.summary)

    archive_ids = [r.id for r in report.actions if r.action == Action.archive]
    flag_ids = [r.id for r in report.actions if r.action == Action.flag]
    unsub_groups = [g for g in report.newsletter_groups if g.action == Action.unsubscribe_candidate]

    mode = "[bold yellow]DRY RUN[/bold yellow]" if dry_run else "[bold green]LIVE[/bold green]"
    console.print(f"\nExecuting recommendations {mode}\n")
    console.print(f"  Archive:     {len(archive_ids):,} messages")
    console.print(f"  Flag:        {len(flag_ids):,} messages")
    console.print(f"  Unsubscribe: {len(unsub_groups)} senders")

    if dry_run:
        console.print("\n[dim]Dry run — no changes made.[/dim]")
        if unsub_groups:
            unsub_log = load_unsubscribe_log(config.unsubscribe_log_file)
            console.print("\nUnsubscribe candidates:")
            for g in unsub_groups:
                prior = unsub_log.get(g.sender)
                if prior and prior.status == UnsubscribeStatus.success:
                    note = "[green](already unsubscribed)[/green]"
                elif prior and prior.status == UnsubscribeStatus.failed:
                    note = "[yellow](previous attempt failed)[/yellow]"
                elif not g.has_unsubscribe:
                    note = "[dim](no header — would skip)[/dim]"
                else:
                    note = "[dim](has unsubscribe)[/dim]"
                console.print(f"  {g.sender:<45} {g.message_count:>4} msgs  {note}")
        return

    creds = get_credentials()
    service = build("gmail", "v1", credentials=creds)

    archived_ids: list[str] = []
    flagged_ids: list[str] = []
    unsubscribed_senders: list[str] = []

    # Archive
    if archive_ids:
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            TimeElapsedColumn(),
        ) as progress:
            task = progress.add_task("Archiving...", total=len(archive_ids))
            for batch in chunk(archive_ids, BATCH_MODIFY_LIMIT):
                service.users().messages().batchModify(
                    userId="me",
                    body={"ids": batch, "removeLabelIds": ["INBOX"]},
                ).execute()
                archived_ids.extend(batch)
                progress.advance(task, len(batch))
        log.info("Archived %d messages", len(archived_ids))
        console.print(f"[green]✓[/green] Archived {len(archived_ids):,} messages")

    # Flag
    if flag_ids:
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            TimeElapsedColumn(),
        ) as progress:
            task = progress.add_task("Flagging...", total=len(flag_ids))
            for batch in chunk(flag_ids, BATCH_MODIFY_LIMIT):
                service.users().messages().batchModify(
                    userId="me",
                    body={"ids": batch, "addLabelIds": ["IMPORTANT"]},
                ).execute()
                flagged_ids.extend(batch)
                progress.advance(task, len(batch))
        log.info("Flagged %d messages", len(flagged_ids))
        console.print(f"[green]✓[/green] Flagged {len(flagged_ids):,} messages as important")

    # Unsubscribe
    if unsub_groups and not skip_unsubscribe:
        unsub_log = load_unsubscribe_log(config.unsubscribe_log_file)

        # Filter out senders already successfully unsubscribed
        already_done = {
            s for s, a in unsub_log.items()
            if a.status == UnsubscribeStatus.success
        }
        pending = [g for g in unsub_groups if g.sender not in already_done]
        skipped_done = len(unsub_groups) - len(pending)

        if skipped_done:
            console.print(f"  [dim]Skipping {skipped_done} already-unsubscribed senders[/dim]")

        skipped_failed = 0
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total} senders"),
            TimeElapsedColumn(),
        ) as progress:
            task = progress.add_task("Unsubscribing...", total=len(pending))
            for group in pending:
                success = unsubscribe_sender(
                    service, group.sender, group.message_ids, group.list_unsubscribe,
                    unsub_log, config.unsubscribe_log_file,
                )
                if success:
                    unsubscribed_senders.append(group.sender)
                    batch_modify(service, group.message_ids, [], ["INBOX"])
                    archived_ids.extend(group.message_ids)
                    log.info("Unsubscribed and archived %d msgs from %s", len(group.message_ids), group.sender)
                else:
                    skipped_failed += 1
                    log.warning("Could not unsubscribe from %s", group.sender)
                progress.advance(task)

        console.print(
            f"[green]✓[/green] Unsubscribed from {len(unsubscribed_senders)} senders "
            f"({skipped_failed} failed, {skipped_done} already done)"
        )

    # Update inbox_classified.json: strip INBOX label from archived messages
    if archived_ids and config.classified_file.exists():
        archived_set = set(archived_ids)
        raw = json.loads(config.classified_file.read_text())
        for msg in raw:
            if msg["id"] in archived_set and "INBOX" in msg.get("labels", []):
                msg["labels"] = [l for l in msg["labels"] if l != "INBOX"]
        config.classified_file.write_text(json.dumps(raw, indent=2))
        log.info("Removed INBOX label from %d archived messages in %s", len(archived_ids), config.classified_file)

    # Save undo record
    undo = UndoRecord(
        executed_at=datetime.now(timezone.utc),
        archived_ids=archived_ids,
        flagged_ids=flagged_ids,
        unsubscribed_senders=unsubscribed_senders,
    )
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    config.undo_dir.mkdir(parents=True, exist_ok=True)
    undo_file = config.undo_dir / f"undo_{timestamp}.json"
    undo_file.write_text(undo.model_dump_json(indent=2))
    log.info("Undo record saved to %s", undo_file)
    console.print(f"\n[dim]Undo record saved: {undo_file}[/dim]")

    append_stat_snapshot(report, config)

    console.print("\n[bold green]Done.[/bold green]")


if __name__ == "__main__":
    app()
