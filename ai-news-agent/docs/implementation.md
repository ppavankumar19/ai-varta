# Implementation Plan — AI News Telegram Agent

Everything described here exists in this repository and is covered by tests (`pytest`).

## 1. Architecture

```
            config/sources.yaml                         .env
                    │                                     │
                    ▼                                     ▼
 ┌────────────┐  ┌──────────┐  ┌───────────┐  ┌─────────────┐  ┌──────────┐
 │  Fetchers  │─▶│ Normalise│─▶│  Dedupe   │─▶│ Tag + Score │─▶│  SQLite  │
 │ rss / html │  │ clean,   │  │ URL hash  │  │ region,     │  │ articles │
 │ (+ plugins)│  │ canonical│  │ + fuzzy   │  │ company,    │  │ fetch_log│
 └─────▲──────┘  │ URL      │  │ title     │  │ topic, tone │  │ prefs    │
       │         └──────────┘  └───────────┘  └─────────────┘  └────┬─────┘
  Http (throttle,                                                    │
  retry, ETag)                       ┌───────────────────────────────┘
                                     ▼
                 rank (score × recency) → diversity cap → summarise (top N only)
                                     ▼
                         Digest formatter (Telegram HTML, auto-split)
                                     ▼
                  Publishers: telegram │ console │ (email, slack, …)
                                     ▲
              Telegram bot commands ─┘      Scheduler: hourly ingest, daily digest
              (/latest /region …)           (python-telegram-bot JobQueue, one process)
```

One process (`ainews run`) runs the bot (long polling — **no inbound ports, no webhook, no TLS cert**)
and both scheduled jobs. Blocking work (HTTP, SQLite) runs in worker threads via `asyncio.to_thread`.

## 2. Repository layout

```
ai-news-agent/
├── README.md                  quickstart
├── docs/scope.md              goals, sources, phases, success criteria
├── docs/implementation.md     this file
├── pyproject.toml             packaging; `ainews` console script
├── requirements.txt / -dev    dependencies
├── .env.example               all settings, documented
├── config/sources.yaml        source registry (add sources here)
├── src/ainews/
│   ├── config.py              Settings + SourceConfig loading/validation
│   ├── models.py              RawItem, Article, impact_label
│   ├── net.py                 Http: per-host throttle, retry/backoff, conditional GET
│   ├── fetchers/              base.py · rss.py · htmllist.py · hn.py · __init__.py (registry)
│   ├── normalize.py           HTML→text, canonical URL, hashing, title normalisation
│   ├── dedupe.py              fuzzy near-duplicate matching (rapidfuzz)
│   ├── tagging.py             regions, companies, topics, tone, importance score, AI filter
│   ├── summarizer.py          extractive (default) + optional LLM with fallback
│   ├── db.py                  SQLite access layer
│   ├── digest.py              ranking output → Telegram HTML messages
│   ├── pipeline.py            run_ingest · prepare_digest · publish_daily
│   ├── publishers/            base.py · telegram.py · console.py · __init__.py (registry)
│   ├── bot.py                 commands + scheduled jobs + retry of failed digests
│   ├── logging_setup.py       rotating file + stdout, token-safe
│   └── __main__.py            CLI: run | ingest | digest | check-sources | stats | prune
├── tests/test_core.py         15 tests incl. end-to-end ingest→dedupe→digest→publish, breaking alerts, backups
├── tests/test_fixes.py        14 regression tests: partial delivery, ETag, tagging false positives, undated items
├── Dockerfile · docker-compose.yml
└── deploy/                    install.sh · ainews.service (hardened systemd unit)
```

## 3. Components in detail

### 3.1 Data collection
| Type | Module | Notes |
|---|---|---|
| `rss` / `atom` | `fetchers/rss.py` | feedparser; sends `If-None-Match` / `If-Modified-Since`; a 304 returns nothing |
| `html` | `fetchers/htmllist.py` | CSS `link_selector` on a listing page; **checks robots.txt**; for sites without feeds. Date from a nearby `<time datetime>` if present |
| (future) `api` | add a class | Hacker News Algolia, GDELT, NewsAPI etc.; see §7 |

`Http` (`net.py`) enforces ≥1 s between requests to the same host, retries network errors / 429 / 5xx
3× with exponential backoff + jitter, 20 s timeout, and identifies itself via `USER_AGENT`.
Fetching is sequential on purpose (polite, simple); 17 sources ≈ 20–40 s per cycle.

### 3.2 Normalisation
- HTML → plain text (BeautifulSoup/lxml), whitespace collapse, WordPress "appeared first on" footer removed, 1500-char cap.
- **Canonical URL:** force https, drop `www.`, strip `utm_*`/`fbclid`/etc. and fragments, trim trailing slash.
- `url_hash = sha1(canonical_url)` → exact-duplicate key (`UNIQUE` in SQLite).
- Items older than `MAX_ITEM_AGE_HOURS` (72 h) are ignored, which prevents a flood on first run; future-dated items are clamped to now.

### 3.3 De-duplication
1. **Exact:** `url_hash` already stored → skip.
2. **Fuzzy:** normalised title compared with all titles from the last 72 h using
   `rapidfuzz.fuzz.token_sort_ratio ≥ DEDUPE_THRESHOLD` (default 82). On a hit the new item is *not* stored;
   instead the original gets `dup_count += 1` and **+0.6 score (max 5 times)** — coverage by several outlets
   is a signal of importance.
3. Tuning: lower the threshold to merge more aggressively; raise it if different stories merge.
   Phase 3 can replace step 2 with embedding clustering.

### 3.4 Tagging and scoring (`tagging.py`, all rule-based and transparent)
- **Companies:** 22 entities with alias regexes (e.g. Anthropic ← `anthropic|claude`); sources can force a company.
- **Regions:** source region + keyword detection (`ai act`, `meity`, `beijing`, …).
- **Topics:** policy, research, models, chips, funding, safety, agents, products.
- **Tone:** positive / negative / neutral from a small lexicon (🟢 / 🔴 shown in digest).
- **Importance score** = `2 × source.weight` + kind bonus (policy +1, company +0.5)
  + title boosts (launch +1, "billion" +1.5, regulation/lawsuit +1, open-source +0.5, breakthrough +0.5)
  − clickbait penalty (how-to/best/top-N/review −1) + up to +1 for company mentions
  + duplicate-coverage bonus. Labels: **high ≥ 5 (🔥)**, **medium ≥ 3.5 (⭐)**, else low.
- **Ranking at digest time:** `score × 0.5^(age_hours / 48)`, then at most `PER_SOURCE_CAP` (3) per source, top `DIGEST_SIZE` (12).

### 3.5 Summarisation
- **Default (free):** extractive — first 1–2 informative sentences, ≤260 chars.
- **Optional LLM:** `LLM_PROVIDER=gemini|anthropic|openai|groq|ollama` + that provider's key → 1–2 sentence summaries.
  Gemini/OpenAI/Groq/Ollama share one OpenAI-compatible Chat Completions call (`summarizer.PROVIDERS`: address, default
  model, extra fields such as Gemini's `reasoning_effort: low`); Claude uses the official `anthropic` SDK with `effort: low`.
  `max_tokens` is 1024 because thinking tokens count against it; output is capped at 400 chars. Bad key / bad request is
  not retried; 429 / 5xx / network errors are retried once. Only the **~12 selected items per digest** are summarised
  (cost is a few cents/day or less), results are cached in the DB, any failure silently falls back to extractive.
  Article text is passed inside `<article>` tags with an instruction to treat it as untrusted data (prompt-injection guard).

### 3.6 Storage (SQLite, WAL mode)
| Table | Purpose |
|---|---|
| `articles` | one row per unique story: tags (JSON), score, `dup_count`, `summary`, `posted_ts` |
| `source_state` | ETag / Last-Modified per source |
| `fetch_log` | every fetch: ok/fail, new items, error → alerts and `/status` |
| `prefs` | per-chat default region / company |
| `chat_usage`, `llm_usage`, `banned` | AI chat limits per user/day, LLM calls/tokens per day, banned user ids |

Retention: `prune` deletes data older than 90 days (runs after each daily digest).
**Cloud option:** the DB path is one env var. Either (a) nightly `sqlite3 .backup` + `rclone`/`aws s3 cp` to object storage,
or (b) Litestream for continuous replication to S3-compatible storage, or (c) swap `db.py` for Postgres in Phase 3
(all SQL is isolated in that one file).

### 3.7 Delivery
- `Publisher.send(messages, chat_id=None)` is the plug-in interface. Included: `TelegramPublisher`, `ConsolePublisher`.
- `PUBLISHERS=telegram,console` sends to several targets. A message counts as delivered if ≥1 publisher accepts it;
  a publisher that fails is skipped for the rest of that digest.
- Telegram: HTML parse mode, previews off, messages ≤3800 chars (hard limit 4096) split on story boundaries with the
  section heading kept together with its first story, ≥1.2 s between any two sends (also across calls), 429 `retry_after` honoured,
  5xx/network retried 4×. An oversize block loses its markup instead of being cut mid-tag.
- **Per-message delivery tracking:** each message knows which stories it carries; stories are marked posted as soon as their
  message is delivered. If Telegram fails after message 1 of 3, the retry sends only the remaining stories (no duplicates in the channel).
- **Retry:** if a digest is not fully delivered, the job reschedules itself in 15 min up to 3 times, then alerts the admins.
  Prune/backup failures after a digest are logged but never trigger a re-send.

### 3.7a Phase 2 additions
- **Breaking alerts** (`pipeline.publish_breaking`): runs after every ingest when `BREAKING_THRESHOLD > 0`. Candidates are unposted stories
  from the last 6 h with `score ≥ threshold`, capped by `BREAKING_MAX_PER_DAY` per rolling 24 h. Sent stories get `breaking_ts` + `posted_ts`
  so they never repeat in the digest. Start around 5.5 and watch a few days; the score is `2×weight + bonuses`, so a 1.5-weight company blog
  announcing a launch reaches ≈ 4.5–5.5.
- **Regional channels** (`REGION_CHANNELS`): before the main digest the daily job publishes one filtered digest per configured region with
  `mark=False`, so stories are not consumed; only the main digest marks them posted.
- **Hacker News fetcher** (`type: hn`, Algolia API): drops stories under 30 points; pair with `ai_filter: true`.
- **Backups:** `Database.backup()` uses SQLite's online backup API (safe while running), runs after each daily digest, keeps `BACKUP_KEEP` copies.
  For off-box copies add e.g. `rclone sync /opt/ai-news-agent/data/backups remote:ainews-backups` to a cron entry.
- **Schema migration:** `breaking_ts` is added automatically to databases created by v0.1.
- **Docker:** `Dockerfile` + `docker-compose.yml` (non-root uid 10001; chown `data/` and `logs/` to it on the host).

### 3.8 Telegram bot
| Command | Who | Action |
|---|---|---|
| `/latest [region] [company]` | everyone | top 8 of last 72 h; uses saved prefs unless overridden; 3 s per-user cooldown |
| `/region <code\|all>` `/company <name\|all>` | everyone | save default filter for this chat |
| `/regions` `/companies` `/sources` `/help` | everyone | discovery |
| `/status` | admin | DB counts, today's AI calls/failures/tokens and top chat users (ids only), last result per source |
| `/ingest` `/publish` | admin | run a fetch / push the digest now |
| `/subscribe [region] [company]` `/unsubscribe` | everyone (private chat) | daily private digest at `DIGEST_TIME`, last 24 h, own filter |
| `/language` | everyone | headlines/summaries in English, Hindi or Telugu (AI-translated, cached) |
| `/ban <id>` `/unban <id>` | admin | the bot ignores that user (ids come from `/status`); `/ban` alone lists them |

Admins are the numeric IDs in `TELEGRAM_ADMIN_IDS`; with none configured, admin commands are disabled.

### 3.9 Observability
- Logging: stdout (→ journald) + rotating `logs/ainews.log` (2 MB × 5). httpx/httpcore are held at WARNING because
  they log URLs and **Telegram URLs contain the bot token**.
- `fetch_log` + `/status` give per-source health. **Alert** to all admins after `ALERT_AFTER_FAILURES` (3) consecutive failures of one source (sent once, at the threshold).
- Dead-man switch: set `HEALTHCHECK_URL` (healthchecks.io / Uptime Kuma push URL); pinged after each ingest with ≥1 healthy source.
  If the process dies or the network is down, the external service alerts you.
- systemd `Restart=on-failure` handles crashes; job-level exceptions are caught and logged without killing the bot.

## 4. Technical stack
| Concern | Choice |
|---|---|
| Python | 3.11+ (tested on 3.12) |
| HTTP | `httpx` |
| Feeds / HTML | `feedparser`, `beautifulsoup4` + `lxml` |
| Fuzzy matching | `rapidfuzz` |
| Retry | `tenacity` |
| Telegram | `python-telegram-bot[job-queue]` ≥ 21 (bot, commands, scheduler); plain Bot API HTTPS for channel posts |
| Config | `.env` + `PyYAML` |
| Storage | `sqlite3` (stdlib) |
| Tests | `pytest` |

**Telegram setup:** create a bot with @BotFather → token. Create a channel → add the bot as **administrator with "Post messages"**.
Channel ID: `@channelname` for public channels; for private ones post a message, then open
`https://api.telegram.org/bot<TOKEN>/getUpdates` (before starting the service) and read `channel_post.chat.id` (`-100…`).
Your own admin ID: message @userinfobot. Use the Bot API, not a user session (no phone login, no ban risk).

## 5. Deploying on your Ubuntu cloud server
```bash
# 1. copy the project to the server (from your machine)
scp -r ai-news-agent user@SERVER:~/
# 2. on the server
cd ~/ai-news-agent
sudo bash deploy/install.sh          # installs to /opt/ai-news-agent, creates user 'ainews', venv, systemd unit
sudo nano /opt/ai-news-agent/.env    # TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL_ID, TELEGRAM_ADMIN_IDS, TIMEZONE, DIGEST_TIME, PUBLISHERS=telegram
# 3. verify sources (fix/disable failing ones in /opt/ai-news-agent/config/sources.yaml)
sudo -u ainews env AINEWS_HOME=/opt/ai-news-agent /opt/ai-news-agent/.venv/bin/ainews check-sources
# 4. dry run: fetch and print a digest without posting
sudo -u ainews env AINEWS_HOME=/opt/ai-news-agent /opt/ai-news-agent/.venv/bin/ainews ingest
sudo -u ainews env AINEWS_HOME=/opt/ai-news-agent /opt/ai-news-agent/.venv/bin/ainews digest
# 5. go live
sudo systemctl enable --now ainews
journalctl -u ainews -f
```
In Telegram, send `/status` to your bot (as admin) and `/publish` once to confirm the channel post works.
Updating later: `git pull` / re-copy, `sudo bash deploy/install.sh` (keeps `.env` and `data/`), `sudo systemctl restart ainews`.

## 6. Security
- Secrets only in `.env` (mode 600, owned by the service user); never in code/logs; `.env` is git-ignored. Rotate a leaked token with @BotFather `/revoke`.
- Service runs as unprivileged `ainews` with `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, write access only to `data/` and `logs/`.
- Polling only: **no open ports**. Enable `ufw` with SSH only (`ufw allow OpenSSH && ufw enable`); use SSH keys, disable password login.
- Admin commands gated by numeric user ID. Per-user command cooldown (3 s).
- Untrusted content: all feed text is HTML-escaped before posting; only `<b>`, `<i>`, `<a>` we generate reach Telegram; LLM prompts treat article text as data; the HTML fetcher honours robots.txt.
- Outbound rate limits: ≥1 s per host, Telegram sends spaced 1.2 s, 429 handling.
- Keep dependencies updated (`pip install -U -r requirements.txt` in the venv, then restart); consider `unattended-upgrades` for the OS.

## 7. Extending
**New RSS/Atom source or region (no code):** append one line to `config/sources.yaml`
(`region: jp`, `kind: policy`, `weight`, `ai_filter: true` for general feeds), run `ainews check-sources`, restart.
New region codes also need adding to `REGION_CODES` (`tagging.py`) and optionally keywords/flag (`digest.py`).

**New source type (API):** subclass `Fetcher`, return `RawItem`s, register it in `fetchers/__init__.py`:
```python
class HackerNewsFetcher(Fetcher):
    def fetch(self, http, db):
        data = http.get("https://hn.algolia.com/api/v1/search_by_date?tags=story&query=AI&hitsPerPage=30").json()
        return [RawItem(self.source, h["title"], h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
                        datetime.fromisoformat(h["created_at"].replace("Z", "+00:00")), "")
                for h in data["hits"] if h["title"]]
FETCHERS["hn"] = HackerNewsFetcher       # then: {id: hn, type: hn, url: "https://hn.algolia.com", ...}
```
(also add `"hn"` to `VALID_TYPES` in `config.py`).

**New publisher:** subclass `Publisher` (`send(messages, chat_id=None)`), register in `publishers/__init__.py`, set `PUBLISHERS=telegram,slack`.
**New company / topic / keyword:** edit the dictionaries at the top of `tagging.py`.
**Per-region channels (Phase 2):** loop `publish_daily(pipeline, [TelegramPublisher(token, "@ai_news_cn")], region="cn")` in a second job.

## 8. Phased plan and timeline
| Phase | Duration | Deliverables | Exit criteria |
|---|---|---|---|
| **0 – Setup** | 0.5 day | BotFather bot, channel, server user, repo on server | `ainews check-sources` runs on the server |
| **1 – MVP** | 2–3 days (code is already here) | All components above, 15+ sources, daily digest, `/latest`, retry, alerts, systemd | 3 consecutive automatic daily digests, no duplicates |
| **2 – Hardening & quality** | 1 week | *Built:* breaking alerts, regional channels, HN source, backups, Dockerfile, LLM option, healthcheck ping. *Built 2026-12-12 (interactive bot & AI):* interactive bot (welcome by first name, inline buttons for region/company, plain-text replies with chat shorthand, short `/` menu, short help) · clearer digest (Top stories → Launches → Policy → Research → Industry, numbered linked headlines, story age) · switchable LLM provider (`LLM_PROVIDER=gemini|anthropic|openai|groq|ollama`, Gemini active) for summaries · LLM chat grounded in stored stories (source links, per-chat memory, any language, daily limits, keyword fallback) · channel footer pointing readers to the bot. *Also built 2026-12-12:* offline handling, `/ban`, saved limits, usage in `/status`, red-team run, 6 JP/KR/ME/CN/IN sources (29), More ▸ paging, weekly roundup, `/subscribe`, breaking alerts on, `/language` (Hindi, Telugu), mobile layout. *To do with real data:* tune weights/keywords after a week of output | ≥80% relevance in spot check; ≥25 sources (✅ 29) |
| **3 – Growth** | only if readers ask | More languages, topic subscriptions, embeddings clustering, non-English sources, LLM tagging, archive page, Postgres (weekly roundup, subscriptions, paging and translation already built) | Defined per feature |

## 9. Testing
`pip install -r requirements-dev.txt && pytest -q` (192 tests, ~6 s, no network: `tests/conftest.py` forces `LLM_PROVIDER=none` and `PUBLISHERS=console`) — covers bot buttons/greeting/plain text/paging/offline taps (`test_bot.py`), LLM providers (`test_llm.py`), LLM chat (`test_chat.py`), bans/limits/usage (`test_admin.py`), weekly roundup (`test_weekly.py`), subscriptions (`test_subscribe.py`), translation and script check (`test_translate.py`), URL canonicalisation, fuzzy dedupe, tagging/scoring, AI filter,
summary limits, message splitting, HTML escaping, YAML validity (≥10 enabled sources), full pipeline with a fake HTTP layer
(ingest → stale/non-AI dropped → near-duplicate merged → idempotent re-run → digest → publish → not re-posted),
failure logging + alert threshold, Hacker News parsing, breaking-alert threshold/cap/no-repeat, regional digests not consuming stories, backup rotation; plus (test_fixes.py) partial-delivery retry without duplicates, ETag only saved after a good parse, tagging false positives (Meta/meta, Act/act, Bill Gates), HTML `<time>` dates and first-fetch baselining. Network-dependent checks (live feeds, real Telegram) are done on the server with
`check-sources` and `/publish`.

## 10. Known limitations / honest notes
- Feed URLs were checked live on 2026-12-04 from a dev machine: 13/20 OK, 15/20 after fixing the microsoft-ai and arxiv URLs (12 of 17 enabled). venturebeat-ai,
  importai, synced, aim-india and euractiv-digital were blocked (403/429/timeouts) and may behave differently from the server;
  `check-sources` there decides. Feeds rot: re-run it regularly.
- Undated items (mostly HTML sources) seen on a source's **first** fetch are stored as already-seen (back-dated, never posted),
  so enabling a scraper doesn't flood the digest with its archive. Later undated items are stamped with the fetch time.
- Rule-based tagging misses nuance (sarcasm in tone, ambiguous names). It is a ranking aid, not ground truth.
- Some company feeds put image alt-text in the description (e.g. "Three angled card overlays…"), which then becomes the
  extractive summary. Fixed for Google with `text_from: content`; LLM summaries (`LLM_PROVIDER=…`) also avoid it.
- Single-process, single-instance design: do not run two bots with the same token (Telegram returns a conflict error).
- Sequential fetching is fine to ~50 sources; beyond that add a thread pool (per-host throttle is already thread-safe).
