"""Second-pass LLM classifier using Claude Haiku for low-confidence rule-based results."""

import json
import anthropic
from collections import Counter

INPUT_FILE = "inbox_classified.json"
OUTPUT_FILE = "inbox_classified.json"
MODEL = "claude-haiku-4-5"
BATCH_SIZE = 20

CATEGORIES = [
    "newsletter", "promotional", "transactional", "notification",
    "financial", "personal", "social", "news", "other",
]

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


def classify_batch(client: anthropic.Anthropic, msgs: list[dict]) -> dict[str, str]:
    response = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        output_config={"format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
        messages=[{"role": "user", "content": format_batch(msgs)}],
    )
    text = next(b.text for b in response.content if b.type == "text")
    results = json.loads(text)
    return {r["id"]: r["category"] for r in results}


def chunk(lst, size):
    for i in range(0, len(lst), size):
        yield lst[i : i + size]


def main():
    client = anthropic.Anthropic()

    with open(INPUT_FILE) as f:
        messages = json.load(f)

    to_reclassify = [m for m in messages if m.get("confidence") == "low"]
    print(f"Loaded {len(messages)} messages — {len(to_reclassify)} flagged for Haiku re-classification")

    before = Counter(m["category"] for m in messages)
    msg_by_id = {m["id"]: m for m in messages}

    batches = list(chunk(to_reclassify, BATCH_SIZE))
    total_changed = 0

    for i, batch in enumerate(batches):
        classifications = classify_batch(client, batch)
        for mid, new_cat in classifications.items():
            msg = msg_by_id[mid]
            if new_cat != msg["category"]:
                total_changed += 1
            msg["category"] = new_cat
            msg["llm_reclassified"] = True
        print(f"\r  [{i+1}/{len(batches)} batches, {min((i+1)*BATCH_SIZE, len(to_reclassify))}/{len(to_reclassify)} messages]", end="", flush=True)

    print(f"\n\nDone — {total_changed} categories changed. Saving to {OUTPUT_FILE}...")

    with open(OUTPUT_FILE, "w") as f:
        json.dump(messages, f, indent=2)

    after = Counter(m["category"] for m in messages)

    print(f"\n{'Category':<16}  {'Before':>7}  {'After':>7}  {'Δ':>5}")
    print("-" * 42)
    for cat in sorted(set(list(before) + list(after)), key=lambda c: -after[c]):
        b, a = before[cat], after[cat]
        delta = a - b
        arrow = f"{delta:+d}" if delta else "—"
        print(f"{cat:<16}  {b:>7}  {a:>7}  {arrow:>5}")


if __name__ == "__main__":
    main()
