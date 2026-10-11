"""Plain data objects shared across modules."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime

from .config import SourceConfig


@dataclass
class RawItem:
    """What a fetcher returns, before normalisation/tagging."""

    source: SourceConfig
    title: str
    url: str
    published: datetime | None
    text: str = ""


def impact_label(score: float) -> str:
    if score >= 5.0:
        return "high"
    if score >= 3.5:
        return "medium"
    return "low"


@dataclass
class Article:
    id: int
    url: str
    title: str
    source_id: str
    source_name: str
    kind: str
    region: str
    regions: list = field(default_factory=list)
    companies: list = field(default_factory=list)
    topics: list = field(default_factory=list)
    tone: str = "neutral"
    text: str = ""
    summary: str = ""
    score: float = 0.0
    dup_count: int = 0
    published_ts: float = 0.0
    posted_ts: float | None = None
    rank: float = 0.0

    @property
    def impact(self) -> str:
        return impact_label(self.score)

    @classmethod
    def from_row(cls, row) -> "Article":
        return cls(
            id=row["id"],
            url=row["url"],
            title=row["title"],
            source_id=row["source_id"],
            source_name=row["source_name"],
            kind=row["kind"],
            region=row["region"],
            regions=json.loads(row["regions"]),
            companies=json.loads(row["companies"]),
            topics=json.loads(row["topics"]),
            tone=row["tone"],
            text=row["text"],
            summary=row["summary"],
            score=row["score"],
            dup_count=row["dup_count"],
            published_ts=row["published_ts"],
            posted_ts=row["posted_ts"],
        )
