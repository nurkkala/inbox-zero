"""Classify inbox messages: rule-based pass followed by Haiku LLM pass for low-confidence results."""

import json
import anthropic
from collections import Counter
from pathlib import Path

import typer

app = typer.Typer()

INPUT_FILE = "inbox_messages.json"
OUTPUT_FILE = "inbox_classified.json"
MODEL = "claude-haiku-4-5"
BATCH_SIZE = 20

# ---------------------------------------------------------------------------
# Shared categories
# ---------------------------------------------------------------------------

CATEGORIES = [
    "newsletter", "promotional", "transactional", "notification",
    "financial", "personal", "social", "news", "other",
]

# ---------------------------------------------------------------------------
# Rule-based pass
# ---------------------------------------------------------------------------

SENDER_RULES = {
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
}

SUBJECT_RULES = {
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
}


def classify_by_rules(msg: dict) -> tuple[str, str]:
    labels = set(msg.get("labels", []))
    from_raw = msg.get("from_email", "").lower()
    sender = msg.get("from", "").lower()
    sender_combined = f"{sender} {from_raw}"
    subject = msg.get("subject", "").lower()

    if "CATEGORY_PERSONAL" in labels:
        return "personal", "high"
    if "CATEGORY_SOCIAL" in labels:
        return "social", "high"
    if "CATEGORY_FORUMS" in labels:
        return "social", "high"
    if "CATEGORY_PROMOTIONS" in labels:
        for kw in SUBJECT_RULES["transactional"]:
            if kw in subject:
                return "transactional", "high"
        return "promotional", "high"

    for category, keywords in SENDER_RULES.items():
        for kw in keywords:
            if kw in sender_combined:
                return category, "medium"

    for category, keywords in SUBJECT_RULES.items():
        for kw in keywords:
            if kw in subject:
                return category, "low"

    if "CATEGORY_UPDATES" in labels:
        return "notification", "low"

    return "other", "low"


# ---------------------------------------------------------------------------
# Haiku LLM pass
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """Classify emails into exactly one category.

Categories:
- newsletter: opt-in newsletters, digests, editorial content
- promotional: marketing, deals, sales, commercial offers
- transactional: receipts, order confirmations, bills, statements, shipping
- notification: automated system/service alerts, account updates
- financial: banking, investment, insurance, utility bills
- personal: real person writing directly (friend, colleague, family)
- social: social media, forums, community groups
- news: news media, current events
- other: doesn't fit above

Return a JSON array. Each element: {"id": "<message id>", "category": "<category>"}
Return only valid JSON, no explanation."""

OUTPUT_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "category": {"type": "string", "enum": CATEGORIES},
        },
        "required": ["id", "category"],
        "additionalProperties": False,
    },
}


def format_batch(msgs: list[dict]) -> str:
    parts = []
    for msg in msgs:
        parts.append(
            f"ID: {msg['id']}\n"
            f"From: {msg['from']}\n"
            f"Subject: {msg['subject']}\n"
            f"Snippet: {msg['snippet'][:200]}"
        )
    return "\n\n---\n\n".join(parts)


def classify_batch_llm(client: anthropic.Anthropic, msgs: list[dict]) -> dict[str, str]:
    response = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        output_config={"format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
        messages=[{"role": "user", "content": format_batch(msgs)}],
    )
    text = next(b.text for b in response.content if b.type == "text")
    return {r["id"]: r["category"] for r in json.loads(text)}


def chunk(lst, size):
    for i in range(0, len(lst), size):
        yield lst[i : i + size]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

@app.command()
def main(
    input: Path = typer.Option(INPUT_FILE, help="Input JSON file from fetch-inbox"),
    output: Path = typer.Option(OUTPUT_FILE, help="Output JSON file"),
):
    with open(input) as f:
        messages = json.load(f)

    print(f"Loaded {len(messages)} messages from {INPUT_FILE}")

    # Pass 1: rules
    for msg in messages:
        msg["category"], msg["confidence"] = classify_by_rules(msg)
        msg.pop("llm_reclassified", None)

    counts = Counter(m["confidence"] for m in messages)
    print(f"Rules pass: high={counts['high']} medium={counts['medium']} low={counts['low']}")

    # Pass 2: Haiku on low-confidence
    low = [m for m in messages if m["confidence"] == "low"]
    print(f"Haiku pass: reclassifying {len(low)} low-confidence messages...")

    client = anthropic.Anthropic()
    msg_by_id = {m["id"]: m for m in messages}
    batches = list(chunk(low, BATCH_SIZE))
    total_changed = 0

    for i, batch in enumerate(batches):
        classifications = classify_batch_llm(client, batch)
        for mid, new_cat in classifications.items():
            msg = msg_by_id[mid]
            if new_cat != msg["category"]:
                total_changed += 1
            msg["category"] = new_cat
            msg["llm_reclassified"] = True
        print(f"\r  [{i+1}/{len(batches)} batches, {min((i+1)*BATCH_SIZE, len(low))}/{len(low)} messages]", end="", flush=True)

    print(f"\n{total_changed} categories updated by Haiku\n")

    with open(output, "w") as f:
        json.dump(messages, f, indent=2)

    final = Counter(m["category"] for m in messages)
    print(f"{'Category':<16}  {'Count':>6}  {'%':>5}")
    print("-" * 32)
    for cat, n in final.most_common():
        print(f"{cat:<16}  {n:>6}  {100*n/len(messages):>4.1f}%")

    print(f"\nSaved to {output}")


if __name__ == "__main__":
    app()
