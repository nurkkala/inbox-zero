# Inbox Zero

A pipeline for triaging a Gmail inbox to zero using rule-based classification and Claude Haiku.

## Pipeline

```
fetch-inbox → classify → recommend → [review] → execute
                                               → undo (if needed)
stats (any time)
```

Run the full planning pipeline with `make plan`, or step through individually.

## Commands

| Command | Description |
|---|---|
| `uv run fetch-inbox` | Fetch Gmail inbox metadata → `inbox_messages.json`. Incremental by default (only new messages since last run). Use `--full` to re-fetch everything and prune archived messages from both data files. |
| `uv run classify` | Two-pass classification: rules then Claude Haiku for low-confidence messages → `inbox_classified.json`. Incremental: skips already-classified messages. Use `--force` to re-classify all. |
| `uv run recommend` | Apply action logic to **inbox-only** messages (skips already-archived). Checks `unsubscribe_log.json` and skips already-unsubscribed senders. Outputs `inbox_recommendations.json` + Rich report. Pass `--keep "Sender Name"` to mark newsletters to keep. |
| `uv run execute` | Archive, flag, and unsubscribe in Gmail. After archiving, strips `INBOX` label from archived messages in `inbox_classified.json` so subsequent `recommend` runs don't re-recommend them. |
| `uv run execute --dry-run` | Preview what execute would do without touching Gmail. |
| `uv run execute` | Archive, flag, and unsubscribe in Gmail. Saves undo log to `logs/undo_TIMESTAMP.json`. |
| `uv run undo` | Reverse the last execute run (re-adds archived messages to inbox). |
| `uv run list-categories` | Rich summary table of the classified inbox. |
| `uv run top-senders` | Top N senders by message count (reads `inbox_messages.json`, no API call). |
| `uv run stats` | Inbox size trend from `logs/stats.jsonl`. Use `--last N` to limit snapshots. |

All commands accept `--help` for full option list.

## Data Files

| File | Contents |
|---|---|
| `data/inbox_messages.json` | Raw fetched messages: id, from, subject, date, labels, snippet, list_unsubscribe |
| `data/inbox_classified.json` | Messages + category, confidence, action_required, direct_message |
| `data/inbox_recommendations.json` | Per-message actions + newsletter groups |
| `data/unsubscribe_log.json` | Persistent record of unsubscribe attempts (sender, method, status, timestamp) |
| `logs/state.json` | Pipeline state: last_fetch_at timestamp for incremental runs |
| `logs/stats.jsonl` | One StatSnapshot per recommend/execute run (JSONL) |
| `logs/undo/undo_TIMESTAMP.json` | Undo record written after each execute run |
| `logs/YYYY-MM-DD_HH-MM-SS.log` | Timestamped log file per process invocation |

`data/` and `logs/` are gitignored (contain personal email content).

## Configuration

Copy and edit `inbox_zero_config.json` (gitignored) to customise behaviour:

```json
{
  "keep_newsletter_senders": [
    "heather cox richardson from letters from an american",
    "jake meador",
    "skye jethani"
  ],
  "safelist_senders": [
    "Darci Nurkkala"
  ],
  "safelist_domains": [
    "myfamily.com"
  ],
  "llm_model": "claude-haiku-4-5",
  "llm_batch_size": 20
}
```

All sender/domain matches are case-insensitive. `safelist_senders` and `safelist_domains` are never archived or unsubscribed regardless of category. `keep_newsletter_senders` can also be passed per-run with `--keep "Sender Name"`.

## Classification Categories

| Category | Default action | Override |
|---|---|---|
| personal | keep | — |
| financial | archive | action_required → flag |
| transactional | archive | action_required → flag |
| notification | archive | action_required → flag |
| charitable_giving | keep | receipt subject → archive |
| newsletter | unsubscribe candidate | in keep list → keep |
| social | archive | direct_message → keep |
| promotional | archive | — |
| news | archive | — |
| other | archive | — |

Safelist overrides all of the above.

## Package Structure

```
src/inbox_zero/
  models.py          # Pydantic models (Message, ClassifiedMessage, etc.)
  config.py          # Config model, loads from inbox_zero_config.json
  logging_config.py  # get_logger() → logs/TIMESTAMP.log
  fetch_inbox.py     # fetch-inbox command
  classify.py        # classify command
  recommend.py       # recommend command
  execute.py         # execute command
  undo.py            # undo command
  stats.py           # stats command
  summarize.py       # list-categories command
  top_senders.py     # top-senders command
```

## Authentication

Gmail access uses the `gws` CLI (`gws auth login` to authenticate). The Anthropic API key is read from `ANTHROPIC_API_KEY` in `.env` (loaded automatically by `uv run`).

## Idempotency

After `execute` runs:
- Archived messages have `INBOX` stripped from their labels in `inbox_classified.json`
- `recommend` filters to only messages with `INBOX` in labels — already-archived messages are skipped
- `recommend` checks `unsubscribe_log.json` and skips already-unsubscribed senders
- `fetch-inbox` (incremental) only fetches new messages; `fetch-inbox --full` re-fetches everything and prunes both data files

Subsequent `make plan` runs are therefore safe and produce only new/pending work.

## First-Time Setup

```bash
uv sync
gws auth login          # authenticate with Google
# add ANTHROPIC_API_KEY to .env
make plan               # fetch → classify → recommend
make execute-dry        # review
make execute            # apply
```
