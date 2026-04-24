"""Rule-based inbox classifier using Gmail labels and heuristics."""

import json
from collections import Counter

INPUT_FILE = "inbox_messages.json"
OUTPUT_FILE = "inbox_classified.json"

# Sender name/email fragments only (NOT subject) → category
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

# Subject line fragments → category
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


def classify(msg: dict) -> tuple[str, str]:
    """Return (category, confidence) where confidence is high/medium/low."""
    labels = set(msg.get("labels", []))
    from_raw = msg.get("from_email", "").lower()
    sender = msg.get("from", "").lower()
    sender_combined = f"{sender} {from_raw}"  # subject excluded
    subject = msg.get("subject", "").lower()

    # High confidence: direct Gmail label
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

    # Medium confidence: sender/domain rule
    for category, keywords in SENDER_RULES.items():
        for kw in keywords:
            if kw in sender_combined:
                return category, "medium"

    # Low confidence: subject keyword
    for category, keywords in SUBJECT_RULES.items():
        for kw in keywords:
            if kw in subject:
                return category, "low"

    # Lowest confidence: CATEGORY_UPDATES fallback
    if "CATEGORY_UPDATES" in labels:
        return "notification", "low"

    return "other", "low"


def main():
    with open(INPUT_FILE) as f:
        messages = json.load(f)

    print(f"Classifying {len(messages)} messages...")

    for msg in messages:
        category, confidence = classify(msg)
        msg["category"] = category
        msg["confidence"] = confidence
        msg.pop("llm_reclassified", None)

    with open(OUTPUT_FILE, "w") as f:
        json.dump(messages, f, indent=2)

    counts = Counter(m["category"] for m in messages)
    low_conf = sum(1 for m in messages if m["confidence"] == "low")

    print(f"\nSaved to {OUTPUT_FILE}\n")
    print(f"{'Category':<16}  {'Count':>6}  {'%':>5}")
    print("-" * 32)
    for cat, n in counts.most_common():
        pct = 100 * n / len(messages)
        print(f"{cat:<16}  {n:>6}  {pct:>4.1f}%")

    print(f"\nConfidence: high={sum(1 for m in messages if m['confidence']=='high')}  "
          f"medium={sum(1 for m in messages if m['confidence']=='medium')}  "
          f"low={low_conf} (→ LLM pass)")

    print("\n--- Sample messages per category ---")
    seen = Counter()
    for msg in messages:
        cat = msg["category"]
        if seen[cat] < 3:
            conf = msg["confidence"]
            print(f"\n[{cat}/{conf}] {msg['from']} | {msg['subject'][:60]}")
            seen[cat] += 1


if __name__ == "__main__":
    main()
