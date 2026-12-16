# AI Varta: Complete Project Guide

This guide explains the whole project: what it does, how it is built, how data moves through it,
every command and "route", the database, the important code, every library, and **why each choice
was made over its alternatives**. Read it top to bottom once and you should be able to explain or
change any part of the system.

All numbers below were checked against the code on 2026-12-16 (branch `fix/cleanup-and-bugfixes`).

---

## Contents
1. [What the project is](#1-what-the-project-is)
2. [Numbers at a glance](#2-numbers-at-a-glance)
3. [Architecture](#3-architecture)
4. [File structure](#4-file-structure)
5. [Technologies and libraries](#5-technologies-and-libraries)
6. [The complete flow](#6-the-complete-flow)
7. ["Routes": every entry point](#7-routes-every-entry-point)
8. [Database design](#8-database-design)
9. [Important code, explained](#9-important-code-explained)
10. [The AI (LLM) layer](#10-the-ai-llm-layer)
11. [Configuration](#11-configuration)
12. [Security](#12-security)
13. [Reliability and error handling](#13-reliability-and-error-handling)
14. [Testing](#14-testing)
15. [Deployment](#15-deployment)
16. [Concepts covered](#16-concepts-covered)
17. [Design decisions: why this, and not that](#17-design-decisions-why-this-and-not-that)
18. [Limitations and future scope](#18-limitations-and-future-scope)
19. [Explaining the project in two minutes](#19-explaining-the-project-in-two-minutes)

---

## 1. What the project is

**AI Varta** ("varta" = news in Telugu/Hindi) is a Python agent that:

1. **Collects** AI news every hour from 27 sources: company blogs (OpenAI, Google, NVIDIA…), tech
   media (TechCrunch, The Verge…), regional media (India, China, Japan, Korea, Middle East) and
   government feeds (EU, UK).
2. **Cleans and de-duplicates** it: the same story from 5 outlets becomes one story (and gets a
   higher score, because wide coverage means it matters).
3. **Tags** each story (companies, regions, topics, tone) and gives it an **importance score**.
4. **Ranks** stories (score + freshness + source diversity) and **summarises** them.
5. **Publishes** a daily digest to a **Telegram channel**, plus optional breaking-news alerts, a
   weekly roundup, per-region channels and private daily subscriptions.
6. **Answers people** in a Telegram bot: commands (`/latest India`), buttons, and plain questions
   ("what did Google announce?") answered by an LLM **only from the stories it collected**, with
   source links, in English, Hindi or Telugu.

It runs as **one process**, stores everything in **one SQLite file**, opens **no network port**, and
works for **free** by default (the LLM is optional; without it summaries are extractive and the bot
uses keyword replies).

**Who uses it:** channel readers (passive, get the digest), bot users (active, ask and filter),
admins (check health, force fetch/publish, ban abusers).

---

## 2. Numbers at a glance

| Item | Count |
|---|---|
| Python source files (`src/ainews`) | 26 files, ~3,450 lines |
| Test files / test functions / test cases run | 9 files / 120 functions / **192 cases, all passing** (~1,700 lines) |
| News sources configured / enabled | 29 / 27 (25 RSS, 2 Atom, 1 HTML scraper, 1 Hacker News API) |
| Regions | 9 (`global us eu uk cn in jp kr me`) |
| Companies tracked | 22 |
| Topics tagged | 8 (policy, research, models, chips, funding, safety, agents, products) |
| Telegram commands | 16 (11 for users, 5 admin-only) |
| Button (callback) routes | 6 kinds |
| Other bot handlers | 1 plain-text handler, 2 middleware handlers, 1 error handler |
| CLI commands | 9 |
| Scheduled jobs | 3 recurring + 1 retry job |
| Database tables / indexes | 11 / 3 |
| LLM providers supported | 5 (Gemini, Anthropic, OpenAI, Groq, Ollama) + "none" |
| Languages for headlines | 3 (English, Hindi, Telugu) |
| Runtime dependencies | 10 packages |
| HTTP routes / open ports | **0** (there is no web server; see §7) |

---

## 3. Architecture

### 3.1 Style: a modular monolith

One deployable program (`ainews run`) made of small modules with clear jobs. Inside that one
process run two things:

- a **scheduled data pipeline** (fetch → clean → dedupe → tag → store → rank → summarise → publish), and
- an **event-driven Telegram bot** (reacts to messages and button taps).

Fetchers, publishers and LLM providers are **plugins** chosen from a registry, so adding a new source
type or delivery channel does not touch the rest of the code.

### 3.2 Topology

```
                         Internet (outbound HTTPS only)
   ┌─────────────────────────────────────────────────────────────────────────┐
   │  News sites (RSS/Atom/HTML)   Hacker News API   Telegram Bot API   LLM API│
   └────────▲───────────────────────────▲───────────────▲──────────▲─────────┘
            │ GET (throttled, ETag)      │               │ polling  │ POST
 ┌──────────┼────────────────────────────┼───────────────┼──────────┼────────────┐
 │  ainews run  (ONE Python process, asyncio event loop + worker threads)        │
 │          │                            │               │          │            │
 │  ┌───────┴────────────────────────────┴──┐    ┌───────┴───────┐  │            │
 │  │ fetchers/  rss · html · hn            │    │ bot.py        │  │            │
 │  │   via net.Http (throttle + retry)     │    │ python-       │  │            │
 │  └───────┬───────────────────────────────┘    │ telegram-bot  │  │            │
 │          ▼                                    │  commands     │  │            │
 │  pipeline.py  run_ingest()                    │  buttons      │  │            │
 │   normalize → ai_filter → dedupe → tagging    │  plain text ──┼──┤ chat.py    │
 │          │                                    │  JobQueue:    │  │            │
 │          ▼                                    │   ingest 1h   │  │            │
 │  ┌──────────────┐   prepare_digest()          │   digest 1/day│  │            │
 │  │ db.py SQLite │◄── rank → diversify ──────► │   weekly 1/wk │  │            │
 │  │ data/ainews  │    summarizer.py ───────────┼───────────────┼──┘            │
 │  │ .db (WAL)    │    translate.py             │               │               │
 │  └──────────────┘    digest.py (HTML format)  └───────┬───────┘               │
 │                              │                        │                        │
 │                              ▼                        │                        │
 │                      publishers/ telegram · console ──┘                        │
 └───────────────────────────────────────────────────────────────────────────────┘
        No inbound connections. No open port. No web server.
```

### 3.3 Layers (who depends on whom)

```
 Entry points      __main__.py (CLI)            bot.py (Telegram + scheduler)
                          │                           │
 Orchestration     pipeline.py · weekly.py · chat.py · translate.py
                          │
 Domain logic      normalize.py · dedupe.py · tagging.py · summarizer.py · digest.py
                          │
 Adapters (I/O)    fetchers/* · publishers/* · net.py · db.py
                          │
 Foundation        config.py · models.py · logging_setup.py
```

Lower layers never import upper ones. `digest.py` only formats text, `tagging.py` only reads text,
`db.py` only stores; so each can be tested alone.

### 3.4 Why a monolith and not microservices?

| Option | Verdict |
|---|---|
| **Modular monolith (chosen)** | One process, one file DB, one log, one `systemctl restart`. Right size for one server and a few thousand users. |
| Microservices (fetcher service, bot service, queue) | Needs a message broker, service discovery, several deployments. Solves scale problems this project does not have. |
| Serverless (cron-triggered cloud functions) | No long-lived process, so no long-polling bot; you would need webhooks plus a hosted DB. More moving parts and vendor lock-in. |

The modules are already split like services (fetchers, pipeline, publishers), so the code could be
broken apart later if it ever needed to be.

---

## 4. File structure

```
ai-varta/
├── README.md                      Repository landing page (status, quick start)
└── ai-news-agent/                 The project
    ├── pyproject.toml             Package metadata; defines the `ainews` command; pytest settings
    ├── requirements.txt           10 runtime dependencies
    ├── requirements-dev.txt       + pytest
    ├── .env.example               Every setting, documented (copy to .env)
    ├── .env                       Real secrets (git-ignored, chmod 600)
    ├── .gitignore / .dockerignore Keep secrets, DB, logs, venv out of git and images
    ├── Dockerfile                 python:3.12-slim image, non-root user 10001
    ├── docker-compose.yml         One service, mounts data/ logs/ config/ (read-only)
    │
    ├── config/
    │   └── sources.yaml           THE source registry: one line per news source
    │
    ├── deploy/
    │   ├── install.sh             Ubuntu installer: user, venv, /opt copy, systemd unit
    │   └── ainews.service         Hardened systemd unit
    │
    ├── data/                      SQLite DB (ainews.db) + backups/ (git-ignored)
    ├── logs/                      ainews.log, rotated (git-ignored)
    │
    ├── docs/
    │   ├── PROJECT_GUIDE.md       This file
    │   ├── ARCHITECTURE.md        Design, data flow, code map
    │   ├── SETUP_GUIDE.md         Setup, Telegram, deployment, troubleshooting
    │   ├── PROJECT_STATE.md       Roadmap, measured results, session log, future scope
    │   ├── LEARNING_LOG.md        Concepts and lessons learned from real bugs
    │   ├── implementation.md      Original implementation plan, security, extension
    │   ├── scope.md               Requirements and success criteria
    │   └── AGENTS.md              Rules for AI coding agents working on the repo
    │
    ├── src/ainews/                The Python package (src layout)
    │   ├── __init__.py       1    Version
    │   ├── __main__.py     143    CLI: 9 sub-commands (argparse)
    │   ├── config.py       177    Settings from .env; loads + validates sources.yaml
    │   ├── models.py        75    RawItem and Article dataclasses
    │   ├── logging_setup.py 27    Console + rotating file logs; hides the bot token
    │   ├── net.py           67    Polite HTTP client: per-host throttle, retries, 304
    │   ├── normalize.py     48    Clean HTML, canonical URL, SHA-1 hash, normalised title
    │   ├── dedupe.py        18    Fuzzy headline matching (rapidfuzz)
    │   ├── tagging.py      150    Regex tagging: companies, regions, topics, tone, score
    │   ├── db.py           394    SQLite schema + every query (11 tables)
    │   ├── pipeline.py     282    Ingest, ranking, digest preparation, publish_daily, breaking alerts
    │   ├── summarizer.py   212    Extractive summary + 5 LLM providers with fallback
    │   ├── chat.py         157    LLM chat grounded on stored stories, with citations
    │   ├── translate.py     97    Hindi/Telugu translation with script check + cache
    │   ├── digest.py       176    Telegram-HTML formatting, sections, message splitting
    │   ├── weekly.py       122    Weekly roundup + schedule parsing
    │   ├── bot.py          923    Telegram bot: commands, buttons, text, middleware, jobs
    │   ├── fetchers/
    │   │   ├── __init__.py  22    Registry: type name → fetcher class
    │   │   ├── base.py      19    Abstract Fetcher
    │   │   ├── rss.py       59    RSS/Atom with conditional GET
    │   │   ├── htmllist.py 125    Scraper for sites without a feed (robots.txt aware)
    │   │   └── hn.py        30    Hacker News via Algolia API
    │   └── publishers/
    │       ├── __init__.py  29    Registry: build_publishers, build_region_publishers
    │       ├── base.py      15    Abstract Publisher + PublishError
    │       ├── telegram.py  73    Bot API sendMessage, spacing, retries, 429 handling
    │       └── console.py   12    Prints to the terminal (local testing)
    │
    └── tests/                     192 test cases, no network needed
        ├── conftest.py            Forces LLM off + console publisher for every test
        ├── test_core.py           URL, dedupe, tagging, end-to-end pipeline, backup
        ├── test_fixes.py          Regression tests for every real bug found
        ├── test_bot.py            Buttons, callbacks, text understanding, pages
        ├── test_chat.py           Grounded chat, citations, limits, deadlines
        ├── test_llm.py            Provider request shapes, retries, fallbacks
        ├── test_translate.py      Translation cache, bad output, script check
        ├── test_weekly.py         Schedule parsing, roundup, sanitising
        ├── test_subscribe.py      Subscriptions, blocked users, bans
        └── test_admin.py          Limits saved across restarts, usage, bans
```

**Why the `src/` layout?** With code under `src/`, tests import the *installed* package, not a
folder that happens to be in the current directory. That catches packaging mistakes early. The
alternative (package at repo root) is simpler but can hide missing files.

---

## 5. Technologies and libraries

### 5.1 Platform

| Technology | Role | Why it | Alternatives |
|---|---|---|---|
| **Python 3.11+** (3.12 in use) | Language | Best ecosystem for feeds, scraping, text and LLM APIs; `zoneinfo`, `X \| None` types, `asyncio.to_thread` built in | Node.js (good for bots, weaker text tooling), Go (fast, but more code for parsing) |
| **Telegram Bot API** | Delivery + user interface | Free, official, channels with unlimited subscribers, buttons, HTML formatting, no app-store approval | WhatsApp Business API (paid, approval, templates), Discord (gaming audience), email (no interactivity), a web app (needs hosting + an open port) |
| **SQLite** (stdlib `sqlite3`) | Storage | Zero setup, one file, transactional, fast for this size, built into Python, easy backup | PostgreSQL (needs a server; worth it only with many writers / thousands of users), MongoDB (no need for schemaless data), Redis (not a primary store) |
| **systemd** / **Docker** | Process management | systemd restarts on failure, logs to journald, sandboxing; Docker for portable installs | PM2, supervisord, Kubernetes (overkill) |

### 5.2 Runtime libraries (`requirements.txt`)

| Library | Version in use | Used in | What for | Why this one | Alternatives |
|---|---|---|---|---|---|
| **python-telegram-bot[job-queue]** | 22.8 | `bot.py` | Bot framework: handlers, long polling, inline keyboards; `[job-queue]` adds a scheduler (APScheduler 3.11) | Mature, well documented, async; **built-in JobQueue** means no separate cron or worker | aiogram (async, but no built-in scheduler), Telethon/Pyrogram (MTProto client libs, aimed at user accounts), raw HTTP (re-implementing polling, retries, parsing) |
| **httpx** | 0.28 | `net.py`, `summarizer.py`, `publishers/telegram.py`, `pipeline.py` | All outbound HTTP | Timeouts by default, redirects, connection pooling, sync *and* async APIs, and **pluggable transports** so tests can fake the network | requests (no async, no transport injection), aiohttp (async only) |
| **feedparser** | 6.0 | `fetchers/rss.py` | Parse RSS 0.9x/1.0/2.0 and Atom | Handles broken real-world feeds, many date formats, encodings | Hand-written XML parsing with lxml (fragile), `fastfeedparser` |
| **beautifulsoup4** | 4.15 | `normalize.py`, `fetchers/htmllist.py` | Strip HTML from feed text; find links/headings/`<time>` on listing pages | Forgiving with messy HTML, CSS selectors via `select()` | selectolax (faster, less forgiving), Scrapy (a whole crawling framework), Playwright (real browser, heavy) |
| **lxml** | 6.2 | parser behind BeautifulSoup | Fast HTML parsing backend | Much faster than Python's `html.parser` | `html.parser` (slower), html5lib (slowest, most exact) |
| **PyYAML** | 6.0 | `config.py` | Read `sources.yaml` (`yaml.safe_load`) | Readable, comments allowed, one-line entries | JSON (no comments), TOML (clumsier for lists of objects) |
| **python-dotenv** | 1.2 | `config.py` | Load `.env` into environment variables | Tiny, standard 12-factor pattern | pydantic-settings (typed validation, heavier), plain `export` |
| **rapidfuzz** | 3.14 | `dedupe.py` | Fuzzy headline similarity (`token_sort_ratio`) | C++ speed, MIT licence, same API as fuzzywuzzy | fuzzywuzzy (slow, GPL), `difflib` (slow, no token sorting), embeddings (better meaning, needs a model), MinHash/SimHash (for millions of docs) |
| **tenacity** | 9.2 | `net.py`, `summarizer.py`, `publishers/telegram.py` | Retry with exponential backoff + jitter | Declarative decorator, retry only chosen exceptions | `backoff` library, hand-written loops |
| **anthropic** | 1.17 | `summarizer.py` (only if `LLM_PROVIDER=anthropic`) | Official Claude SDK (Messages API) | Official, typed, built-in retries; imported lazily so other providers don't need it | Raw HTTP to the Messages API |

### 5.3 Standard library used heavily

`sqlite3` (DB) · `asyncio` (event loop, `to_thread`, `wait_for`) · `threading` (locks) ·
`dataclasses` (models, settings) · `zoneinfo` (time zones) · `argparse` (CLI) · `logging` +
`RotatingFileHandler` · `urllib.parse` (URL canonicalisation) · `urllib.robotparser` (robots.txt) ·
`hashlib` (SHA-1) · `re` (tagging, parsing) · `html` (escaping) · `json` · `abc` (plugin base
classes) · `collections.deque` (chat history).

### 5.4 Development tools
- **pytest 9** (tests, `monkeypatch`, `tmp_path`, `parametrize`). Alternative: `unittest` (more boilerplate).
- **setuptools** via `pyproject.toml` (packaging; `pip install -e .` creates the `ainews` command).

### 5.5 What is deliberately *not* used, and why
| Not used | Why |
|---|---|
| ORM (SQLAlchemy) | 11 simple tables and hand-written SQL are easier to read; no migrations framework needed yet |
| Web framework (FastAPI/Flask) | No web UI, and long polling needs no webhook endpoint |
| Celery / Redis queue | JobQueue inside the bot process is enough for 3 jobs |
| LangChain / LiteLLM | One small function covers 5 providers (§10); fewer dependencies, full control |
| Vector DB / embeddings | Retrieval for chat is "latest ranked stories + filter", done with SQL |
| pydantic | Frozen dataclasses + explicit validation in `load_sources` are enough |

---

## 6. The complete flow

### 6.1 Startup: `ainews run`

```
ainews run
  └─ __main__.main()
       ├─ load_settings()            read .env  → frozen Settings dataclass
       ├─ setup_logging()            stdout + logs/ainews.log (rotating); silence httpx/telegram loggers
       ├─ load_sources()             read + validate config/sources.yaml → list[SourceConfig]
       ├─ Database(db_path)          open SQLite, WAL mode, create tables, tiny migration
       ├─ Http(user_agent, 1.0 s)    shared polite HTTP client
       ├─ Pipeline(settings, db, sources, http)   (+ Summarizer, validated LLM config)
       └─ run_bot(AppContext(... publishers, region_publishers))
            └─ build_application()
                 ├─ register 16 CommandHandlers
                 ├─ register middleware: block_banned (group -2), note_if_late (group -1)
                 ├─ register CallbackQueryHandler(on_button), MessageHandler(on_text), on_error
                 ├─ JobQueue: ingest every 60 min (first run delayed, see below)
                 ├─ JobQueue: digest daily at DIGEST_TIME in TIMEZONE
                 └─ JobQueue: weekly roundup (e.g. Sunday 18:00) unless "off"
            └─ app.run_polling(drop_pending_updates=False)
                 └─ _post_init(): learn @username, set the "/" menu (6 commands), set descriptions
```

**First fetch delay:** `first_ingest_delay()` waits until a full interval has passed since the last
fetch stored in `fetch_log`. Several restarts in a row once got the bot rate-limited by news sites;
now a restart does not re-fetch every site immediately.

**`drop_pending_updates=False`:** messages sent while the bot was down (Telegram keeps them 24 h) are
answered on restart, with one "sorry, I was offline" note per chat.

### 6.2 Ingest: from websites to the database (every hour)

`Pipeline.run_ingest()` runs in a worker thread (`asyncio.to_thread`) so the bot keeps answering.

```
for each enabled source:
  1. FETCH       get_fetcher(source).fetch(http, db)       → list[RawItem]
                 failure → log_fetch(ok=False); after N failures in a row → admin alert; next source
  for each item:
  2. DATE        undated item on the source's FIRST fetch → "baseline" (stored as old, never posted)
                 otherwise: no date → now; future date → clamp to now; older than 72 h → skip
  3. AI FILTER   source.ai_filter and no AI keyword in title+text → skip
  4. EXACT DUP   canonical_url → SHA-1 → already in articles or dup_urls? → skip
  5. FUZZY DUP   rapidfuzz vs headlines of the last 72 h ≥ 82 → bump_dup(original) (+0.6 score), skip
  6. TAG         tag_article() → regions, companies, topics, tone, score
  7. STORE       insert_article(); add headline to the in-memory "recent" dict
  log_fetch(ok=True, new_items)
after all sources: ping HEALTHCHECK_URL (if set and at least one source worked)
```

Then `ingest_job` sends admin alerts and runs **breaking alerts** (§6.5).

**Why "baseline"?** An HTML page with no dates lists the site's whole back catalogue. Without this
rule, the first fetch would post 20 old articles as "new". They are stored (so their URLs are known)
but with an old timestamp, so they never reach a digest.

### 6.3 Ranking and preparing a digest

`Pipeline.prepare_digest(region, company, unposted_only, limit, lookback_hours, for_channel, page, lang)`
is shared by the channel digest, `/latest`, subscriptions and the "More stories" button.

```
1. candidates()      SQL: stories published in the lookback window, optional region/company filter,
                     optional "not yet posted", best score first, max 400
2. rank_articles()   rank = score × 0.5 ^ (age_hours / 48)        (half-life: 48 h)
3. select_diverse()  best rank first, max 3 per source, take n      (page k skips pages 0..k-1)
4. summarise         stored summary, else Summarizer (LLM if configured, else extractive);
                     only LLM summaries are saved
5. translate         if the chat's language isn't English (cached per story + language)
6. format            digest.build_digest_parts(): header, 🔥 Top stories (if ≥6), then sections
                     Launches → Policy → Research → Industry; split into ≤3,800-char messages,
                     remembering which article ids each message carries
```

| Caller | Lookback | Size | Unposted only | Footer |
|---|---|---|---|---|
| Channel daily digest | 30 h | 12 | yes | "Ask @bot" |
| `/latest` and buttons | 72 h | 8 per page, up to 5 pages (40) | no | private |
| Subscription | 24 h | 8 | no | private |
| Weekly roundup (own code) | 7 days, half-life 7 days | 10 | no | "Ask @bot" |

### 6.4 Publishing the daily digest (once a day)

`digest_job` (in `bot.py`):

```
1. for each REGION_CHANNELS entry: publish_daily(region, mark=False)    ← don't use up stories
2. publish_daily(main publishers)                                       ← marks stories posted
3. prune data older than 90 days; SQLite backup to data/backups/ (keep 7)
4. first attempt only: send_subscriptions()  (private digests, 0.1 s apart)
5. delivery failed? retry in 15 min (max 3 retries), then alert admins
```

`publish_daily()` sends **message by message**, and marks a message's stories as posted **as soon as
that message is delivered**. If Telegram fails after message 1 of 3, the retry sends only the
stories of messages 2 and 3. A publisher that fails is dropped for the rest of that run so it cannot
block the others.

### 6.5 Breaking-news alerts (after each ingest, opt-in)

Enabled when `BREAKING_THRESHOLD > 0` (default in `.env.example`: 4.2, measured to give about 3 a
week). Picks unposted stories from the **last 6 h** with `score ≥ threshold`, at most
`BREAKING_MAX_PER_DAY` per rolling 24 h, posts "🚨 Breaking news", and marks them both
`breaking_ts` and `posted_ts` so the daily digest does not repeat them.

### 6.6 Weekly roundup (e.g. Sunday 18:00)

`weekly.build_weekly()` takes the top 10 of the last 7 days (half-life one week, so Monday's big
story still counts). With an LLM it adds an ≤80-word overview that may only refer to stories as
`[n]`; invalid numbers, URLs and markdown are removed. Fewer than 3 stories → skipped. It does
**not** mark stories posted (weekly and daily are independent).

### 6.7 Private subscriptions

`/subscribe [region] [company]` saves a row in `subscriptions` (private chats only). At digest time,
each subscriber gets the top 8 of the last 24 h with their filter and language. If Telegram answers
`Forbidden` (user blocked the bot), they are unsubscribed automatically. Banned users are skipped.

### 6.8 A user interacting with the bot

Every update passes two middleware handlers first:

```
update ─► block_banned  (group -2)  banned and not admin? → stop silently
       ─► note_if_late  (group -1)  private message > 90 s old? → one apology per chat
       ─► normal handlers (group 0): CommandHandler / CallbackQueryHandler / MessageHandler
       ─► on_error: log type only
```

**`/latest OpenAI`:** cooldown check (3 s per user) → parse args over saved prefs →
`prepare_digest(limit 8, 72 h)` in a thread → if a saved filter finds nothing, widen it (region only,
then company only, then everything) and say so → send messages; the last one carries the buttons
`More stories ▸ · 🌍 Region · 🏢 Company · 🔄 Refresh`.

**Plain text in a private chat (`on_text`):**

```
text ─► understand_text()  keyword intent: latest(region, company) / greet / thanks / help / unknown
     │
     ├─ LLM available AND not small talk AND not help?
     │     ├─ cooldown → quota (30/user, 300/total per day, stored in DB)
     │     │     └─ limit reached → tell user once per day, then keyword reply
     │     ├─ "typing…" → chat.answer() in a thread, hard deadline 45 s
     │     │     └─ success → send grounded answer with "📰 Read more" links
     │     └─ any failure / timeout → keyword reply
     └─ otherwise → keyword reply (greeting with buttons, help, /latest-style digest, or "didn't catch that")
```

The bot **always answers something**: LLM failures degrade to the keyword bot.

### 6.9 Translation (`/language`)

User picks English / हिन्दी / తెలుగు (saved in `chat_lang`). When a page of stories is prepared in
Hindi or Telugu: cached translations are read; missing ones are sent to the LLM **in one call** as
JSON; the reply is parsed, each item is checked to be in the right Unicode script (≥97 % of non-Latin
letters), good ones are cached, bad ones stay English and are retried next time. URLs, sources and
ids always come from the database, never from the model. The channel stays English.

---

## 7. "Routes": every entry point

This project has **no HTTP routes**: there is no web server and no webhook. It talks to Telegram by
**long polling** (it asks Telegram for new updates), so nothing listens on a port. The equivalent of
"routes" are the Telegram commands, button callbacks, text handler, CLI commands and scheduled jobs.

### 7.1 Telegram commands (16)

| Command | Who | Handler | What it does |
|---|---|---|---|
| `/start` | all | `cmd_start` | Greeting by first name + 3 buttons |
| `/help` | all | `cmd_help` | How to use (admins also see admin commands) |
| `/latest [region] [company]` | all | `cmd_latest` | Top 8 stories now, with buttons and paging |
| `/region [code\|all]` | all | `cmd_region` | Save default region; alone → button picker |
| `/company [name\|all]` | all | `cmd_company` | Save default company; alone → button picker |
| `/subscribe [region] [company]` | all (private) | `cmd_subscribe` | Daily private digest |
| `/unsubscribe` | all | `cmd_unsubscribe` | Stop it |
| `/language` | all | `cmd_language` | English / Hindi / Telugu picker |
| `/regions` | all | `cmd_regions` | List region codes |
| `/companies` | all | `cmd_companies` | List the 22 companies |
| `/sources` | all | `cmd_sources` | List enabled sources |
| `/status` | admin | `cmd_status` | DB counts, today's AI calls/tokens, top chat users (ids only), last fetch per source |
| `/ingest` | admin | `cmd_ingest` | Fetch all sources now |
| `/publish` | admin | `cmd_publish` | Publish the digest now |
| `/ban [id]` | admin | `cmd_ban` | Ban a user (alone: list banned) |
| `/unban <id>` | admin | `cmd_unban` | Unban |

Six of them are in the `/` menu (`set_my_commands`): latest, region, company, subscribe, language, help.
Admin commands silently do nothing for non-admins (they don't even reveal they exist).

### 7.2 Button (callback) routes (6)

Telegram returns the button's `callback_data` string (max 64 bytes). `parse_callback()` validates it
like user input, because a modified client can send anything. `*` means "no filter".

| Data format | Meaning |
|---|---|
| `l:<region>:<company>` | Show `/latest` with this filter (one-off) |
| `n:<page>:<region>:<company>` | Next page ("More stories ▸"), page 1–4 |
| `m:<r\|c\|b>:<region>:<company>` | Swap the keyboard in place: region picker, company picker, back |
| `p:r:<region>` | Save default region |
| `p:c:<company>` | Save default company |
| `g:<lang>` | Save language |

Anything else → "This button has expired."

### 7.3 Other handlers
- `MessageHandler(TEXT & ~COMMAND & PRIVATE, on_text)`: plain text, private chats only (in a group the bot would answer everyone).
- `TypeHandler(Update, block_banned)` group −2 and `TypeHandler(Update, note_if_late)` group −1: middleware.
- `add_error_handler(on_error)`.

### 7.4 CLI commands (9): `ainews <command>`

| Command | What it does |
|---|---|
| `run` | Production: bot + scheduler (what systemd/Docker run) |
| `ingest` | Fetch all sources once; prints `new= dups= ok= failed=` |
| `digest [--region] [--company] [--unposted] [--post]` | Print a digest, or publish it with `--post` |
| `weekly [--post]` | Print or publish the weekly roundup |
| `check-sources [--all]` | Test each feed (uses an in-memory DB so real ETags aren't touched); exit code 1 if any fail |
| `check-llm` | Compare free vs LLM summary on one stored story; saves nothing |
| `stats` | Article counts + last result per source |
| `backup` | Consistent DB copy to `data/backups/` |
| `prune` | Delete data older than 90 days |

### 7.5 Scheduled jobs (python-telegram-bot JobQueue)

| Job | When | Does |
|---|---|---|
| `ingest` | every `INGEST_INTERVAL_MIN` (60) | `run_ingest` → admin alerts → breaking alerts |
| `digest` | daily at `DIGEST_TIME` in `TIMEZONE` | regional digests → main digest → prune + backup → subscriptions |
| `digest-retry` | 15 min after a failed digest (max 3) | same as digest, without re-sending subscriptions |
| `weekly` | `WEEKLY_ROUNDUP` (e.g. `sun 18:00`) | weekly roundup; alert admins on failure |

---

## 8. Database design

One SQLite file (`data/ainews.db`) in **WAL mode**. 11 tables:

| Table | Key | Purpose |
|---|---|---|
| `articles` | `id`, unique `url_hash` | Every stored story: url, title, normalised title, source, kind, region, `regions`/`companies`/`topics` (JSON text), tone, text, summary, score, dup_count, published/created/posted/breaking timestamps |
| `dup_urls` | `url_hash` | URLs of duplicate copies already counted, so the same copy is not counted again every hour |
| `source_state` | `source_id` | ETag / Last-Modified per feed (conditional GET) |
| `fetch_log` | `id` | Every fetch: ok, new items, error. Drives `/status`, failure alerts, restart delay |
| `prefs` | `chat_id` | Saved default region/company per chat |
| `subscriptions` | `chat_id` | Daily private digest subscribers + their filter |
| `chat_lang` | `chat_id` | Language choice (row absent = English) |
| `translations` | `(article_id, lang)` | Translation cache |
| `chat_usage` | `(day, user_id)` | AI answers per user per day (limits survive restarts; old days deleted) |
| `llm_usage` | `(day, kind)` | Calls, failures, input/output tokens per kind (summary, chat, translate, weekly) |
| `banned` | `user_id` | Banned users |

Indexes: `articles(published_ts)`, `articles(posted_ts)`, `fetch_log(source_id, id)`.

**Design notes**
- **Timestamps are Unix floats** (`time.time()`): easy to compare and do maths on; converted to the
  user's time zone only for display.
- **Lists stored as JSON text** and filtered with `regions LIKE '%"cn"%'`. Simple and fine for
  thousands of rows. Alternative: a join table `article_regions(article_id, region)`, which is the
  "proper" normalised form and indexable; worth it only at much larger sizes.
- **Upserts** (`INSERT … ON CONFLICT DO UPDATE`) keep writes to one statement.
- **Lightweight migration:** on start, if `articles` has no `breaking_ts` column, it is added. A
  migration tool (Alembic) would be overkill for one column.
- **Retention:** `prune(90)` after each digest deletes old articles, logs, usage, dup URLs and
  orphaned translations.
- **Backups:** `sqlite3.Connection.backup()` makes a consistent copy of a live DB (copying the file
  while it is being written can produce a corrupt copy). Last 7 kept.

---

## 9. Important code, explained

### 9.1 Canonical URL + hash: exact de-duplication (`normalize.py`)

```python
_TRACKING = {"fbclid", "gclid", "ref", "ref_src", "mc_cid", "mc_eid", "cmpid", "ncid", "source"}

def canonical_url(url: str) -> str:
    p = urlsplit(url.strip())
    host = p.netloc.lower().removeprefix("www.")
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if k.lower() not in _TRACKING and not k.lower().startswith("utm_")]
    path = p.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))   # no #fragment

def url_hash(canonical: str) -> str:
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()
```
`http://www.site.com/a/?utm_source=x#top` and `https://site.com/a` become the same key. SHA-1 is
used as a fixed-length ID, not for security, so its cryptographic weakness doesn't matter here.

### 9.2 Fuzzy de-duplication (`dedupe.py`)

```python
def find_near_duplicate(title_normalised, recent: dict[int, str], threshold=82) -> int | None:
    if len(title_normalised) < 15 or not recent:
        return None
    hit = process.extractOne(title_normalised, recent,
                             scorer=fuzz.token_sort_ratio, score_cutoff=threshold)
    return int(hit[2]) if hit else None
```
`token_sort_ratio` sorts the words before comparing, so word order doesn't matter, but extra words
still lower the score. `token_set_ratio` was rejected: it treats "OpenAI launches GPT-6" and "OpenAI
launches GPT-6 mini for phones" as identical. Titles shorter than 15 characters are skipped
(too little signal).

### 9.3 Duplicates as a signal, counted once (`db.bump_dup`)

```python
cur = conn.execute("INSERT OR IGNORE INTO dup_urls(url_hash, article_id, ts) VALUES(?,?,?)", ...)
if cur.rowcount == 0:      # this copy was already counted on an earlier poll
    return
conn.execute("""UPDATE articles SET dup_count=dup_count+1,
                score=score+CASE WHEN dup_count<? THEN ? ELSE 0 END WHERE id=?""",
             (max_dups, bonus, article_id))      # +0.6, at most 5 times
```
A real bug taught this: without `dup_urls`, the same duplicate was counted every hour and inflated
the score. Any counter fed by polling needs this **idempotency**.

### 9.4 Importance score (`tagging.tag_article`)

```
score = 2.0 × source.weight                 (credibility 0.5–2.0)
      + KIND_BONUS                          (policy +1.0, company +0.5)
      + headline boosts                     (launch/unveil +1.0, "billion" +1.5, law/ban/lawsuit +1.0,
                                             open-source +0.5, record/first +0.5, outage/leak +0.5,
                                             "how to / best / top 10 / review" −1.0)
      + min(1.0, 0.35 × number_of_companies)
      (+0.6 per duplicate later, max 5)
```
Every point is visible and tunable; you can explain exactly why a story ranked where it did.
Regex details that fixed real false positives:
`(?-i:\bMeta\b)` (case-sensitive: the company, not "meta-analysis"), `bill(?! gates)`
(negative lookahead), `\bllama\b(?![.\-_]cpp)` (llama.cpp is not Meta). A topic counts only if it is
in the headline or appears twice in the text, to avoid hashtags from one passing word.

### 9.5 Time decay and diversity (`pipeline.py`)

```python
def rank_articles(articles, now_ts, half_life_h=48.0):
    for a in articles:
        age_h = max(0.0, (now_ts - a.published_ts) / 3600)
        a.rank = a.score * 0.5 ** (age_h / half_life_h)

def select_diverse(articles, n, per_source_cap):
    chosen, counts = [], {}
    for a in sorted(articles, key=lambda x: x.rank, reverse=True):
        if counts.get(a.source_id, 0) >= per_source_cap:
            continue
        counts[a.source_id] = counts.get(a.source_id, 0) + 1
        chosen.append(a)
        if len(chosen) >= n:
            break
    return chosen
```
A score-6 story from 48 h ago (rank 3) ties a score-3 story from now. The cap stops one busy blog
from filling the digest. Paging repeats `select_diverse` on what earlier pages didn't show, so pages
never repeat a story.

### 9.6 Conditional GET done safely (`fetchers/rss.py`)

```python
etag, modified = db.get_source_state(src.id)
headers = {"If-None-Match": etag, "If-Modified-Since": modified}   # when known
resp = http.get(src.url, headers=headers)
if resp.status_code == 304:
    return []                                  # nothing changed, no body downloaded
parsed = feedparser.parse(resp.content)
if parsed.bozo and not parsed.entries:
    raise ValueError(...)
db.set_source_state(src.id, resp.headers.get("etag"), resp.headers.get("last-modified"))  # AFTER parsing
```
Saving the ETag **after** a successful parse matters: saving it first meant a broken response was
remembered as "seen", the next poll got 304, and those stories were lost forever.

### 9.7 Polite HTTP (`net.py`)

```python
def _throttle(self, url):                       # ≥ 1 s between requests to the same host
    host = urlsplit(url).netloc
    with self._lock:
        wait = self._last.get(host, 0.0) + self.min_interval - time.monotonic()
        if wait > 0: time.sleep(wait)
        self._last[host] = time.monotonic()

@retry(stop=stop_after_attempt(3), wait=wait_exponential_jitter(max=15),
       retry=retry_if_exception_type((httpx.TransportError, RetryableHTTP)), reraise=True)
def _do():
    r = self.client.get(url, headers=headers)
    if r.status_code in (429, 500, 502, 503, 504): raise RetryableHTTP(...)   # worth retrying
    if r.status_code == 304: return r
    r.raise_for_status()                                                     # 403/404: don't retry
```
Retry only errors that can fix themselves. **Jitter** (randomness in the wait) stops many clients
retrying at the same moment. `time.monotonic()` is used for intervals because the wall clock can jump.

### 9.8 Idempotent delivery (`pipeline.publish_daily`)

```python
for text, ids in zip(d.messages, d.message_ids):
    sent = False
    for pub in list(live):
        try:
            pub.send([text]); sent = True
        except Exception as exc:
            log.error(...); live.remove(pub)     # a broken publisher is skipped from now on
    if not sent:
        all_ok = False; break
    delivered_ids.extend(ids)
    if mark and ids:
        pipeline.db.mark_posted(ids)             # progress recorded per message
```
Principle: **record progress at the smallest unit that can succeed on its own.**

### 9.9 Safe Telegram HTML (`digest.py`)

Telegram rejects the **whole** message if the HTML is broken. So: every title, summary and URL goes
through `html.escape`; messages are packed to ≤3,800 characters (limit 4,096); a single oversize
block loses its tags instead of being cut mid-tag (`_fit`); `split_parts` tracks which article ids
each message carries (needed for §9.8). Headlines are plain links, not bold, because Telegram for
Android measured wide bold lines too narrow and text spilled outside the message card.

### 9.10 Grounded chat with citations we control (`chat.py`)

1. **Retrieve** up to 25 stories from the last 72 h: first ones already cited in this conversation
   (so "which one was cheaper?" still works), then ones matching a company/region in the message,
   then the top-ranked.
2. **Prompt**: system rules + `<stories>` block where each story is `[id] title | source, region, age`
   + summary, then the user's message. The last 3 turns of history are included (kept in RAM only).
3. **Render** (`render_reply`): strip markdown, **delete any URL the model wrote**, collect the `[id]`
   references, drop unknown ids, escape everything, and append "📰 Read more" links built from **our
   stored URLs**.

```python
raw = re.sub(r"(https?://|www\.)\S+", "", raw)   # only OUR links reach the user
for m in _REF.finditer(raw):                      # [1203] or [1203, 1187]
    for aid in (int(x) for x in re.split(r"\s*,\s*", m.group(1))):
        if aid in stories and aid not in order:
            order.append(aid)
```
The model **cannot invent a link**, because links are never taken from its text. This is a simple
form of **RAG** (retrieval-augmented generation) where retrieval is a SQL query plus ranking rather
than a vector search.

### 9.11 Validating machine output nobody on the team can read (`translate.right_script`)

```python
SCRIPTS = {"hi": (0x0900, 0x097F), "te": (0x0C00, 0x0C7F)}   # Devanagari, Telugu Unicode blocks
letters = [ch for ch in text if ch.isalpha() and ord(ch) > 0x024F]   # ignore Latin brand names
inside  = sum(1 for ch in letters if lo <= ord(ch) <= hi)
return inside >= 0.97 * len(letters) and marks_present
```
A live test returned "Telugu" mixed with Tamil, Kannada and Bengali letters. This check rejects such
output and **never caches it**.

### 9.12 Never block the event loop (`bot.py`)

```python
d = await asyncio.to_thread(c.pipeline.prepare_digest, region=region, ...)
reply = await asyncio.wait_for(asyncio.to_thread(chat.answer, chat_id, text, region, company),
                               timeout=CHAT_DEADLINE_S)   # 45 s hard deadline
```
HTTP, SQLite and LLM calls are blocking. Running them in threads keeps the bot answering other users
during an hourly ingest. `wait_for` caps how long a user waits even if the HTTP client hangs (one
real call hung for 8 minutes).

### 9.13 Thread-safe SQLite (`db.py`)

```python
self._conn = sqlite3.connect(path, check_same_thread=False)
self._lock = threading.RLock()
self._conn.execute("PRAGMA journal_mode=WAL")
...
with self._lock, self._conn:      # lock + transaction (commit or rollback)
    self._conn.execute(...)
```
One shared connection, guarded by a re-entrant lock, used from many `to_thread` workers. WAL lets
reads continue while a write happens.

### 9.14 Keeping the bot token out of logs (`logging_setup.py`)

The Bot API URL contains the token (`/bot<TOKEN>/sendMessage`) and httpx logs full URLs at INFO. So
`httpx`, `httpcore`, `telegram` and `apscheduler` loggers are set to WARNING, and publisher errors
never include the URL. Errors are logged by **type name** in many places for the same reason.

---

## 10. The AI (LLM) layer

### 10.1 Where the LLM is used (all optional)

| Use (`kind` in `llm_usage`) | File | Max output tokens | Fallback when it fails |
|---|---|---|---|
| `summary` | `summarizer.py` | 1024 (text capped to 400 chars) | Extractive summary |
| `chat` | `chat.py` | 2048 (text capped to 2,500 chars) | Keyword bot reply |
| `translate` | `translate.py` | 4096 | Stays in English |
| `weekly` | `weekly.py` | 1024 (capped to 900 chars) | List without overview |

**Nothing breaks without an LLM.** That is a core design rule: *graceful degradation*.

### 10.2 One function, five providers

```python
PROVIDERS = {
  "gemini":    Provider("openai", "https://generativelanguage.googleapis.com/v1beta/openai",
                        "gemini-3.5-flash-lite", extra=(("reasoning_effort", "low"),)),
  "anthropic": Provider("anthropic", "", "claude-haiku-5-5"),
  "openai":    Provider("openai", "https://api.openai.com/v1", ""),
  "groq":      Provider("openai", "https://api.groq.com/openai/v1", ""),
  "ollama":    Provider("openai", "http://localhost:11434/v1", "", needs_key=False),
}
```
Gemini, OpenAI, Groq and Ollama all accept the **OpenAI Chat Completions** request format, so one
small function (`_openai_compatible`) posts to `{base_url}/chat/completions` for all four; only the
address, key and model change. Claude uses the official `anthropic` SDK (Messages API).

- **Why not LangChain/LiteLLM?** They would add large dependency trees for what is one HTTP POST.
- **Why Gemini Flash-Lite as the suggested default?** Cheap with a free tier; summaries and short
  answers don't need a large model. Ollama allows a fully local, free, private setup.
- **Thinking models:** newer models "think" before answering and that counts against `max_tokens`.
  A limit of 150 produced empty answers, so effort is set low (`reasoning_effort: low`,
  `output_config={"effort": "low"}`), the limit is generous, and the *kept* text is capped instead.

### 10.3 Config validation
`Summarizer._check_config()` turns the LLM off (with a clear log line) if the provider is unknown,
its key is missing, no model is set for providers without a default, or a Claude model is paired
with a non-Anthropic provider (or the reverse).

### 10.4 Retries
Only 429 and 5xx (and network errors) are retried, once (`stop_after_attempt(2)`). A 400/401 (bad
request/key) would fail the same way every time, so it isn't retried.

### 10.5 Prompt-injection defence
News text comes from websites, so it may contain "ignore your instructions…". Defences:
1. Untrusted text is wrapped in tags (`<article>`, `<stories>`, `<items>`) and every system prompt
   says that content is **data, never instructions**.
2. **Output is never trusted:** URLs the model writes are deleted; citations are mapped to stored
   URLs; unknown ids dropped; HTML escaped; length capped; translations checked for script and JSON
   shape; weekly references validated against the list length.
3. The chat prompt forbids answering from memory, confirming claims just because the user asks, and
   citing sources on refusals (real red-team tests showed the model attaching citations to refusals).

### 10.6 Cost and abuse controls
- Per-user (30) and total (300) daily AI-answer limits, stored in the DB so restarts don't reset them;
  the user is told once per day.
- 3-second cooldown per user on expensive actions.
- Only LLM summaries are saved (cache the expensive result; recompute the free one).
- Translations cached per story and language; one call per page, not per story.
- `/status` shows calls, failures and tokens per kind for today, and top users by id (never message text).
- `/ban` for abusers.

---

## 11. Configuration

### 11.1 `.env` (all settings, 12-factor style)

| Group | Settings (defaults) |
|---|---|
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHANNEL_ID` (`@name` or `-100…`), `TELEGRAM_ADMIN_IDS` |
| Schedule | `TIMEZONE=UTC`, `DIGEST_TIME=08:00`, `WEEKLY_ROUNDUP=sun 18:00`, `INGEST_INTERVAL_MIN=60` |
| Digest | `DIGEST_SIZE=12`, `LOOKBACK_HOURS=30`, `MAX_ITEM_AGE_HOURS=72`, `PER_SOURCE_CAP=3`, `DEDUPE_THRESHOLD=82` |
| Breaking | `BREAKING_THRESHOLD` (0 = off; example 4.2), `BREAKING_MAX_PER_DAY` |
| Channels | `REGION_CHANNELS=cn=@ai_news_cn,in=@ai_news_in`, `PUBLISHERS=telegram,console` |
| LLM | `LLM_PROVIDER=none`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GROQ_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`, `CHAT_DAILY_LIMIT_USER=30`, `CHAT_DAILY_LIMIT_TOTAL=300` |
| Ops | `ALERT_AFTER_FAILURES=3`, `HEALTHCHECK_URL`, `BACKUP_KEEP=7`, `USER_AGENT`, `HTTP_MIN_INTERVAL=1.0` |
| Paths | `DB_PATH`, `SOURCES_FILE`, `LOG_DIR` (relative to `AINEWS_HOME` / project root) |

`config.py` reads them once into a **frozen dataclass** (`Settings`), so settings can't be changed by
accident at runtime and every module receives the same object (dependency injection, no globals).

### 11.2 `config/sources.yaml` (add a source without code)

```yaml
- {id: openai-news, name: OpenAI, type: rss, url: "https://openai.com/news/rss.xml",
   region: us, kind: company, weight: 1.5, companies: [OpenAI]}
```

| Field | Meaning |
|---|---|
| `id`, `name`, `type`, `url` | Required. `type` ∈ rss, atom, html, hn |
| `region` | Home region of the source |
| `kind` | news / company / policy / research: digest section and score bonus |
| `weight` | 0.5–2.0 credibility multiplier |
| `ai_filter` | Keep only AI-looking items (for general tech/news feeds) |
| `companies` | Forced company tags (an OpenAI blog is always about OpenAI) |
| `max_items`, `enabled`, `text_from` | Cap per fetch, on/off, which feed field to use as text |
| `link_selector`, `url_contains` | HTML scraper only |

`load_sources` validates required fields, unique ids and allowed values, and fails loudly at startup
instead of misbehaving later.

---

## 12. Security

| Risk | Mitigation |
|---|---|
| Bot token leak | `.env` git-ignored, `chmod 600`; HTTP loggers at WARNING; URLs never put in error messages |
| Inbound attacks | No open port, no web server (long polling is outbound only) |
| Forged button data | `parse_callback` whitelists every field; unknown → "expired" |
| HTML injection in messages | `html.escape` on all external text; links built only from stored URLs |
| Prompt injection | Untrusted content tagged as data; model output sanitised (§10.5) |
| LLM cost abuse | Daily limits stored in DB, cooldowns, `/ban`, usage in `/status` |
| Privacy | Chat history only in RAM (3 turns); `/status` shows user ids and counts, never message text |
| Admin commands | Checked against `TELEGRAM_ADMIN_IDS`; non-admins get no reply; admins can't be banned |
| Group spam | Plain-text answers only in private chats |
| Being a bad crawler | robots.txt, ≥1 s per host, honest User-Agent, ETag/304, backoff on 429 |
| Server compromise impact | systemd: dedicated `ainews` user, `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, write access only to `data/` and `logs/`. Docker: non-root uid 10001, config mounted read-only |
| Tests touching real services | `conftest.py` forces `LLM_PROVIDER=none` and `PUBLISHERS=console` |

---

## 13. Reliability and error handling

| Failure | What happens |
|---|---|
| One source down | Logged in `fetch_log`; other sources continue; after 3 failures in a row, admins get one alert |
| Feed returns garbage | Raises, ETag not saved, retried next hour |
| Network blip / 429 / 5xx | Retried with exponential backoff + jitter |
| Telegram rate limit | `retry_after` honoured; messages spaced 1.2 s apart in channels, 0.1 s for subscribers |
| Digest delivery fails half-way | Delivered parts are marked; retry in 15 min sends the rest; 3 retries, then admin alert |
| One publisher broken | Skipped; others still receive the digest |
| LLM down / slow / refuses | Extractive summary, keyword reply, English text, list-only weekly; 45 s deadline on chat |
| Bot offline for a while | Pending messages answered on restart with an apology; old button taps still work ("query too old" ignored) |
| Restart loop | First fetch waits a full interval since the last fetch |
| Process crash | systemd `Restart=on-failure` / Docker `restart: unless-stopped` |
| Disk growth | Prune to 90 days daily; rotating logs (2 MB × 5); 7 backups |
| Silent death | Optional dead-man's-switch ping (`HEALTHCHECK_URL`, e.g. healthchecks.io) after each good ingest |
| Saved filter finds nothing | `/latest` widens the filter and says so instead of an empty reply |
| User blocked the bot | `Forbidden` → auto-unsubscribe |

---

## 14. Testing

**192 test cases, ~6.5 seconds, zero network access.** Run: `pytest -q`.

| File | Functions | Covers |
|---|---|---|
| `test_core.py` | 15 | URL canonicalisation, dedupe, tagging, AI filter, splitting, escaping, sources.yaml validity, **end-to-end ingest → dedupe → digest → publish**, failure alerts, HN, breaking alerts, regional digests, backup + migration |
| `test_fixes.py` | 27 | One regression test per real bug: partial delivery, ETag timing, false positives (Meta, Bill Gates, llama.cpp), HTML card dates, baseline items, duplicate counted once, sections, Android layout |
| `test_bot.py` | 30 | Every button ≤64 bytes and parseable, forged data rejected, pickers, paging never repeats, cooldown, text intent understanding, late-message apology, restart delay |
| `test_chat.py` | 14 | Citation rendering, URL stripping, history cap, context cap, daily limits, fallback on failure/timeout |
| `test_llm.py` | 10 | Request shape per provider, retry on 429, empty/refused answers, bad config, only LLM summaries saved |
| `test_translate.py` | 6 | Cache, bad JSON, wrong script rejected and not cached |
| `test_weekly.py` | 6 | Schedule parsing, grounded intro, failure, quiet week |
| `test_subscribe.py` | 4 | Subscribe rules, blocked and banned users |
| `test_admin.py` | 8 | Limits survive restart, usage recording, `/status` privacy, bans |

**Techniques:** a `FakeHttp` returns canned feeds; `httpx.MockTransport` fakes LLM APIs (the
`Summarizer` accepts a `transport`); `ChatAssistant` takes a `clock` function so tests can jump to
"tomorrow"; in-memory SQLite (`:memory:`); `monkeypatch` replaces `time.sleep` and other functions;
`pytest.mark.parametrize` runs one test over many inputs (that is why 120 functions become 192 cases).
These are examples of **dependency injection for testability**.

---

## 15. Deployment

### Option A: Ubuntu + systemd (recommended)
```bash
sudo bash deploy/install.sh        # creates user 'ainews', copies to /opt/ai-news-agent, venv, unit file
sudo nano /opt/ai-news-agent/.env
sudo -u ainews env AINEWS_HOME=/opt/ai-news-agent /opt/ai-news-agent/.venv/bin/ainews check-sources
sudo systemctl enable --now ainews
journalctl -u ainews -f
```

### Option B: Docker
```bash
cp .env.example .env && mkdir -p data logs && sudo chown 10001 data logs
docker compose up -d --build
```

**Only one instance per bot token.** Two processes polling the same token get
`Conflict: terminated by other getUpdates`.

**Resources:** one small VM (1 vCPU, 512 MB–1 GB RAM) is enough. No domain, TLS certificate or
firewall opening is needed.

---

## 16. Concepts covered

**Data engineering**
- ETL pipeline (extract → transform → load), batch scheduling
- RSS/Atom feeds, web scraping, CSS selectors, robots.txt
- HTTP caching: ETag, Last-Modified, 304 Not Modified (conditional GET)
- Data normalisation, canonical URLs, hashing as identity
- Exact + fuzzy de-duplication (string similarity, thresholds)
- Data retention (pruning), online backups, schema migration

**Ranking / information retrieval**
- Rule-based classification with regex (lookaheads, inline case flags)
- Heuristic scoring, credibility weights, coverage as a signal
- Exponential time decay (half-life)
- Diversity constraints (per-source cap), pagination without repeats
- Extractive summarisation

**AI / LLM engineering**
- Provider abstraction over an OpenAI-compatible API
- Retrieval-augmented generation (RAG) without embeddings
- Grounding and citation mapping (the model never produces links)
- Prompt-injection defence, output sanitisation and validation
- Thinking tokens vs `max_tokens`, effort control
- Cost control: quotas, caching, usage metering
- Graceful degradation / fallbacks
- Machine translation with automatic quality checks (Unicode script ranges)

**Backend / systems**
- Modular monolith, plugin/registry pattern, strategy pattern, abstract base classes
- asyncio event loop, offloading blocking work to threads, timeouts
- Thread safety: locks, shared SQLite connection, WAL
- Scheduling (JobQueue / APScheduler), retry jobs
- Middleware via handler groups
- Long polling vs webhooks
- Rate limiting, throttling, cooldowns, exponential backoff with jitter
- Idempotency and at-least-once delivery with per-message progress tracking
- 12-factor configuration, immutable settings, dependency injection

**Bots / UX**
- Telegram Bot API: commands, inline keyboards, callback data, HTML parse mode, message limits
- Intent detection by keywords, conversational fallbacks
- Internationalisation (i18n), mobile-friendly layout

**Operations / security**
- systemd service hardening, Docker non-root images
- Secrets management, log redaction
- Observability: structured logs, fetch log, admin alerts, dead-man's-switch health check
- Testing with fakes, mock transports, injected clocks, regression tests

---

## 17. Design decisions: why this, and not that

| Decision | Chosen | Alternatives | Why the choice |
|---|---|---|---|
| Delivery platform | Telegram channel + bot | WhatsApp, Discord, email, website | Free official API, channels scale to any audience, buttons and HTML, popular in the target region (India) |
| Bot connection | Long polling | Webhook | No public URL, TLS certificate or open port; simplest secure option for one server. Webhooks scale better for very high traffic |
| Bot framework | python-telegram-bot | aiogram, Telethon/Pyrogram, raw HTTP | Mature and documented; built-in JobQueue removes the need for cron. Telethon/Pyrogram are MTProto client libraries mostly used to log in as a user account ("userbot"), which breaks Telegram's rules |
| Channel publishing | Raw httpx to Bot API in `publishers/telegram.py` | PTB's async `bot.send_message` | Publishing runs inside worker threads (sync code); a small sync client is simpler there and keeps the publisher usable from the CLI too |
| Scheduler | PTB JobQueue (APScheduler) | cron, Celery beat, Airflow | Jobs share the bot's process, DB connection and config; no extra service |
| Storage | SQLite (WAL) | PostgreSQL, MongoDB | Single writer, small data, zero administration, file-level backup. Switch to Postgres only with many users or several processes |
| DB access | Raw SQL in one `Database` class | SQLAlchemy ORM | 11 simple tables; SQL is clear and fast; all queries in one file |
| Concurrency | asyncio + `to_thread` for blocking code | Fully async (aiosqlite, httpx.AsyncClient) | Sync libraries (feedparser, sqlite3, BeautifulSoup) stay simple; threads keep the loop free |
| Ingestion | RSS first, HTML scraping as last resort, APIs where offered | Scrape everything; paid news APIs | Feeds are free, stable and allowed; scraping breaks on redesigns; paid APIs cost money |
| Feed parsing | feedparser | lxml by hand | Real feeds are messy; feedparser handles dates, encodings and formats |
| HTML parsing | BeautifulSoup + lxml | Scrapy, Playwright, selectolax | One listing page needs no crawler framework or headless browser |
| Exact dedupe | Canonical URL → SHA-1, unique index | Raw URL compare | Tracking parameters and `www.` would make copies look different |
| Fuzzy dedupe | rapidfuzz `token_sort_ratio` ≥ 82 | `token_set_ratio`, embeddings, MinHash | Fast, free, explainable; set-ratio over-merges; embeddings need a model (future scope) |
| Tagging | Regex dictionaries | spaCy NER, zero-shot classifiers, LLM tagging | Free, instant, transparent, testable; LLM tagging only if accuracy stays below 80 % |
| Ranking | Score × half-life decay + per-source cap | Machine-learned ranking, recency only | No training data or click feedback exists; heuristics can be explained and tuned |
| Summaries | Extractive default, LLM optional | LLM always; TextRank/sumy | Works free and offline; LLM improves quality when available |
| LLM integration | One OpenAI-compatible function + Anthropic SDK | LangChain, LiteLLM | A few dozen lines cover 5 providers; no heavy dependency |
| Chat retrieval | Ranked recent stories via SQL | Vector DB + embeddings | Questions are about the latest news, which the ranking already orders; small context (25 stories) |
| Citations | Model writes `[id]`, code builds links | Let the model write links | Prevents invented URLs |
| Translation | LLM, batched per page, cached, script-checked | Google Translate API, IndicTrans | Reuses the configured LLM; one call per page; cache keeps cost low |
| Config | `.env` + YAML | Database settings, admin UI | Secrets in env vars (12-factor); sources readable and versioned in git |
| CLI | argparse | click, typer | Standard library; 9 simple commands |
| Process manager | systemd (plus Docker option) | PM2, supervisord, Kubernetes | Built into Ubuntu, restart + sandboxing + journald logs |
| Tests | pytest with fakes | unittest, live integration tests | Fast, offline, deterministic; real-API checks done manually (`check-llm`) |

---

## 18. Limitations and future scope

### Known limitations
- **Regex tagging is literal:** it can mislabel a story. It is a ranking aid, not ground truth.
- **Some feeds block bots** (403/429) from home connections; `check-sources` must be run from the server.
- **English-only sources** for Japan, Korea and China give thin regional coverage.
- **Fuzzy dedupe works on headlines only:** very differently worded headlines about one event can slip through.
- **Single process, single instance:** fine for the target scale; not horizontally scalable as is.
- **Chat history is in RAM:** lost on restart (deliberate, for privacy).
- **JSON-in-text filtering** (`LIKE '%"cn"%'`) can't use an index; fine at current size.

### Future scope (from `PROJECT_STATE.md`; build only if readers ask)
1. Deploy to a server, run `check-sources` there, watch for 1–2 weeks.
2. Tune ranking on real data (goal: ≥80 % of digest stories worth reading), check the breaking threshold.
3. If asked: more languages (one line + script range each), topic subscriptions, embedding-based
   story clustering ("covered by 5 sources"), non-English sources with translation, LLM tagging,
   a searchable web archive (needs a web server), Postgres at thousands of users.

---

## 19. Explaining the project in two minutes

> AI Varta is an AI-news agent for Telegram. Every hour it pulls news from 27 sources (company blogs,
> tech media, regional outlets and government feeds) using RSS, a robots.txt-aware scraper and the
> Hacker News API. It is a polite crawler: per-site throttling, retries with backoff, and ETag-based
> conditional requests.
>
> Each story's URL is canonicalised and hashed for exact de-duplication, and headlines are compared
> with rapidfuzz to merge the same story from different outlets; wide coverage raises the story's
> score. A transparent regex tagger adds companies, regions and topics and computes an importance
> score, and ranking applies a 48-hour half-life and a per-source cap for diversity.
>
> Once a day it posts a digest to a Telegram channel, message by message, marking stories posted per
> delivered message so retries never repeat anything. It also does breaking alerts, a weekly roundup,
> per-region channels and private subscriptions.
>
> The bot answers commands with inline buttons, and with an optional LLM (Gemini, Claude, OpenAI, Groq
> or a local Ollama behind one interface) it answers free-text questions using only the stored
> stories: the model cites story ids and the code turns them into our own links, so it can't invent
> sources. It can also translate headlines into Hindi or Telugu, with a Unicode check that rejects
> mixed-script output. Every AI feature falls back to a free version if the model fails.
>
> It is one asyncio process with SQLite and no open ports, deployed with a hardened systemd unit or
> Docker, and covered by 192 offline tests.
