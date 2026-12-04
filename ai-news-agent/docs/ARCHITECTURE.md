# ARCHITECTURE.md — AI Varta

Status key: ✅ built and tested · 🚧 in progress · 📐 designed, not built

## 1. What it is
An agent that collects AI news from company blogs, AI outlets, regional media and government feeds;
removes duplicates; tags, ranks and summarizes the stories; and posts a **daily digest to a Telegram channel**.
The same bot answers on-demand commands such as `/latest cn` or `/latest OpenAI`.

## 2. Topology: one process, no open ports

```
 ┌──────────────────────── ainews run (one asyncio process, systemd / Docker) ────────────────────────┐
 │                                                                                                      │
 │  bot.py ✅  python-telegram-bot, long polling (outbound only, no webhook / TLS / open port)          │
 │   ├─ command handlers  /latest /region /company /sources /status /ingest /publish                   │
 │   └─ JobQueue scheduler                                                                              │
 │        ├─ ingest_job   every INGEST_INTERVAL_MIN (60)  → then breaking alerts (opt-in)               │
 │        └─ digest_job   daily at DIGEST_TIME in TIMEZONE → regional digests → main digest → prune/backup │
 │                                                                                                      │
 │  Blocking work (HTTP, SQLite) runs in worker threads via asyncio.to_thread                          │
 └──────────────────────────────────────────────────────────────────────────────────────────────────────┘
        │ HTTPS out                          │ HTTPS out                         │ file
        ▼                                    ▼                                   ▼
   ~17 news feeds (RSS/Atom/HTML/HN)    api.telegram.org                    data/ainews.db (SQLite, WAL)
```

## 3. Data flow

### 3.1 Ingest (hourly) ✅ — "collect and store"
1. **Fetch** (`fetchers/`): one `Fetcher` class per source type: `rss`/`atom` (feedparser), `html` (CSS selector on a listing page; robots.txt checked; headline from a heading inside the link, teaser as summary; date from the card's `<time>`, ISO or readable text), `hn` (Hacker News Algolia API, ≥30 points).
2. **HTTP** (`net.py`): ≥1 s between requests to the same host; network errors, 429 and 5xx are retried 3× with backoff; conditional GET (ETag / Last-Modified). The ETag is saved only after the feed parses.
3. **Normalize** (`normalize.py`): HTML → text (1,500-character cap), canonical URL (https, no `www.`, no `utm_*` / tracking parameters, no fragment), `url_hash = sha1(url)`. Items older than 72 h are skipped.
4. **AI filter** (only for sources with `ai_filter: true`): keep only items matching AI keywords.
5. **Dedupe** (`dedupe.py`): exact (`url_hash` already stored), then fuzzy (`token_sort_ratio ≥ 82` against titles from the last 72 h). A fuzzy hit adds `dup_count += 1` and +0.6 score to the original story (at most 5 times), because wider coverage signals importance.
6. **Tag + score** (`tagging.py`): companies (22, regex aliases), regions (source region + keywords), topics, tone, and importance score = `2×weight + kind bonus + title boosts − clickbait penalty + company bonus`.
7. **Store** (`db.py`). Undated items on a source's *first* fetch are stored back-dated ("already seen") so a new scraper can't flood the digest with its archive.

### 3.2 Digest (daily, or `/latest`) ✅ — "pick and publish"
1. Candidates: stories from the last 30 h (`LOOKBACK_HOURS`), unposted, optionally filtered by region or company.
2. Rank: `score × 0.5^(age_hours / 48)`; at most 3 per source (`PER_SOURCE_CAP`); top 12 (`DIGEST_SIZE`).
3. Summarize (`summarizer.py`): extractive (first 1–2 sentences, ≤260 characters, free), or optionally Claude (`LLM_PROVIDER=anthropic`), falling back to extractive on any error. Summaries are cached in the database.
4. Format (`digest.py`): Telegram HTML, sections (Policy / Company / Research / News), messages ≤3,800 characters. **Each message records which story ids it carries.**
5. Publish (`pipeline.publish_daily` → `publishers/`): messages are sent one at a time, and each message's stories are marked posted as soon as it's delivered. A partial failure followed by a retry therefore never re-posts stories. Telegram sends are spaced ≥1.2 s apart, and a 429 response's `retry_after` is honoured.
6. If not fully delivered, the job retries in 15 min (3×), then alerts the admins. After the digest it prunes data older than 90 days and backs up the database (backup failures never trigger a re-send).

### 3.3 Breaking alerts ✅ (opt-in, `BREAKING_THRESHOLD > 0`)
After each ingest, unposted stories from the last 6 h with `score ≥ threshold` are posted immediately (at most `BREAKING_MAX_PER_DAY` per rolling 24 h) and then excluded from the digest.

## 4. Storage (SQLite) ✅
| Table | Holds |
|---|---|
| `articles` | One row per unique story: url, title, tags (JSON), score, `dup_count`, summary, `published_ts`, `posted_ts`, `breaking_ts` |
| `source_state` | ETag / Last-Modified per source |
| `fetch_log` | Every fetch: ok/fail, new item count, error. Powers `/status` and the alert after 3 failures in a row |
| `dup_urls` | URL hashes of duplicate copies already counted, so re-polling a feed doesn't count the same copy again |
| `prefs` | Per-chat default region / company for `/latest` |

## 5. Extension points
| To add… | Do this |
|---|---|
| An RSS/Atom source | One line in `config/sources.yaml` → `ainews check-sources` (no code) |
| A new source type (an API) | Subclass `Fetcher`, register it in `fetchers/__init__.py`, add the type to `VALID_TYPES` |
| A delivery channel (Slack, email…) | Subclass `Publisher`, register it in `publishers/__init__.py`, set `PUBLISHERS=telegram,slack` |
| A company / topic / keyword | Edit the dictionaries at the top of `tagging.py` |
| A region | `REGION_CODES` + keywords in `tagging.py`, flag in `digest.py` |

## 6. Code map (`ai-news-agent/`)
| Path | Purpose |
|---|---|
| `src/ainews/__main__.py` | CLI: `run`, `ingest`, `digest`, `check-sources`, `stats`, `backup`, `prune` |
| `src/ainews/config.py` | `Settings` from `.env`; `SourceConfig` from `sources.yaml` (validated) |
| `src/ainews/models.py` | `RawItem`, `Article`, impact labels |
| `src/ainews/net.py` | `Http`: per-host throttle, retries, conditional GET |
| `src/ainews/fetchers/` | `rss.py`, `htmllist.py`, `hn.py`, plus the lookup table in `__init__.py` |
| `src/ainews/normalize.py` | Text cleaning, canonical URL, hashing, title normalization |
| `src/ainews/dedupe.py` | Fuzzy near-duplicate match (rapidfuzz) |
| `src/ainews/tagging.py` | Companies, regions, topics, tone, score, AI filter |
| `src/ainews/summarizer.py` | Extractive + optional Claude summaries |
| `src/ainews/db.py` | All SQL (swap for Postgres here) |
| `src/ainews/digest.py` | Ranking output → Telegram HTML parts `(text, ids)` |
| `src/ainews/pipeline.py` | `run_ingest`, `prepare_digest`, `publish_daily`, `publish_breaking` |
| `src/ainews/publishers/` | `telegram.py`, `console.py`, plus the lookup table |
| `src/ainews/bot.py` | Commands, scheduled jobs, digest retry, admin alerts |
| `tests/test_core.py` | 15 original tests (end to end with fake HTTP) |
| `tests/test_fixes.py` | 14 regression tests for the 2026-12-04 fixes |
| `config/sources.yaml` | Source list |
| `deploy/` | `install.sh`, hardened `ainews.service` (systemd) |
| `Dockerfile`, `docker-compose.yml` | Container option (non-root uid 10001) |
| `docs/` | Project docs: this file, `AGENTS.md`, `SETUP_GUIDE.md`, `PROJECT_STATE.md`, `LEARNING_LOG.md`, `scope.md`, `implementation.md` |

## 7. Planned 📐
- LLM-based tagging and ranking (if a week of real output scores below 80% relevance)
- Embedding-based story clustering instead of fuzzy titles
- More regions (JP, KR, Middle East), multilingual sources with translation
- Weekly roundup, inline buttons and subscriptions, Postgres, a small web dashboard
