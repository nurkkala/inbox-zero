"""Fetch inbox message metadata via batched Gmail API requests."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import typer
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeElapsedColumn

from inbox_zero.config import load_config
from inbox_zero.logging_config import get_logger
from inbox_zero.models import Message, State

app = typer.Typer()
log = get_logger(__name__)

HEADERS_TO_FETCH = ["From", "Subject", "Date", "List-Unsubscribe"]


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


def load_state(state_file: Path) -> State:
    if state_file.exists():
        return State.model_validate_json(state_file.read_text())
    return State()


def save_state(state: State, state_file: Path) -> None:
    state_file.parent.mkdir(exist_ok=True)
    state_file.write_text(state.model_dump_json(indent=2))


def extract_sender_name(raw: str) -> str:
    m = re.match(r'^"?(.*?)"?\s*<', raw)
    return m.group(1).strip() if m else raw.strip()


def get_all_message_ids(service, since: datetime | None) -> list[str]:
    query = ""
    if since:
        epoch = int(since.timestamp())
        query = f"after:{epoch}"
        log.info("Incremental fetch: messages after %s", since.isoformat())

    ids = []
    request = service.users().messages().list(
        userId="me", labelIds=["INBOX"], maxResults=500, q=query or None
    )
    with Progress(SpinnerColumn(), TextColumn("{task.description}"), transient=True) as progress:
        task = progress.add_task("Listing messages...", total=None)
        while request is not None:
            response = request.execute()
            ids.extend(m["id"] for m in response.get("messages", []))
            progress.update(task, description=f"Listed {len(ids)} messages...")
            request = service.users().messages().list_next(request, response)

    log.info("Listed %d message IDs", len(ids))
    return ids


def fetch_messages(service, ids: list[str]) -> list[Message]:
    messages: list[Message] = []
    batch_size = 100
    total = len(ids)

    with Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
    ) as progress:
        task = progress.add_task("Fetching metadata...", total=total)

        for batch_start in range(0, total, batch_size):
            batch_ids = ids[batch_start : batch_start + batch_size]
            batch = service.new_batch_http_request()

            def make_callback():
                def callback(request_id, response, exception):
                    if exception or not response:
                        log.warning("Batch item error: %s", exception)
                        return
                    headers = {
                        h["name"].lower(): h["value"]
                        for h in response.get("payload", {}).get("headers", [])
                    }
                    from_raw = headers.get("from", "")
                    messages.append(
                        Message.model_validate({
                            "id": response["id"],
                            "threadId": response["threadId"],
                            "labels": response.get("labelIds", []),
                            "snippet": response.get("snippet", ""),
                            "from": extract_sender_name(from_raw),
                            "from_email": from_raw,
                            "subject": headers.get("subject", ""),
                            "date": headers.get("date", ""),
                            "list_unsubscribe": headers.get("list-unsubscribe", ""),
                        })
                    )
                return callback

            for mid in batch_ids:
                batch.add(
                    service.users().messages().get(
                        userId="me",
                        id=mid,
                        format="metadata",
                        metadataHeaders=HEADERS_TO_FETCH,
                    ),
                    callback=make_callback(),
                )

            batch.execute()
            progress.advance(task, len(batch_ids))
            log.debug("Fetched batch %d-%d", batch_start, batch_start + len(batch_ids))

    log.info("Fetched metadata for %d messages", len(messages))
    return messages


@app.command()
def main(
    output: Path = typer.Option(None, help="Output JSON file"),
    full: bool = typer.Option(False, "--full", help="Force full re-fetch (ignore last_fetch_at)"),
    verbose: bool = typer.Option(False, "--verbose"),
):
    from inbox_zero.logging_config import set_verbose, setup_logging
    setup_logging("fetch-inbox")
    set_verbose(verbose)

    config = load_config()
    if output is None:
        output = config.input_file
    output.parent.mkdir(parents=True, exist_ok=True)

    state = load_state(config.state_file)
    since = None if full else state.last_fetch_at

    if since:
        typer.echo(f"Incremental fetch: messages since {since.strftime('%Y-%m-%d %H:%M')}")
    else:
        typer.echo("Full fetch: all inbox messages")

    creds = get_credentials()
    service = build("gmail", "v1", credentials=creds)

    ids = get_all_message_ids(service, since)
    typer.echo(f"Found {len(ids)} messages to fetch")

    if not ids:
        typer.echo("Nothing new — inbox is up to date.")
        return

    new_messages = fetch_messages(service, ids)

    if full:
        # Full fetch: only keep messages currently in the inbox; prune anything else
        current_ids = set(ids)
        existing = {msg.id: msg.model_dump_for_json() for msg in new_messages}

        # Also prune inbox_classified.json to match
        classified_file = config.classified_file
        if classified_file.exists():
            raw_classified = json.loads(classified_file.read_text())
            pruned = [m for m in raw_classified if m["id"] in current_ids]
            removed = len(raw_classified) - len(pruned)
            if removed:
                classified_file.write_text(json.dumps(pruned, indent=2))
                typer.echo(f"Pruned {removed} archived messages from {classified_file.name}")
                log.info("Pruned %d stale messages from %s", removed, classified_file)
    else:
        # Incremental: merge new messages into existing
        existing: dict[str, dict] = {}
        if output.exists():
            raw = json.loads(output.read_text())
            existing = {m["id"]: m for m in raw}
            log.info("Loaded %d existing messages for merge", len(existing))
        for msg in new_messages:
            existing[msg.id] = msg.model_dump_for_json()

    all_messages = list(existing.values())
    output.write_text(json.dumps(all_messages, indent=2))

    typer.echo(f"\nSaved {len(all_messages)} messages to {output}")

    # Label breakdown
    label_counts: dict[str, int] = {}
    for m in all_messages:
        for label in m.get("labels", []):
            label_counts[label] = label_counts.get(label, 0) + 1
    typer.echo("\nGmail label breakdown:")
    for label, count in sorted(label_counts.items(), key=lambda x: -x[1]):
        typer.echo(f"  {count:5d}  {label}")

    # Update state
    state.last_fetch_at = datetime.now(timezone.utc)
    save_state(state, config.state_file)
    log.info("State updated: last_fetch_at=%s", state.last_fetch_at.isoformat())


if __name__ == "__main__":
    app()
