"""Fetch inbox message metadata (headers, snippet, labels) via batched Gmail API requests."""

import json
import re
import subprocess
from pathlib import Path

import typer
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

app = typer.Typer()
OUTPUT_FILE = "inbox_messages.json"
HEADERS_TO_FETCH = ["From", "Subject", "Date"]


def get_credentials() -> Credentials:
    raw = subprocess.check_output(["gws", "auth", "export", "--unmasked"], stderr=subprocess.DEVNULL)
    data = json.loads(raw)
    return Credentials(
        token=None,
        refresh_token=data["refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=data["client_id"],
        client_secret=data["client_secret"],
    )


def get_all_message_ids(service) -> list[str]:
    ids = []
    request = service.users().messages().list(userId="me", labelIds=["INBOX"], maxResults=500)
    while request is not None:
        response = request.execute()
        ids.extend(m["id"] for m in response.get("messages", []))
        request = service.users().messages().list_next(request, response)
        print(f"\r  listed {len(ids)} messages...", end="", flush=True)
    print()
    return ids


def extract_sender_name(raw: str) -> str:
    m = re.match(r'^"?(.*?)"?\s*<', raw)
    return m.group(1).strip() if m else raw.strip()


def fetch_messages(service, ids: list[str]) -> list[dict]:
    messages = []
    batch_size = 100
    total = len(ids)

    for batch_start in range(0, total, batch_size):
        batch_ids = ids[batch_start : batch_start + batch_size]
        batch = service.new_batch_http_request()

        def make_callback():
            def callback(request_id, response, exception):
                if exception or not response:
                    return
                headers = {
                    h["name"].lower(): h["value"]
                    for h in response.get("payload", {}).get("headers", [])
                }
                from_raw = headers.get("from", "")
                messages.append({
                    "id": response["id"],
                    "threadId": response["threadId"],
                    "labels": response.get("labelIds", []),
                    "snippet": response.get("snippet", ""),
                    "from": extract_sender_name(from_raw),
                    "from_email": from_raw,
                    "subject": headers.get("subject", ""),
                    "date": headers.get("date", ""),
                })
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
        done = min(batch_start + batch_size, total)
        print(f"\r  fetched {done}/{total} messages...", end="", flush=True)

    print()
    return messages


@app.command()
def main(output: Path = typer.Option(OUTPUT_FILE, help="Output JSON file")):
    creds = get_credentials()
    service = build("gmail", "v1", credentials=creds)

    print("Listing inbox messages...")
    ids = get_all_message_ids(service)
    print(f"Total: {len(ids)} messages\n")

    print("Fetching message metadata (batched)...")
    messages = fetch_messages(service, ids)

    with open(output, "w") as f:
        json.dump(messages, f, indent=2)

    print(f"\nSaved {len(messages)} messages to {output}")

    all_labels: dict[str, int] = {}
    for msg in messages:
        for label in msg["labels"]:
            all_labels[label] = all_labels.get(label, 0) + 1

    print("\nGmail label breakdown:")
    for label, count in sorted(all_labels.items(), key=lambda x: -x[1]):
        print(f"  {count:5d}  {label}")


if __name__ == "__main__":
    app()
