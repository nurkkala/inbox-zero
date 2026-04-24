"""Classify inbox messages: rule-based pass then Haiku LLM for low-confidence results."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import anthropic
import typer
from rich.progress import Progress, BarColumn, TextColumn, TimeElapsedColumn, SpinnerColumn

from inbox_zero.config import load_config
from inbox_zero.logging_config import get_logger, set_verbose, setup_logging
from inbox_zero.models import Category, Confidence, ClassifiedMessage, Message

app = typer.Typer()
log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Categories & rules
# ---------------------------------------------------------------------------

CATEGORIES = [c.value for c in Category]

SENDER_RULES: dict[str, list[str]] = {
    "newsletter": [
        "substack", "mailchimp", "beehiiv", "convertkit", "buttondown",
        "medium", "letters from", "word from", "dispatch", "holypost",
        "with god", "academia",
    ],
    "transactional": [
        "noreply", "no-reply", "donotreply",
    ],
    "financial": [
        "fidelity", "tiaa", "vanguard", "schwab", "wellsfargo", "chase",
        "paypal", "venmo", "empower", "opower", "indiana michigan power",
        "aep", "nbsbenefits", "phreesia", "iu health",
    ],
    "news": [
        "quanta", "atlantic", "newyorker", "nytimes", "washingtonpost",
        "economist", "reuters", "apnews", "bbc", "cnn", "npr",
    ],
    "social": [
        "facebook", "twitter", "linkedin", "reddit",
        "youtube", "tiktok", "discord",
    ],
    "notification": [
        "github",
    ],
    "charitable_giving": [
        "intervarsity", "love justice", "global training network",
        "biblica", "samaritan", "world vision", "compassion international",
        "prison fellowship", "navigators", "wycliffe",
    ],
}

SUBJECT_RULES: dict[str, list[str]] = {
    "transactional": [
        "receipt", "invoice", "your order", "order confirmation",
        "shipped", "delivery", "tracking number", "statement",
        "payment receipt", "refund", "purchase", "your receipt",
    ],
    "financial": [
        "retirement", "401k", "403b", "investment", "portfolio",
        "electricity update", "utility", "account summary",
        "spending", "balance", "past due", "bill pay",
    ],
    "newsletter": [
        "issue #", "issue no", "vol.", "edition",
        "this week in", "this month in", "weekly digest",
        "monthly digest", "roundup", "newsletter",
    ],
    "promotional": [
        "% off", "discount", "deal", "save ",
        "savings", "coupon", "free shipping", "limited time",
        "shop now", "buy now", "sale ends",
    ],
    "notification": [
        "security alert", "action required", "verify your",
        "confirm your email", "sign-in attempt", "login attempt",
        "approved", "access denied",
    ],
    "charitable_giving": [
        "tax-deductible receipt", "gift receipt", "donation receipt",
    ],
}

# Subject keywords that signal action_required for financial/transactional/notification
ACTION_SIGNALS = [
    "past due", "action required", "payment failed", "account suspended",
    "account blocked", "declined", "shipment exception", "delivery failed",
    "delivery problem", "please respond", "final notice", "overdue",
]

ACTION_REQUIRED_CATEGORIES = {Category.financial, Category.transactional, Category.notification}

# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """Classify emails into exactly one category, and determine two boolean flags.

Categories:
- newsletter: opt-in newsletters, digests, editorial content
- promotional: marketing, deals, sales, commercial offers
- transactional: receipts, order confirmations, bills, statements, shipping
- notification: automated system/service alerts, account updates
- financial: banking, investment, insurance, utility bills
- personal: real person writing directly (friend, colleague, family)
- social: social media, forums, community groups
- news: news media, current events
- charitable_giving: donations, tax receipts, ministry/nonprofit communications, fundraising appeals
- other: doesn't fit above

Flags:
- action_required: true ONLY for financial/transactional/notification where direct action is needed \
(past due payment, shipment problem, account suspended, security action needed, colleague request). \
Routine statements, confirmations, digests, alerts → false.
- direct_message: true ONLY for social messages that are a direct personal communication \
(DM, tag, direct reply to you). Generic content (article, digest, suggested connection) → false.

Return a JSON array. Each element: \
{"id": "<id>", "category": "<category>", "action_required": <bool>, "direct_message": <bool>}
Return only valid JSON, no explanation."""

OUTPUT_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "category": {"type": "string", "enum": CATEGORIES},
            "action_required": {"type": "boolean"},
            "direct_message": {"type": "boolean"},
        },
        "required": ["id", "category", "action_required", "direct_message"],
        "additionalProperties": False,
    },
}

# ---------------------------------------------------------------------------
# Rules pass
# ---------------------------------------------------------------------------

def classify_by_rules(msg: Message) -> tuple[Category, Confidence]:
    labels = set(msg.labels)
    sender = msg.from_.lower()
    from_email = msg.from_email.lower()
    sender_combined = f"{sender} {from_email}"
    subject = msg.subject.lower()

    if "CATEGORY_PERSONAL" in labels:
        return Category.personal, Confidence.high
    if "CATEGORY_SOCIAL" in labels:
        return Category.social, Confidence.high
    if "CATEGORY_FORUMS" in labels:
        return Category.social, Confidence.high
    if "CATEGORY_PROMOTIONS" in labels:
        for kw in SUBJECT_RULES["transactional"]:
            if kw in subject:
                return Category.transactional, Confidence.high
        return Category.promotional, Confidence.high

    for category, keywords in SENDER_RULES.items():
        for kw in keywords:
            if kw in sender_combined:
                return Category(category), Confidence.medium

    for category, keywords in SUBJECT_RULES.items():
        for kw in keywords:
            if kw in subject:
                return Category(category), Confidence.low

    if "CATEGORY_UPDATES" in labels:
        return Category.notification, Confidence.low

    return Category.other, Confidence.low


def detect_action_required_by_rules(msg: ClassifiedMessage) -> bool:
    if msg.category not in ACTION_REQUIRED_CATEGORIES:
        return False
    subject = msg.subject.lower()
    return any(signal in subject for signal in ACTION_SIGNALS)

# ---------------------------------------------------------------------------
# LLM pass
# ---------------------------------------------------------------------------

def format_batch(msgs: list[ClassifiedMessage]) -> str:
    parts = []
    for msg in msgs:
        parts.append(
            f"ID: {msg.id}\n"
            f"From: {msg.from_}\n"
            f"Subject: {msg.subject}\n"
            f"Snippet: {msg.snippet[:200]}"
        )
    return "\n\n---\n\n".join(parts)


def classify_batch_llm(
    client: anthropic.Anthropic, msgs: list[ClassifiedMessage], model: str
) -> dict[str, dict]:
    response = client.messages.create(
        model=model,
        max_tokens=1024,
        system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        output_config={"format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
        messages=[{"role": "user", "content": format_batch(msgs)}],
    )
    text = next(b.text for b in response.content if b.type == "text")
    return {
        r["id"]: {
            "category": r["category"],
            "action_required": r.get("action_required", False),
            "direct_message": r.get("direct_message", False),
        }
        for r in json.loads(text)
    }


def chunk(lst, size):
    for i in range(0, len(lst), size):
        yield lst[i : i + size]

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

@app.command()
def main(
    input: Path = typer.Option(None, help="Input JSON file from fetch-inbox"),
    output: Path = typer.Option(None, help="Output classified JSON file"),
    force: bool = typer.Option(False, "--force", help="Re-classify all messages (ignore existing)"),
    verbose: bool = typer.Option(False, "--verbose"),
):
    setup_logging("classify")
    set_verbose(verbose)
    config = load_config()
    if input is None:
        input = config.input_file
    if output is None:
        output = config.classified_file

    raw_messages = json.loads(input.read_text())
    messages = [Message.model_validate(m) for m in raw_messages]
    log.info("Loaded %d messages from %s", len(messages), input)

    # Load existing classified messages for incremental support
    existing: dict[str, ClassifiedMessage] = {}
    if output.exists() and not force:
        existing_raw = json.loads(output.read_text())
        existing = {m["id"]: ClassifiedMessage.model_validate(m) for m in existing_raw}
        log.info("Loaded %d existing classified messages", len(existing))

    # Determine which messages need classification
    to_classify = [m for m in messages if m.id not in existing]
    if not to_classify:
        typer.echo("All messages already classified. Use --force to re-classify.")
        return

    typer.echo(f"Classifying {len(to_classify)} new messages ({len(existing)} already classified)")

    # Pass 1: rules
    classified: list[ClassifiedMessage] = []
    conf_counts: Counter = Counter()

    with Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
    ) as progress:
        task = progress.add_task("Rules pass...", total=len(to_classify))
        for msg in to_classify:
            category, confidence = classify_by_rules(msg)
            cm = ClassifiedMessage.model_validate({
                **msg.model_dump(by_alias=True),
                "category": category,
                "confidence": confidence,
                "action_required": False,
                "direct_message": False,
                "llm_reclassified": False,
            })
            # Seed action_required from subject keywords for high/medium confidence
            if confidence in (Confidence.high, Confidence.medium):
                cm.action_required = detect_action_required_by_rules(cm)
            classified.append(cm)
            conf_counts[confidence] += 1
            progress.advance(task)

    log.info(
        "Rules pass: high=%d medium=%d low=%d",
        conf_counts[Confidence.high], conf_counts[Confidence.medium], conf_counts[Confidence.low]
    )
    typer.echo(
        f"Rules pass: high={conf_counts[Confidence.high]} "
        f"medium={conf_counts[Confidence.medium]} "
        f"low={conf_counts[Confidence.low]}"
    )

    # Pass 2: LLM on low-confidence
    low = [m for m in classified if m.confidence == Confidence.low]
    typer.echo(f"Haiku pass: reclassifying {len(low)} low-confidence messages...")
    log.info("Starting LLM pass on %d messages", len(low))

    client = anthropic.Anthropic()
    msg_by_id = {m.id: m for m in classified}
    batches = list(chunk(low, config.llm_batch_size))
    total_changed = 0

    with Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total} batches"),
        TimeElapsedColumn(),
    ) as progress:
        task = progress.add_task("LLM pass...", total=len(batches))
        for i, batch in enumerate(batches):
            results = classify_batch_llm(client, batch, config.llm_model)
            for mid, result in results.items():
                msg = msg_by_id.get(mid)
                if msg is None:
                    log.warning("LLM returned unknown message ID: %s — skipping", mid)
                    continue
                new_cat = Category(result["category"])
                if new_cat != msg.category:
                    total_changed += 1
                msg.category = new_cat
                msg.action_required = result["action_required"]
                msg.direct_message = result["direct_message"]
                msg.llm_reclassified = True
            progress.advance(task)
            log.debug("LLM batch %d/%d done", i + 1, len(batches))

    log.info("LLM pass complete: %d categories changed", total_changed)
    typer.echo(f"{total_changed} categories updated by Haiku")

    # Merge with existing
    all_classified = {**existing, **{m.id: m for m in classified}}
    all_messages = list(all_classified.values())

    # Serialise using by_alias so 'from' key is correct
    output.write_text(
        json.dumps([m.model_dump(by_alias=True) for m in all_messages], indent=2)
    )

    final = Counter(m.category for m in all_messages)
    typer.echo(f"\n{'Category':<20}  {'Count':>6}  {'%':>5}")
    typer.echo("-" * 36)
    for cat, n in final.most_common():
        typer.echo(f"{cat:<20}  {n:>6}  {100*n/len(all_messages):>4.1f}%")

    typer.echo(f"\nSaved {len(all_messages)} messages to {output}")
    log.info("Saved %d classified messages to %s", len(all_messages), output)


if __name__ == "__main__":
    app()
