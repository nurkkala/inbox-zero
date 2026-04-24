"""Show inbox size trend from stats.jsonl snapshots."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from rich import box

from inbox_zero.config import load_config
from inbox_zero.logging_config import get_logger, setup_logging
from inbox_zero.models import StatSnapshot

app = typer.Typer()
console = Console()
log = get_logger(__name__)


def ascii_sparkline(values: list[int], width: int = 30) -> str:
    if not values:
        return ""
    lo, hi = min(values), max(values)
    span = hi - lo or 1
    bars = "▁▂▃▄▅▆▇█"
    return "".join(bars[int((v - lo) / span * (len(bars) - 1))] for v in values)


@app.command()
def main(
    input: Path = typer.Option(None, help="Stats JSONL file"),
    last: int = typer.Option(0, "--last", help="Show only the last N snapshots (0 = all)"),
):
    setup_logging("stats")
    config = load_config()
    if input is None:
        input = config.stats_file

    if not input.exists():
        console.print("[yellow]No stats file found. Run [bold]recommend[/bold] or [bold]execute[/bold] first.[/yellow]")
        raise typer.Exit()

    snapshots: list[StatSnapshot] = []
    for line in input.read_text().splitlines():
        line = line.strip()
        if line:
            snapshots.append(StatSnapshot.model_validate_json(line))

    if not snapshots:
        console.print("[yellow]Stats file is empty.[/yellow]")
        raise typer.Exit()

    if last:
        snapshots = snapshots[-last:]

    log.info("Loaded %d stat snapshots", len(snapshots))

    # Build all categories seen
    all_cats = sorted({k for s in snapshots for k in s.by_category})

    table = Table(box=box.SIMPLE, show_header=True, header_style="bold")
    table.add_column("Timestamp", style="dim")
    table.add_column("Total", justify="right")
    table.add_column("Unread", justify="right", style="yellow")
    for cat in all_cats:
        table.add_column(cat, justify="right")

    for snap in snapshots:
        ts = snap.timestamp.strftime("%Y-%m-%d %H:%M")
        row = [ts, str(snap.inbox_total), str(snap.unread)]
        row += [str(snap.by_category.get(cat, 0)) for cat in all_cats]
        table.add_row(*row)

    console.print(f"\n[bold]Inbox Stats[/bold] — {len(snapshots)} snapshots\n")
    console.print(table)

    # Sparkline for total inbox size
    totals = [s.inbox_total for s in snapshots]
    if len(totals) > 1:
        spark = ascii_sparkline(totals)
        first, last_val = totals[0], totals[-1]
        delta = last_val - first
        arrow = "↓" if delta < 0 else ("↑" if delta > 0 else "→")
        color = "green" if delta < 0 else ("red" if delta > 0 else "dim")
        console.print(
            f"\nInbox trend: [bold]{spark}[/bold]  "
            f"[{color}]{arrow} {abs(delta)} messages[/{color}] "
            f"({first} → {last_val})\n"
        )


if __name__ == "__main__":
    app()
