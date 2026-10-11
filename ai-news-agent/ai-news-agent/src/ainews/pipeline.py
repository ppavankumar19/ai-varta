"""Orchestration: ingest (fetch -> normalise -> filter -> dedupe -> tag -> store) and digest."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from .config import Settings, SourceConfig
from .db import Database
from .dedupe import find_near_duplicate
from .digest import build_digest, format_item
from .fetchers import get_fetcher
from .models import Article
from .net import Http
from .normalize import canonical_url, title_norm, url_hash
from .summarizer import Summarizer
from .tagging import looks_like_ai, tag_article

log = logging.getLogger(__name__)


@dataclass
class IngestReport:
    new: int = 0
    dups: int = 0
    ok_sources: int = 0
    failed: list = field(default_factory=list)
    alerts: list = field(default_factory=list)


@dataclass
class Digest:
    messages: list
    article_ids: list


def rank_articles(articles: list[Article], now_ts: float, half_life_h: float = 48.0) -> None:
    for a in articles:
        age_h = max(0.0, (now_ts - a.published_ts) / 3600)
        a.rank = a.score * 0.5 ** (age_h / half_life_h)


def select_diverse(articles: list[Article], n: int, per_source_cap: int) -> list[Article]:
    chosen, counts = [], {}
    for a in sorted(articles, key=lambda x: x.rank, reverse=True):
        if counts.get(a.source_id, 0) >= per_source_cap:
            continue
        counts[a.source_id] = counts.get(a.source_id, 0) + 1
        chosen.append(a)
        if len(chosen) >= n:
            break
    return chosen


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        sources: list[SourceConfig],
        http: Http,
        summarizer: Summarizer | None = None,
    ):
        self.settings = settings
        self.db = db
        self.sources = [s for s in sources if s.enabled]
        self.http = http
        self.summarizer = summarizer or Summarizer(settings)

    # ------------------------------------------------------------------ ingest
    def run_ingest(self) -> IngestReport:
        report = IngestReport()
        now = time.time()
        recent = self.db.recent_titles(now - 72 * 3600)
        max_age = self.settings.max_item_age_hours * 3600

        for src in self.sources:
            try:
                items = get_fetcher(src).fetch(self.http, self.db)
            except Exception as exc:
                log.warning("fetch failed for %s: %s", src.id, exc)
                self.db.log_fetch(src.id, False, 0, f"{type(exc).__name__}: {exc}")
                report.failed.append(src.id)
                n = self.db.consecutive_failures(src.id)
                if n == self.settings.alert_after_failures:
                    report.alerts.append(f"⚠️ Source '{src.id}' has failed {n} times in a row: {exc}")
                continue

            new = 0
            for it in items:
                published = it.published or datetime.now(timezone.utc)
                pts = min(published.timestamp(), now)  # clamp future-dated items
                if now - pts > max_age:
                    continue
                if src.ai_filter and not looks_like_ai(f"{it.title} {it.text}"):
                    continue
                canon = canonical_url(it.url)
                h = url_hash(canon)
                if self.db.article_exists(h):
                    continue
                tn = title_norm(it.title)
                match = find_near_duplicate(tn, recent, self.settings.dedupe_threshold)
                if match is not None:
                    self.db.bump_dup(match)
                    report.dups += 1
                    continue
                tags = tag_article(it.title, it.text, src)
                aid = self.db.insert_article(
                    {
                        "url_hash": h, "url": canon, "title": it.title, "title_norm": tn,
                        "source_id": src.id, "source_name": src.name, "kind": src.kind,
                        "region": src.region, "regions": tags.regions, "companies": tags.companies,
                        "topics": tags.topics, "tone": tags.tone, "text": it.text,
                        "score": tags.score, "published_ts": pts,
                    }
                )
                recent[aid] = tn
                new += 1
            self.db.log_fetch(src.id, True, new)
            report.new += new
            report.ok_sources += 1

        log.info(
            "ingest done: %d new, %d duplicates, %d ok, %d failed",
            report.new, report.dups, report.ok_sources, len(report.failed),
        )
        self._ping_healthcheck(report)
        return report

    def _ping_healthcheck(self, report: IngestReport) -> None:
        if self.settings.healthcheck_url and report.ok_sources > 0:
            try:
                httpx.get(self.settings.healthcheck_url, timeout=10)
            except Exception as exc:
                log.warning("healthcheck ping failed: %s", exc)

    # ------------------------------------------------------------------ digest
    def prepare_digest(
        self,
        region: str | None = None,
        company: str | None = None,
        unposted_only: bool = False,
        limit: int | None = None,
        lookback_hours: int | None = None,
    ) -> Digest:
        now = time.time()
        since = now - (lookback_hours or self.settings.lookback_hours) * 3600
        rows = self.db.candidates(since, region=region, company=company, unposted_only=unposted_only)
        rank_articles(rows, now)
        chosen = select_diverse(rows, limit or self.settings.digest_size, self.settings.per_source_cap)
        for a in chosen:
            if not a.summary:
                a.summary = self.summarizer.summarize(a)
                if a.summary:
                    self.db.set_summary(a.id, a.summary)
        local_now = datetime.now(ZoneInfo(self.settings.timezone))
        messages = build_digest(chosen, now=local_now, region=region, company=company)
        return Digest(messages=messages, article_ids=[a.id for a in chosen])


def publish_daily(
    pipeline: Pipeline,
    publishers: list,
    region: str | None = None,
    company: str | None = None,
    mark: bool = True,
):
    """Build the digest from unposted articles and push it to every publisher.

    Returns (n_articles, ok). Articles are marked posted only if at least one publisher succeeded,
    so a total delivery failure is retried on the next attempt instead of losing the news.
    """
    d = pipeline.prepare_digest(region=region, company=company, unposted_only=True)
    if not d.article_ids:
        log.info("no unposted articles; skipping digest")
        return 0, True
    delivered = 0
    for pub in publishers:
        try:
            pub.send(d.messages)
            delivered += 1
        except Exception as exc:
            log.error("publisher %s failed: %s", getattr(pub, "name", pub), type(exc).__name__)
    if delivered and mark:
        pipeline.db.mark_posted(d.article_ids)
    return len(d.article_ids), bool(delivered)


def publish_breaking(pipeline: Pipeline, publishers: list) -> int:
    """Push very high-scoring fresh stories immediately (opt-in via BREAKING_THRESHOLD > 0).

    Capped at BREAKING_MAX_PER_DAY per rolling 24 h. Posted stories are excluded from the daily digest.
    """
    s = pipeline.settings
    if s.breaking_threshold <= 0:
        return 0
    now = time.time()
    budget = s.breaking_max_per_day - pipeline.db.breaking_count_since(now - 86400)
    if budget <= 0:
        return 0
    cands = pipeline.db.breaking_candidates(now - 6 * 3600, s.breaking_threshold, limit=budget)
    sent = 0
    for a in cands:
        if not a.summary:
            a.summary = pipeline.summarizer.summarize(a)
            if a.summary:
                pipeline.db.set_summary(a.id, a.summary)
        msg = "🚨 <b>Breaking</b>\n\n" + format_item(a)
        ok = False
        for pub in publishers:
            try:
                pub.send([msg])
                ok = True
            except Exception as exc:
                log.error("breaking alert via %s failed: %s", getattr(pub, "name", pub), type(exc).__name__)
        if ok:
            pipeline.db.mark_breaking(a.id)
            sent += 1
    return sent


def build_pipeline(settings: Settings, sources: list[SourceConfig], db: Database | None = None):
    db = db or Database(settings.db_path)
    http = Http(settings.user_agent, settings.http_min_interval)
    return Pipeline(settings, db, sources, http)
