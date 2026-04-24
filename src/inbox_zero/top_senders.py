"""Report top senders from inbox_messages.json."""

import json
from collections import Counter
from pathlib import Path

import typer

from inbox_zero.config import load_config
from inbox_zero.logging_config import get_logger, setup_logging

app = typer.Typer()
log = get_logger(__name__)


@app.command()
def main(
    input: Path = typer.Option(None, help="Input JSON file"),
    top: int = typer.Option(15, help="Number of top senders to show"),
):
    setup_logging("top-senders")
    config = load_config()
    if input is None:
        input = config.input_file

    with open(input) as f:
        messages = json.load(f)

    counts = Counter(m["from"] for m in messages)
    log.info("Loaded %d messages, %d unique senders", len(messages), len(counts))

    print(f"Top {top} senders ({len(counts)} unique) from {len(messages)} messages:\n")
    print(f"{'Messages':>8}  Sender")
    print("-" * 60)
    for sender, count in counts.most_common(top):
        print(f"{count:>8}  {sender}")


if __name__ == "__main__":
    app()
