"""Report top senders from inbox_messages.json."""

import json
from collections import Counter
from pathlib import Path

import typer

app = typer.Typer()
INPUT_FILE = "inbox_messages.json"


@app.command()
def main(
    input: Path = typer.Option(INPUT_FILE, help="Input JSON file"),
    top: int = typer.Option(15, help="Number of top senders to show"),
):
    with open(input) as f:
        messages = json.load(f)

    counts = Counter(m["from"] for m in messages)

    print(f"Top {top} senders ({len(counts)} unique) from {len(messages)} messages:\n")
    print(f"{'Messages':>8}  Sender")
    print("-" * 60)
    for sender, count in counts.most_common(top):
        print(f"{count:>8}  {sender}")


if __name__ == "__main__":
    app()
