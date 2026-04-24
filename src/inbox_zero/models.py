"""Shared Pydantic models for inbox-zero pipeline."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field


class Category(str, Enum):
    newsletter = "newsletter"
    promotional = "promotional"
    transactional = "transactional"
    notification = "notification"
    financial = "financial"
    personal = "personal"
    social = "social"
    news = "news"
    charitable_giving = "charitable_giving"
    other = "other"


class Confidence(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class Action(str, Enum):
    keep = "keep"
    archive = "archive"
    flag = "flag"
    unsubscribe_candidate = "unsubscribe_candidate"


class Message(BaseModel):
    """Raw fetched message — inbox_messages.json."""

    id: str
    threadId: str
    labels: list[str] = Field(default_factory=list)
    snippet: str = ""
    from_: str = Field(alias="from", default="")
    from_email: str = ""
    subject: str = ""
    date: str = ""
    list_unsubscribe: str = ""

    model_config = {"populate_by_name": True}

    def model_dump_for_json(self) -> dict:
        """Dump with 'from' key (not 'from_') for JSON serialisation."""
        d = self.model_dump(by_alias=True)
        return d


class ClassifiedMessage(Message):
    """Message with classification fields — inbox_classified.json."""

    category: Category = Category.other
    confidence: Confidence = Confidence.low
    action_required: bool = False
    direct_message: bool = False
    llm_reclassified: bool = False


class Recommendation(BaseModel):
    """Per-message action recommendation."""

    id: str
    threadId: str
    from_: str = Field(alias="from", default="")
    from_email: str = ""
    subject: str = ""
    category: str = ""
    action: Action
    reason: str
    list_unsubscribe: str = ""

    model_config = {"populate_by_name": True}


class NewsletterGroup(BaseModel):
    """Grouped newsletter sender for unsubscribe decisions."""

    sender: str
    from_email_domain: str
    message_count: int
    has_unsubscribe: bool
    list_unsubscribe: str = ""
    action: Action
    message_ids: list[str] = Field(default_factory=list)


class RecommendationsReport(BaseModel):
    """Full recommendations output — inbox_recommendations.json."""

    generated_at: datetime
    summary: dict[str, int] = Field(default_factory=dict)
    actions: list[Recommendation] = Field(default_factory=list)
    newsletter_groups: list[NewsletterGroup] = Field(default_factory=list)


class UndoRecord(BaseModel):
    """Record of a single execute run, for undo purposes."""

    executed_at: datetime
    archived_ids: list[str] = Field(default_factory=list)
    flagged_ids: list[str] = Field(default_factory=list)
    unsubscribed_senders: list[str] = Field(default_factory=list)


class StatSnapshot(BaseModel):
    """Inbox size snapshot appended to logs/stats.jsonl after each run."""

    timestamp: datetime
    inbox_total: int
    unread: int
    by_category: dict[str, int] = Field(default_factory=dict)


class State(BaseModel):
    """Persistent pipeline state — logs/state.json."""

    last_fetch_at: datetime | None = None


class UnsubscribeMethod(str, Enum):
    http = "http"
    mailto = "mailto"
    none = "none"


class UnsubscribeStatus(str, Enum):
    success = "success"
    failed = "failed"
    no_header = "no_header"


class UnsubscribeAttempt(BaseModel):
    """Record of one unsubscribe attempt — data/unsubscribe_log.json."""

    sender: str
    attempted_at: datetime
    method: UnsubscribeMethod
    url: str = ""
    status: UnsubscribeStatus
    detail: str = ""  # error message or response info
