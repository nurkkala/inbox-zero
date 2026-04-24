"""Summarize inbox classification results."""

import json
from collections import Counter, defaultdict
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from rich import box

app = typer.Typer()
console = Console()

INPUT_FILE = "inbox_classified.json"
TOP_SENDERS_PER_CATEGORY = 5


@app.command()
def main(
    input: Path = typer.Option(INPUT_FILE, help="Classified inbox JSON file"),
    top: int = typer.Option(TOP_SENDERS_PER_CATEGORY, help="Top senders to show per category"),
):
    with open(input) as f:
        messages = json.load(f)

    total = len(messages)
    unread = sum(1 for m in messages if "UNREAD" in m.get("labels", []))

    # Per-category counts, unread counts, and sender counts
    cat_counts: Counter = Counter()
    cat_unread: Counter = Counter()
    cat_senders: dict[str, Counter] = defaultdict(Counter)
    confidence_counts: Counter = Counter()
    llm_count = sum(1 for m in messages if m.get("llm_reclassified"))

    for msg in messages:
        cat = msg.get("category", "other")
        cat_counts[cat] += 1
        if "UNREAD" in msg.get("labels", []):
            cat_unread[cat] += 1
        cat_senders[cat][msg.get("from", "unknown")] += 1
        confidence_counts[msg.get("confidence", "?")] += 1

    # Header
    console.print(f"\n[bold]Inbox Summary[/bold] — {total:,} messages, {unread:,} unread\n")

    # Category breakdown table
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
        top_senders = ", ".join(
            s for s, _ in cat_senders[cat].most_common(top)
        )
        cat_table.add_row(cat, str(count), pct, unread_str, top_senders)

    console.print(cat_table)

    # Confidence / source breakdown
    console.print("[bold]Classification source[/bold]")
    console.print(f"  Rules (high confidence):   {confidence_counts['high']:>5,}")
    console.print(f"  Rules (medium confidence): {confidence_counts['medium']:>5,}")
    console.print(f"  LLM reclassified:          {llm_count:>5,}")
    console.print()


if __name__ == "__main__":
    app()
