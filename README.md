# Inbox Zero

A command-line pipeline for triaging a Gmail inbox to zero. It fetches your inbox, classifies every message using a combination of rules and Claude Haiku, generates an action plan (archive, flag, unsubscribe), and executes that plan against Gmail — with a full undo if anything goes wrong.

## Pipeline

![Pipeline diagram](diagrams/pipeline.svg)

`make plan` runs the first three steps. Review the recommendations report, then run `make execute-dry` and `make execute` when you're ready.

## Features

- **Incremental fetching** — only new messages are fetched after the first run
- **Two-pass classification** — fast rule-based pass first, Claude Haiku for low-confidence messages
- **Nine categories** — newsletter, promotional, transactional, financial, notification, personal, social, news, charitable_giving
- **Action-aware** — detects `action_required` on financial/transactional/notification messages so they're flagged rather than archived
- **Direct-message detection** — social direct messages are kept; generic social content is archived
- **Safelist** — named senders/domains are never archived regardless of category
- **Newsletter management** — unsubscribes from unwanted newsletters via `List-Unsubscribe` header
- **Undo** — every execute run saves an undo record; `make undo` reverses it
- **Stats** — inbox size history with trend sparkline
- **Logging** — every command writes a timestamped log file to `logs/`

## Installation

```bash
# Install dependencies
uv sync

# Authenticate with Google
gws auth login

# Add your Anthropic API key
echo "ANTHROPIC_API_KEY=sk-ant-..." > .env
```

Requires [uv](https://github.com/astral-sh/uv) and the [gws CLI](https://github.com/google-workspace-tools/gws) for Gmail authentication.

## Usage

### Full pipeline

```bash
make plan         # fetch → classify → recommend (review the report)
make execute-dry  # preview what execute would do
make execute      # apply: archive, flag, unsubscribe
```

### Individual steps

```bash
make fetch          # fetch new messages (incremental)
make fetch-full     # re-fetch all messages
make classify       # classify new messages
make classify-force # re-classify all messages
make recommend      # generate recommendations report
make execute-dry    # preview without touching Gmail
make execute        # apply recommendations
make undo           # reverse last execute
```

### Reports

```bash
make list           # category summary with top senders
make top-senders    # top N senders by message count
make stats          # inbox size trend over time
```

### Re-processing from scratch

```bash
make fetch-full       # re-fetch all + prune archived messages from data files
make classify-force   # re-classify everything
make recommend
```

### Maintenance

```bash
make clean-logs     # delete *.log files (keeps state, stats, undo records)
make diagrams       # regenerate pipeline SVG and PDF (requires graphviz)
```

All commands accept `--help` for full options.

## Configuration

Create `inbox_zero_config.json` in the project root to customise behaviour (the file is gitignored):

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

All sender/domain matching is case-insensitive. Newsletter senders can also be passed per-run with `uv run recommend --keep "Sender Name"`.

## Classification Categories

| Category | Default action | Override |
|---|---|---|
| personal | keep | — |
| financial | archive | `action_required` → flag |
| transactional | archive | `action_required` → flag |
| notification | archive | `action_required` → flag |
| charitable_giving | keep | receipt subject → archive |
| newsletter | unsubscribe | in keep list → keep |
| social | archive | `direct_message` → keep |
| promotional | archive | — |
| news | archive | — |
| other | archive | — |

The safelist overrides all of the above.

## Data Layout

```
data/
  inbox_messages.json          raw fetched messages
  inbox_classified.json        messages + classification fields
  inbox_recommendations.json   per-message action plan

logs/
  state.json                   last_fetch_at for incremental runs
  stats.jsonl                  inbox size snapshots (JSONL)
  PROGRAM_YYYY-MM-DD_HH-MM-SS.log   per-run log files
  undo/
    undo_TIMESTAMP.json        undo records from execute runs
```

`data/` and `logs/` are gitignored.

## Developer Notes

### Package structure

```
src/inbox_zero/
  models.py          Pydantic models shared across the pipeline
  config.py          Config model, loaded from inbox_zero_config.json
  logging_config.py  setup_logging() / get_logger() → logs/PROGRAM_TIMESTAMP.log
  fetch_inbox.py     fetch-inbox command
  classify.py        classify command (rules + LLM)
  recommend.py       recommend command
  execute.py         execute command
  undo.py            undo command
  stats.py           stats command
  summarize.py       list-categories command
  top_senders.py     top-senders command
```

### Adding a new command

1. Create `src/inbox_zero/yourcommand.py` with a Typer `app` and call `setup_logging("yourcommand")` at the top of `main()`
2. Add an entry point to `pyproject.toml` under `[project.scripts]`
3. Run `uv sync`
4. Add a `make` target

### Re-classifying from scratch

```bash
make fetch-full       # re-fetch all messages with latest headers
make classify-force   # re-classify everything
make recommend
```

### Unsubscribe headers

The `List-Unsubscribe` header is only populated on messages fetched after it was added to `HEADERS_TO_FETCH`. If all newsletter senders show "no header", run `make fetch-full` to re-fetch everything.
