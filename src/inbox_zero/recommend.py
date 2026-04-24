"""Generate action recommendations from classified inbox messages."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from rich import box

from inbox_zero.config import Config, load_config
from inbox_zero.logging_config import get_logger, set_verbose, setup_logging
from inbox_zero.models import (
    Action, Category, ClassifiedMessage,
    NewsletterGroup, Recommendation, RecommendationsReport, StatSnapshot,
    UnsubscribeAttempt, UnsubscribeStatus,
)

app = typer.Typer()
console = Console()
log = get_logger(__name__)

CHARITABLE_RECEIPT_KEYWORDS = [
    "tax-deductible receipt", "gift receipt", "year-end giving",
    "donation receipt", "tax receipt", "charitable gift receipt",
]

REASON_LABELS = {
    "safelist": "safelist override",
    "personal_keep": "personal",
    "financial_action": "financial — action required",
    "financial_routine": "financial — routine",
    "transactional_action": "transactional — action required",
    "transactional_routine": "transactional — routine",
    "notification_action": "notification — action required",
    "notification_routine": "notification — routine",
    "charitable_communication": "charitable giving — communication",
    "charitable_receipt": "charitable giving — receipt",
    "newsletter_kept": "newsletter — keeping",
    "newsletter_unsubscribe": "newsletter — unsubscribe candidate",
    "social_direct": "social — direct message",
    "social_generic": "social — generic content",
    "promotional": "promotional",
    "news_archive": "news",
    "other_archive": "other",
    "already_flagged": "already flagged",
}


def _in_safelist(msg: ClassifiedMessage, config: Config) -> bool:
    sender_lower = msg.from_.lower()
    email_lower = msg.from_email.lower()
    for s in config.safelist_senders:
        if s.lower() in sender_lower or s.lower() in email_lower:
            return True
    for domain in config.safelist_domains:
        if domain.lower() in email_lower:
            return True
    return False


def _is_charitable_receipt(msg: ClassifiedMessage) -> bool:
    subject = msg.subject.lower()
    return any(kw in subject for kw in CHARITABLE_RECEIPT_KEYWORDS)


def recommend_action(msg: ClassifiedMessage, config: Config) -> tuple[Action, str]:
    if "IMPORTANT" in msg.labels:
        return Action.keep, "already_flagged"

    if _in_safelist(msg, config):
        return Action.keep, "safelist"

    cat = msg.category

    if cat == Category.personal:
        return Action.keep, "personal_keep"

    if cat == Category.financial:
        if msg.action_required:
            return Action.flag, "financial_action"
        return Action.archive, "financial_routine"

    if cat == Category.transactional:
        if msg.action_required:
            return Action.flag, "transactional_action"
        return Action.archive, "transactional_routine"

    if cat == Category.notification:
        if msg.action_required:
            return Action.flag, "notification_action"
        return Action.archive, "notification_routine"

    if cat == Category.charitable_giving:
        if _is_charitable_receipt(msg):
            return Action.archive, "charitable_receipt"
        return Action.keep, "charitable_communication"

    if cat == Category.newsletter:
        keep_senders = [s.lower() for s in config.keep_newsletter_senders]
        if msg.from_.lower() in keep_senders:
            return Action.keep, "newsletter_kept"
        return Action.unsubscribe_candidate, "newsletter_unsubscribe"

    # note: unsub log filtering is applied in main() after this function

    if cat == Category.social:
        if msg.direct_message:
            return Action.keep, "social_direct"
        return Action.archive, "social_generic"

    if cat == Category.promotional:
        return Action.archive, "promotional"

    if cat == Category.news:
        return Action.archive, "news_archive"

    return Action.archive, "other_archive"


def _extract_domain(from_email: str) -> str:
    import re
    m = re.search(r"@([\w.-]+)", from_email.lower())
    return m.group(1) if m else from_email.lower()


def build_newsletter_groups(
    messages: list[ClassifiedMessage],
    recommendations: list[Recommendation],
) -> list[NewsletterGroup]:
    rec_by_id = {r.id: r for r in recommendations}
    newsletter_msgs = [
        m for m in messages
        if m.category == Category.newsletter
    ]

    by_sender: dict[str, list[ClassifiedMessage]] = defaultdict(list)
    for msg in newsletter_msgs:
        by_sender[msg.from_.strip()].append(msg)

    groups: list[NewsletterGroup] = []
    for sender, msgs in sorted(by_sender.items(), key=lambda x: -len(x[1])):
        rep = next((m for m in msgs if m.list_unsubscribe), None)
        unsub = rep.list_unsubscribe if rep else ""
        action = rec_by_id[msgs[0].id].action if msgs[0].id in rec_by_id else Action.unsubscribe_candidate
        groups.append(NewsletterGroup(
            sender=sender,
            from_email_domain=_extract_domain(msgs[0].from_email),
            message_count=len(msgs),
            has_unsubscribe=bool(unsub),
            list_unsubscribe=unsub,
            action=action,
            message_ids=[m.id for m in msgs],
        ))

    return groups


def append_stat_snapshot(messages: list[ClassifiedMessage], config: Config) -> None:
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
    log.info("Appended stat snapshot: total=%d unread=%d", len(messages), unread)


def print_report(
    report: RecommendationsReport,
    messages: list[ClassifiedMessage],
) -> None:
    total = len(report.actions)
    s = report.summary

    console.print(f"\n[bold]Inbox Recommendations[/bold] — {total:,} messages\n")

    # Summary
    summary_table = Table(box=box.SIMPLE, show_header=True, header_style="bold")
    summary_table.add_column("Action")
    summary_table.add_column("Count", justify="right")
    action_styles = {
        "keep": "green", "flag": "yellow",
        "archive": "dim", "unsubscribe_candidate": "cyan",
    }
    for action, count in sorted(s.items(), key=lambda x: -x[1]):
        style = action_styles.get(action, "")
        summary_table.add_row(f"[{style}]{action}[/{style}]", str(count))
    console.print(summary_table)

    # Flagged
    flagged = [r for r in report.actions if r.action == Action.flag]
    if flagged:
        console.print(f"[bold yellow]Flagged — action required ({len(flagged)})[/bold yellow]")
        flag_table = Table(box=box.SIMPLE, show_header=True, header_style="bold")
        flag_table.add_column("Category", style="cyan")
        flag_table.add_column("From")
        flag_table.add_column("Subject")
        for r in flagged:
            flag_table.add_row(r.category, r.from_, r.subject[:60])
        console.print(flag_table)

    # Newsletters
    keep_nl = [g for g in report.newsletter_groups if g.action == Action.keep]
    unsub_nl = [g for g in report.newsletter_groups if g.action == Action.unsubscribe_candidate]
    if report.newsletter_groups:
        console.print(f"\n[bold]Newsletters[/bold] — {len(report.newsletter_groups)} senders")
        if keep_nl:
            console.print(f"  [green]Keep ({len(keep_nl)}):[/green]")
            for g in keep_nl:
                unsub_note = "[dim](has unsubscribe)[/dim]" if g.has_unsubscribe else ""
                console.print(f"    {g.sender:<45} {g.message_count:>4} msgs  {unsub_note}")
        if unsub_nl:
            console.print(f"  [cyan]Unsubscribe candidates ({len(unsub_nl)}):[/cyan]")
            for g in unsub_nl:
                unsub_note = "[dim](has unsubscribe)[/dim]" if g.has_unsubscribe else "[red](no header)[/red]"
                console.print(f"    {g.sender:<45} {g.message_count:>4} msgs  {unsub_note}")

    # Charitable giving
    charity_keep = [r for r in report.actions if r.reason == "charitable_communication"]
    charity_archive = [r for r in report.actions if r.reason == "charitable_receipt"]
    if charity_keep or charity_archive:
        console.print(f"\n[bold]Charitable Giving[/bold]")
        console.print(f"  Keep (communications): {len(charity_keep)}")
        console.print(f"  Archive (receipts):    {len(charity_archive)}")

    # Bulk archive breakdown
    archive_by_reason = Counter(r.reason for r in report.actions if r.action == Action.archive)
    if archive_by_reason:
        console.print(f"\n[bold]Bulk archive — {s.get('archive', 0):,} messages[/bold]")
        for reason, count in archive_by_reason.most_common():
            label = REASON_LABELS.get(reason, reason)
            console.print(f"  {count:>5}  {label}")

    console.print(f"\nRun [bold]uv run execute --dry-run[/bold] to preview, then [bold]uv run execute[/bold] to apply.\n")


@app.command()
def main(
    input: Path = typer.Option(None, help="Classified inbox JSON"),
    output: Path = typer.Option(None, help="Recommendations output JSON"),
    keep: list[str] = typer.Option([], "--keep", help="Newsletter sender names to keep (repeatable)"),
    verbose: bool = typer.Option(False, "--verbose"),
):
    setup_logging("recommend")
    set_verbose(verbose)
    config = load_config()
    if input is None:
        input = config.classified_file
    if output is None:
        output = config.recommendations_file

    # Merge CLI --keep with config
    config.keep_newsletter_senders = list(
        set(config.keep_newsletter_senders) | {k.lower() for k in keep}
    )

    raw = json.loads(input.read_text())
    all_messages = [ClassifiedMessage.model_validate(m) for m in raw]

    # Only act on messages still in the inbox
    messages = [m for m in all_messages if "INBOX" in m.labels]
    skipped = len(all_messages) - len(messages)
    if skipped:
        log.info("Skipping %d messages no longer in INBOX", skipped)
        typer.echo(f"Skipping {skipped} messages already removed from inbox")
    log.info("Recommending actions for %d inbox messages", len(messages))

    # Load unsubscribe log to skip already-succeeded senders
    unsub_log: dict[str, UnsubscribeAttempt] = {}
    if config.unsubscribe_log_file.exists():
        raw_unsub = json.loads(config.unsubscribe_log_file.read_text())
        unsub_log = {k: UnsubscribeAttempt.model_validate(v) for k, v in raw_unsub.items()}
    already_unsubscribed = {
        s for s, a in unsub_log.items() if a.status == UnsubscribeStatus.success
    }
    if already_unsubscribed:
        log.info("Skipping %d already-unsubscribed senders", len(already_unsubscribed))

    recommendations: list[Recommendation] = []
    for msg in messages:
        action, reason = recommend_action(msg, config)
        # Downgrade unsubscribe_candidate to keep if already unsubscribed
        if action == Action.unsubscribe_candidate and msg.from_ in already_unsubscribed:
            action, reason = Action.keep, "newsletter_kept"
        recommendations.append(Recommendation.model_validate({
            "id": msg.id,
            "threadId": msg.threadId,
            "from": msg.from_,
            "from_email": msg.from_email,
            "subject": msg.subject,
            "category": msg.category.value,
            "action": action,
            "reason": reason,
            "list_unsubscribe": msg.list_unsubscribe,
        }))

    newsletter_groups = build_newsletter_groups(messages, recommendations)

    action_counts = Counter(r.action.value for r in recommendations)
    log.info("Recommendations: %s", dict(action_counts))

    report = RecommendationsReport(
        generated_at=datetime.now(timezone.utc),
        summary=dict(action_counts),
        actions=recommendations,
        newsletter_groups=newsletter_groups,
    )

    output.write_text(report.model_dump_json(indent=2))
    log.info("Saved recommendations to %s", output)

    append_stat_snapshot(messages, config)

    print_report(report, messages)


if __name__ == "__main__":
    app()
