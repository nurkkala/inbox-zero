"""Classify inbox messages using Claude Haiku via the Batches API with prompt caching."""

import json
import time
import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages.batch_create_params import Request

INPUT_FILE = "inbox_messages.json"
OUTPUT_FILE = "inbox_classified.json"
MESSAGES_PER_REQUEST = 20
MODEL = "claude-haiku-4-5"

CATEGORIES = {
    "newsletter": "Opt-in newsletters, digests, and regular editorial content (Substack, Medium, etc.)",
    "promotional": "Marketing emails, deals, sales, and commercial offers",
    "transactional": "Receipts, order confirmations, shipping updates, bills, statements",
    "notification": "Automated system/service alerts and account updates (GitHub, app notifications)",
    "social": "Social media, community groups, forums, and mailing lists",
    "personal": "Emails from real people — friends, family, or colleagues writing directly",
    "news": "News media and current events content",
    "financial": "Banking, investment, insurance, and other financial service updates",
    "other": "Doesn't clearly fit any other category",
}

SYSTEM_PROMPT = """You are an email classifier helping achieve inbox zero.

Classify each email into exactly one of these categories:
""" + "\n".join(f"- {k}: {v}" for k, v in CATEGORIES.items()) + """

For each email you receive, return a JSON array where each element has:
- "id": the message ID (string, copy exactly)
- "category": one of the category names above (lowercase, exact match)

Return ONLY valid JSON — no explanation, no markdown fences."""


def chunk(lst, size):
    for i in range(0, len(lst), size):
        yield lst[i : i + size]


def format_messages_for_prompt(messages: list[dict]) -> str:
    lines = []
    for msg in messages:
        labels = [
            l for l in msg.get("labels", [])
            if l.startswith("CATEGORY_")
        ]
        lines.append(
            f"ID: {msg['id']}\n"
            f"From: {msg['from']}\n"
            f"Subject: {msg['subject']}\n"
            f"Gmail labels: {', '.join(labels) or 'none'}\n"
            f"Snippet: {msg['snippet'][:200]}"
        )
    return "\n\n---\n\n".join(lines)


def main():
    client = anthropic.Anthropic()

    with open(INPUT_FILE) as f:
        all_messages = json.load(f)

    print(f"Loaded {len(all_messages)} messages from {INPUT_FILE}")

    chunks = list(chunk(all_messages, MESSAGES_PER_REQUEST))
    print(f"Creating batch with {len(chunks)} requests ({MESSAGES_PER_REQUEST} messages each)...")

    requests = []
    for i, msg_chunk in enumerate(chunks):
        requests.append(
            Request(
                custom_id=f"chunk-{i:04d}",
                params=MessageCreateParamsNonStreaming(
                    model=MODEL,
                    max_tokens=1024,
                    system=[
                        {
                            "type": "text",
                            "text": SYSTEM_PROMPT,
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                    output_config={
                        "format": {
                            "type": "json_schema",
                            "schema": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "id": {"type": "string"},
                                        "category": {
                                            "type": "string",
                                            "enum": list(CATEGORIES.keys()),
                                        },
                                    },
                                    "required": ["id", "category"],
                                    "additionalProperties": False,
                                },
                            },
                        }
                    },
                    messages=[
                        {
                            "role": "user",
                            "content": format_messages_for_prompt(msg_chunk),
                        }
                    ],
                ),
            )
        )

    batch = client.messages.batches.create(requests=requests)
    print(f"Batch created: {batch.id}")
    print("Polling for completion...")

    while True:
        batch = client.messages.batches.retrieve(batch.id)
        counts = batch.request_counts
        print(
            f"\r  processing: {counts.processing}  succeeded: {counts.succeeded}"
            f"  errored: {counts.errored}",
            end="",
            flush=True,
        )
        if batch.processing_status == "ended":
            break
        time.sleep(15)

    print(f"\nBatch complete — succeeded: {batch.request_counts.succeeded}, errored: {batch.request_counts.errored}")

    # Build id → message lookup
    msg_by_id = {m["id"]: m for m in all_messages}

    results = []
    errors = []
    for result in client.messages.batches.results(batch.id):
        if result.result.type != "succeeded":
            errors.append(result.custom_id)
            continue
        msg = result.result.message
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            classifications = json.loads(text)
            for item in classifications:
                mid = item["id"]
                if mid in msg_by_id:
                    results.append({**msg_by_id[mid], "ai_category": item["category"]})
        except (json.JSONDecodeError, KeyError) as e:
            errors.append(f"{result.custom_id}: {e}")

    if errors:
        print(f"Errors in {len(errors)} chunks: {errors[:5]}")

    with open(OUTPUT_FILE, "w") as f:
        json.dump(results, f, indent=2)

    print(f"\nSaved {len(results)} classified messages to {OUTPUT_FILE}")

    # Category summary
    from collections import Counter
    counts = Counter(m["ai_category"] for m in results)
    print("\nCategory breakdown:")
    for cat, count in counts.most_common():
        print(f"  {count:5d}  {cat}")


if __name__ == "__main__":
    main()
