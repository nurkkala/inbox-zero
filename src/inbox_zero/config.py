"""Centralised configuration for inbox-zero pipeline."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

CONFIG_FILE = Path("inbox_zero_config.json")


class Config(BaseModel):
    input_file: Path = Path("data/inbox_messages.json")
    classified_file: Path = Path("data/inbox_classified.json")
    recommendations_file: Path = Path("data/inbox_recommendations.json")
    unsubscribe_log_file: Path = Path("data/unsubscribe_log.json")
    logs_dir: Path = Path("logs")
    undo_dir: Path = Path("logs/undo")
    stats_file: Path = Path("logs/stats.jsonl")
    state_file: Path = Path("logs/state.json")

    llm_model: str = "claude-haiku-4-5"
    llm_batch_size: int = 20

    keep_newsletter_senders: list[str] = []
    safelist_senders: list[str] = []
    safelist_domains: list[str] = []


def load_config() -> Config:
    """Load config from inbox_zero_config.json if present, else use defaults."""
    if CONFIG_FILE.exists():
        return Config.model_validate_json(CONFIG_FILE.read_text())
    return Config()
