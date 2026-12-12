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
from .digest import build_digest_parts, format_item
from .fetchers import get_fetcher
from .models import Article
from .net import Http
from .normalize import canonical_url, title_norm, url_hash
from .summarizer import Summarizer
from .translate import translate_articles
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
    message_ids: list = field(default_factory=list)  # article ids carried by each message
    has_more: bool = False                            # another page exists (the More ▸ button)
    translated: bool = False                          # titles/summaries were machine-translated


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
        self.summarizer.usage_hook = self._record_llm_usage
        self.bot_username = ""  # set by the bot at startup; channel digests point readers to it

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
            # Undated items on a source's very first fetch (typical for HTML listing pages) are
            # the site's back catalogue, not news: store them as already-seen with an old
            # timestamp so they never reach a digest, but later fetches recognise them by URL.
            first_fetch = not self.db.source_has_articles(src.id)
            for it in items:
                baseline = it.published is None and first_fetch
                if baseline:
                    pts = now - max_age - 1
                else:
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
                match = None if baseline else find_near_duplicate(tn, recent, self.settings.dedupe_threshold)
                if match is not None:
                    self.db.bump_dup(match, url_hash=h)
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
                if not baseline:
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

    def today(self) -> str:
        """Today's date in TIMEZONE; daily limits and usage numbers reset at local midnight."""
        return datetime.now(ZoneInfo(self.settings.timezone)).strftime("%Y-%m-%d")

    def _record_llm_usage(self, kind: str, ok: bool, in_tokens: int, out_tokens: int) -> None:
        self.db.add_llm_usage(self.today(), kind, ok, in_tokens, out_tokens)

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
        for_channel: bool = False,
        page: int = 0,
        lang: str = "en",
    ) -> Digest:
        now = time.time()
        since = now - (lookback_hours or self.settings.lookback_hours) * 3600
        rows = self.db.candidates(since, region=region, company=company, unposted_only=unposted_only)
        rank_articles(rows, now)
        n = limit or self.settings.digest_size
        # Page k = the best of what pages 0..k-1 did not show, so pages never repeat a story.
        pool, chosen = rows, []
        for _ in range(page + 1):
            chosen = select_diverse(pool, n, self.settings.per_source_cap)
            shown = {a.id for a in chosen}
            pool = [a for a in pool if a.id not in shown]
        for a in chosen:
            if not a.summary:
                a.summary, from_llm = self.summarizer.summarize_ex(a)
                if a.summary and from_llm:  # extractive is recomputed each time, never saved
                    self.db.set_summary(a.id, a.summary)
        local_now = datetime.now(ZoneInfo(self.settings.timezone))
        shown = translate_articles(chosen, lang, self.db, self.summarizer) if lang != "en" else chosen
        translated = any(a.title != b.title for a, b in zip(shown, chosen))
        parts = build_digest_parts(shown, now=local_now, region=region, company=company,
                                   bot_username=self.bot_username if for_channel else None,
                                   start=page * n + 1,
                                   note="🌐 Translated by AI from English" if translated else "")
        return Digest(
            messages=[text for text, _ in parts],
            article_ids=[a.id for a in chosen],
            message_ids=[ids for _, ids in parts],
            has_more=bool(pool) and bool(chosen),
            translated=translated,
        )


def publish_daily(
    pipeline: Pipeline,
    publishers: list,
    region: str | None = None,
    company: str | None = None,
    mark: bool = True,
):
    """Build the digest from unposted articles and push it to every publisher, message by message.

    Returns (n_articles_delivered, ok). `ok` means every message reached at least one publisher.
    Articles are marked posted per delivered message, so after a partial failure (e.g. Telegram
    down after message 1 of 3) a retry sends only the remaining stories instead of repeating
    the ones already in the channel. A publisher that fails is skipped for the rest of this run.
    """
    d = pipeline.prepare_digest(region=region, company=company, unposted_only=True, for_channel=True)
    if not d.article_ids:
        log.info("no unposted articles; skipping digest")
        return 0, True
    live = list(publishers)
    delivered_ids: list[int] = []
    all_ok = True
    for text, ids in zip(d.messages, d.message_ids):
        sent = False
        for pub in list(live):
            try:
                pub.send([text])
                sent = True
            except Exception as exc:
                log.error("publisher %s failed: %s", getattr(pub, "name", pub), type(exc).__name__)
                live.remove(pub)
        if not sent:
            all_ok = False
            break
        delivered_ids.extend(ids)
        if mark and ids:
            pipeline.db.mark_posted(ids)
    return len(delivered_ids), all_ok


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
            a.summary, from_llm = pipeline.summarizer.summarize_ex(a)
            if a.summary and from_llm:
                pipeline.db.set_summary(a.id, a.summary)
        msg = "🚨 <b>Breaking news</b>\n\n" + format_item(a, now_ts=time.time())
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
