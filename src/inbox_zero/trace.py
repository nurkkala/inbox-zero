"""Trace a message through the pipeline by searching any field."""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.prompt import IntPrompt
from rich import box

from inbox_zero.config import load_config
from inbox_zero.logging_config import get_logger, setup_logging
from inbox_zero.models import ClassifiedMessage, Recommendation, UnsubscribeAttempt

app = typer.Typer()
console = Console()
log = get_logger(__name__)

# ── Human-readable explanations for internal values ────────────────────────

CONFIDENCE_EXPLAIN = {
    "high":   "Gmail label — high reliability",
    "medium": "sender/domain rule match",
    "low":    "subject keyword match or CATEGORY_UPDATES fallback — reclassified by LLM",
}

ACTION_EXPLAIN = {
    "keep":                   "leave in inbox",
    "archive":                "remove from inbox (kept in All Mail)",
    "flag":                   "mark as important and leave in inbox",
    "unsubscribe_candidate":  "unsubscribe and archive",
}

REASON_EXPLAIN = {
    "personal_keep":          "sender is a real person",
    "financial_action":       "financial email requiring direct action",
    "financial_routine":      "routine financial update, no action needed",
    "transactional_action":   "transactional email requiring attention (e.g. shipment problem)",
    "transactional_routine":  "routine transactional confirmation",
    "notification_action":    "notification requiring immediate attention",
    "notification_routine":   "routine automated notification",
    "charitable_communication": "communication from a charitable organisation",
    "charitable_receipt":     "donation or tax receipt from a charity",
    "newsletter_kept":        "newsletter from a sender in your keep list",
    "newsletter_unsubscribe": "newsletter not in keep list — recommended for unsubscribe",
    "social_direct":          "direct personal communication (DM, tag, reply to you)",
    "social_generic":         "generic social content (digest, suggestion, notification)",
    "promotional":            "marketing or commercial offer",
    "news_archive":           "news media content",
    "other_archive":          "does not fit any category",
    "safelist":               "sender is on your safelist — never archived",
    "already_flagged":        "already marked important by Gmail — no action taken",
}

UNSUB_STATUS_EXPLAIN = {
    "success":   "unsubscribe request sent successfully",
    "failed":    "unsubscribe attempt failed",
    "no_header": "no List-Unsubscribe header found in this sender's messages",
}

UNSUB_METHOD_EXPLAIN = {
    "http":   "HTTP request to unsubscribe URL",
    "mailto": "unsubscribe email sent",
    "none":   "no method available",
}


def explain(mapping: dict, key: str) -> str:
    return mapping.get(key, "")


def compile_query(query: str, use_regex: bool, use_glob: bool) -> re.Pattern:
    if use_regex and use_glob:
        raise typer.BadParameter("--regex and --glob are mutually exclusive")
    if use_regex:
        try:
            return re.compile(query, re.IGNORECASE)
        except re.error as e:
            raise typer.BadParameter(f"Invalid regular expression: {e}") from e
    if use_glob:
        return re.compile(fnmatch.translate(query), re.IGNORECASE)
    return re.compile(re.escape(query), re.IGNORECASE)


def matches(msg: ClassifiedMessage, pattern: re.Pattern) -> bool:
    search = pattern.search
    return any([
        search(msg.from_),
        search(msg.from_email),
        search(msg.subject),
        search(msg.snippet),
        search(msg.category.value),
        any(search(label) for label in msg.labels),
    ])


def load_recommendations(path: Path) -> dict[str, Recommendation]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    report = raw.get("actions", [])
    return {r["id"]: Recommendation.model_validate(r) for r in report}


def load_unsubscribe_log(path: Path) -> dict[str, UnsubscribeAttempt]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    return {k: UnsubscribeAttempt.model_validate(v) for k, v in raw.items()}


def show_match_list(matches: list[ClassifiedMessage]) -> ClassifiedMessage | None:
    table = Table(box=box.SIMPLE, show_header=True, header_style="bold")
    table.add_column("#", justify="right", style="dim", width=3)
    table.add_column("From")
    table.add_column("Subject")
    table.add_column("Category", style="cyan")
    table.add_column("Date", style="dim")

    for i, msg in enumerate(matches, 1):
        table.add_row(
            str(i),
            msg.from_[:40],
            msg.subject[:55],
            msg.category.value,
            msg.date[:16] if msg.date else "",
        )

    console.print(f"\n[bold]{len(matches)} messages matched[/bold]\n")
    console.print(table)

    if len(matches) == 1:
        return matches[0]

    n = IntPrompt.ask(
        f"Show trace for which message? (1–{len(matches)}, 0 to exit)",
        default=0,
    )
    if n < 1 or n > len(matches):
        return None
    return matches[n - 1]


def show_trace(
    msg: ClassifiedMessage,
    rec: Recommendation | None,
    unsub: UnsubscribeAttempt | None,
) -> None:
    # ── Header ──────────────────────────────────────────────────────
    console.print()
    console.print(Panel(
        f"[bold]{msg.subject or '(no subject)'}[/bold]\n"
        f"[cyan]From:[/cyan] {msg.from_} <{msg.from_email}>\n"
        f"[cyan]Date:[/cyan] {msg.date}\n"
        f"[cyan]Labels:[/cyan] {', '.join(msg.labels) or 'none'}\n"
        f"[cyan]Snippet:[/cyan] {msg.snippet[:200] or '(empty)'}",
        title="Message",
        border_style="blue",
    ))

    # ── Classification ──────────────────────────────────────────────
    conf_color = {"high": "green", "medium": "yellow", "low": "red"}.get(msg.confidence.value, "white")
    conf_note = explain(CONFIDENCE_EXPLAIN, msg.confidence.value)
    flags = []
    if msg.action_required:
        flags.append("[bold red]action_required[/bold red] [italic](requires direct attention)[/italic]")
    if msg.direct_message:
        flags.append("[bold yellow]direct_message[/bold yellow] [italic](addressed to you personally)[/italic]")
    if msg.llm_reclassified:
        flags.append("[italic]llm_reclassified (low-confidence rule result upgraded by Haiku)[/italic]")

    console.print(Panel(
        f"[cyan]Category:[/cyan]   [bold]{msg.category.value}[/bold]\n"
        f"[cyan]Confidence:[/cyan] [{conf_color}]{msg.confidence.value}[/{conf_color}]"
        + (f"  [italic]{conf_note}[/italic]" if conf_note else "") + "\n"
        f"[cyan]Flags:[/cyan]      {chr(10) + '              '.join(flags) if flags else '[italic]none[/italic]'}",
        title="Classification",
        border_style="green",
    ))

    # ── Recommendation ──────────────────────────────────────────────
    if rec:
        action_color = {
            "archive": "white", "flag": "yellow",
            "keep": "green", "unsubscribe_candidate": "cyan",
        }.get(rec.action.value, "white")
        action_note = explain(ACTION_EXPLAIN, rec.action.value)
        reason_note = explain(REASON_EXPLAIN, rec.reason)
        console.print(Panel(
            f"[cyan]Action:[/cyan] [{action_color}]{rec.action.value}[/{action_color}]"
            + (f"  [italic]{action_note}[/italic]" if action_note else "") + "\n"
            f"[cyan]Reason:[/cyan] {rec.reason}"
            + (f"  [italic]{reason_note}[/italic]" if reason_note else ""),
            title="Recommendation",
            border_style="yellow",
        ))
    else:
        console.print(Panel("[italic]No recommendation found[/italic]", title="Recommendation", border_style="dim"))

    # ── Unsubscribe ─────────────────────────────────────────────────
    if unsub:
        status_color = {"success": "green", "failed": "red", "no_header": "white"}.get(unsub.status.value, "white")
        console.print(Panel(
            f"[cyan]Sender:[/cyan]   {unsub.sender}\n"
            f"[cyan]Status:[/cyan]   [{status_color}]{unsub.status.value}[/{status_color}]"
            + (f"  [italic]{explain(UNSUB_STATUS_EXPLAIN, unsub.status.value)}[/italic]") + "\n"
            f"[cyan]Method:[/cyan]   {unsub.method.value}"
            + (f"  [italic]{explain(UNSUB_METHOD_EXPLAIN, unsub.method.value)}[/italic]") + "\n"
            f"[cyan]Attempted:[/cyan] {unsub.attempted_at.strftime('%Y-%m-%d %H:%M') if unsub.attempted_at else '—'}\n"
            f"[cyan]URL:[/cyan]      {unsub.url or '—'}",
            title="Unsubscribe",
            border_style="cyan",
        ))
    elif msg.category.value == "newsletter":
        console.print(Panel("[italic]No unsubscribe attempt recorded for this sender[/italic]", title="Unsubscribe", border_style="dim"))

    console.print()


@app.command()
def main(
    query: str = typer.Argument(help="Search string matched against from, subject, snippet, category, labels"),
    regex: bool = typer.Option(False, "--regex", "-r", help="Treat query as a regular expression"),
    glob: bool = typer.Option(False, "--glob", "-g", help="Treat query as a glob pattern (*, ?, [seq])"),
    limit: int = typer.Option(50, "--limit", help="Max matches to show"),
    verbose: bool = typer.Option(False, "--verbose"),
):
    setup_logging("trace")
    config = load_config()

    if not config.classified_file.exists():
        console.print("[red]No classified messages found. Run classify first.[/red]")
        raise typer.Exit(1)

    pattern = compile_query(query, regex, glob)
    mode = "regex" if regex else "glob" if glob else "literal"
    log.info("Searching for %r (mode=%s)", query, mode)

    raw = json.loads(config.classified_file.read_text())
    messages = [ClassifiedMessage.model_validate(m) for m in raw]

    found = [m for m in messages if matches(m, pattern)]

    if not found:
        console.print(f"\n[yellow]No messages matched '{query}'[/yellow]\n")
        raise typer.Exit()

    if len(found) > limit:
        console.print(f"[italic]{len(found)} matches — showing first {limit}[/italic]")
        found = found[:limit]

    recs = load_recommendations(config.recommendations_file)
    unsub_log = load_unsubscribe_log(config.unsubscribe_log_file)

    msg = show_match_list(found)
    if msg is None:
        return

    rec = recs.get(msg.id)
    unsub = unsub_log.get(msg.from_)

    show_trace(msg, rec, unsub)
    log.info("Traced message %s (%s)", msg.id, msg.subject[:40])


if __name__ == "__main__":
    app()
