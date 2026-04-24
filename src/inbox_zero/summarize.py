"""Summarize inbox classification results."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from rich import box

from inbox_zero.config import load_config
from inbox_zero.logging_config import get_logger, setup_logging
from inbox_zero.models import ClassifiedMessage

app = typer.Typer()
console = Console()
log = get_logger(__name__)

TOP_SENDERS_PER_CATEGORY = 5


@app.command()
def main(
    input: Path = typer.Option(None, help="Classified inbox JSON file"),
    top: int = typer.Option(TOP_SENDERS_PER_CATEGORY, help="Top senders to show per category"),
):
    setup_logging("list-categories")
    config = load_config()
    if input is None:
        input = config.classified_file

    raw = json.loads(input.read_text())
    messages = [ClassifiedMessage.model_validate(m) for m in raw]
    log.info("Loaded %d classified messages", len(messages))

    total = len(messages)
    unread = sum(1 for m in messages if "UNREAD" in m.labels)
    action_required = sum(1 for m in messages if m.action_required)

    cat_counts: Counter = Counter()
    cat_unread: Counter = Counter()
    cat_senders: dict[str, Counter] = defaultdict(Counter)
    confidence_counts: Counter = Counter()
    llm_count = sum(1 for m in messages if m.llm_reclassified)

    for msg in messages:
        cat = msg.category.value
        cat_counts[cat] += 1
        if "UNREAD" in msg.labels:
            cat_unread[cat] += 1
        cat_senders[cat][msg.from_] += 1
        confidence_counts[msg.confidence] += 1

    console.print(
        f"\n[bold]Inbox Summary[/bold] — {total:,} messages, {unread:,} unread, "
        f"{action_required} action required\n"
    )

    cat_table = Table(box=box.SIMPLE, show_header=True, header_style="bold")
    cat_table.add_column("Category", style="cyan")
    cat_table.add_column("Messages", justify="right")
    cat_table.add_column("%", justify="right")
    cat_table.add_column("Unread", justify="right")
    cat_table.add_column(f"Top {top} Senders", style="dim")

    for cat, count in cat_counts.most_common():
        pct = f"{100 * count / total:.1f}%"
        unread_n = cat_unread[cat]
        unread_str = f"[yellow]{unread_n}[/yellow]" if unread_n else "—"
        top_senders = ", ".join(s for s, _ in cat_senders[cat].most_common(top))
        cat_table.add_row(cat, str(count), pct, unread_str, top_senders)

    console.print(cat_table)

    console.print("[bold]Classification source[/bold]")
    console.print(f"  Rules (high confidence):   {confidence_counts['high']:>5,}")
    console.print(f"  Rules (medium confidence): {confidence_counts['medium']:>5,}")
    console.print(f"  LLM reclassified:          {llm_count:>5,}")
    console.print()


if __name__ == "__main__":
    app()
