# ARCHITECTURE.md — AI Varta

Status key: ✅ built and tested · 🚧 in progress · 📐 designed, not built

## 1. What it is
An agent that collects AI news from company blogs, AI outlets, regional media and government feeds;
removes duplicates; tags, ranks and summarizes the stories; and posts a **daily digest to a Telegram channel**.
The same bot answers on-demand commands such as `/latest cn` or `/latest OpenAI`.

**Style:** a modular monolith: one asyncio process (`ainews run`) combining a scheduled data pipeline (ingest → digest) and an event-driven Telegram bot (long polling, outbound only), with plugin-style fetchers, publishers and LLM providers, on SQLite. Phase 2 (2026-12-12) added the interactive bot and the optional LLM layer (`summarizer.py`, `chat.py`) without new services.

## 2. Topology: one process, no open ports

```
 ┌──────────────────────── ainews run (one asyncio process, systemd / Docker) ────────────────────────┐
 │                                                                                                      │
 │  bot.py ✅  python-telegram-bot, long polling (outbound only, no webhook / TLS / open port)          │
 │   ├─ command handlers  /latest /region /company /sources /status /ingest /publish /ban /unban       │
 │   ├─ inline buttons    filter pickers under /latest, /region, /company (CallbackQueryHandler) 🚧      │
 │   ├─ plain text        private chats: LLM chat (chat.py) or keyword replies (MessageHandler) 🚧    │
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
- After a restart the first fetch waits until a full interval has passed since the last one (`first_ingest_delay`), so restarts don't re-fetch every site.
1. **Fetch** (`fetchers/`): one `Fetcher` class per source type: `rss`/`atom` (feedparser; text from the entry summary, or its content with `text_from: content`), `html` (CSS selector on a listing page; robots.txt checked; headline from a heading inside the link, teaser as summary; date from the card's `<time>`, ISO or readable text), `hn` (Hacker News Algolia API, ≥30 points).
2. **HTTP** (`net.py`): ≥1 s between requests to the same host; network errors, 429 and 5xx are retried 3× with backoff; conditional GET (ETag / Last-Modified). The ETag is saved only after the feed parses.
3. **Normalize** (`normalize.py`): HTML → text (1,500-character cap), canonical URL (https, no `www.`, no `utm_*` / tracking parameters, no fragment), `url_hash = sha1(url)`. Items older than 72 h are skipped.
4. **AI filter** (only for sources with `ai_filter: true`): keep only items matching AI keywords.
5. **Dedupe** (`dedupe.py`): exact (`url_hash` already stored), then fuzzy (`token_sort_ratio ≥ 82` against titles from the last 72 h). A fuzzy hit adds `dup_count += 1` and +0.6 score to the original story (at most 5 times), because wider coverage signals importance.
6. **Tag + score** (`tagging.py`): companies (22, regex aliases), regions (source region + keywords), topics, tone, and importance score = `2×weight + kind bonus + title boosts − clickbait penalty + company bonus`.
7. **Store** (`db.py`). Undated items on a source's *first* fetch are stored back-dated ("already seen") so a new scraper can't flood the digest with its archive.

### 3.2 Digest (daily, or `/latest`) ✅ — "pick and publish"
1. Candidates: stories from the last 30 h (`LOOKBACK_HOURS`), unposted, optionally filtered by region or company.
2. Rank: `score × 0.5^(age_hours / 48)`; at most 3 per source (`PER_SOURCE_CAP`); top 12 (`DIGEST_SIZE`).
3. Summarize (`summarizer.py`): extractive (first 1–2 sentences, ≤260 characters, free), or optionally an LLM (`LLM_PROVIDER=gemini|anthropic|openai|groq|ollama`; Claude via the `anthropic` SDK, the rest via one OpenAI-compatible call), falling back to extractive on any error. Only LLM summaries are saved in the database (the extractive one is recomputed each time, so a temporary LLM failure is retried on the next digest).
4. Format (`digest.py`): Telegram HTML. Header (date, story count, filter) → **🔥 Top stories** (best 3 by rank, when ≥6 stories) → **🚀 Launches & models → 🏛 Policy & regulation → 🔬 Research → 📰 Industry & business** (`section_of`: source kind, plus news-outlet stories tagged `models`/`products` count as launches). Items are numbered: bold linked headline, summary, `flag · source · age · ≤3 hashtags`. No tone/impact emoji. Footer: channel digests say "💬 Questions about this news? Ask @<bot>" (username read from Telegram at startup; commands don't work in a channel); `/latest` replies say "/latest for more". Messages ≤3,800 characters. **Each message records which story ids it carries.**
5. Publish (`pipeline.publish_daily` → `publishers/`): messages are sent one at a time, and each message's stories are marked posted as soon as it's delivered. A partial failure followed by a retry therefore never re-posts stories. Telegram sends are spaced ≥1.2 s apart, and a 429 response's `retry_after` is honoured.
6. If not fully delivered, the job retries in 15 min (3×), then alerts the admins. After the digest it prunes data older than 90 days and backs up the database (backup failures never trigger a re-send).

### 3.2a Interactive buttons 🚧 (built and unit-tested; not yet tried in Telegram)
- `/latest` → the last message carries **🌍 Region · 🏢 Company · 🔄 Refresh**. Region/Company swap the buttons in place for a picker (with « Back); a choice sends a new `/latest` with that filter, one-off (not saved).
- `/start` → a greeting by first name (what the bot does, digest channel + time if the channel is public) with **📰 Latest news · 🌍 By region · 🏢 By company** buttons; `/help` shows the command list. At startup the bot also sets its Telegram description (the text on the empty chat screen before Start).
- `/region` / `/company` with no argument → a picker; a tap saves the default in `prefs` (same as typing `/region cn`).
- **More stories ▸** (above the other buttons, only when more exist): the next 8 of the last 72 h, numbered on (9–16…), up to 5 pages. A page is the best of what earlier pages did not show, so stories never repeat.
- Callback data ≤64 bytes: `l:<region>:<company>`, `n:<page>:<region>:<company>`, `m:<r|c|b>:<region>:<company>`, `p:<r|c>:<value>`, `*` = no filter. It comes back from the client, so it is validated against `REGION_CODES` / `COMPANIES`; anything else gets "This button has expired". Refresh taps share the 3 s per-user cooldown.

- Empty result with saved filters (e.g. India + xAI): `/latest` widens to region only, then company only, then all, and says so ("No news for … so here's … instead").
- Mobile layout: at most **2 buttons per row** everywhere (3 per row cut labels off on phones).

### 3.2b Plain-text messages 🚧 (built and unit-tested; not yet tried in Telegram)
Private chats only (in groups the bot would answer everyone). `understand_text` uses keywords, no LLM:
company (canonical name or the tagging aliases, e.g. "chatgpt" → OpenAI) and/or region **by name** ("china", "india", "usa"; never the bare words "in", "us", "me") → `/latest` with that filter, saved defaults filling the rest; else greeting → the `/start` welcome; thanks; help; "news"/"latest" → `/latest`; otherwise "didn't catch that" + buttons. Latest replies share the 3 s cooldown. A Claude fallback for unmatched messages is possible later (needs `ANTHROPIC_API_KEY`).

### 3.2c LLM chat 🚧 (built, unit-tested, live-tested against Gemini; not yet tried in Telegram)
With an LLM configured (`LLM_PROVIDER`), plain text in private chats goes to `chat.ChatAssistant` instead of the keyword replies (plain greetings/thanks and help keep the instant keyword answers):
1. Context: up to 25 stories from the last 72 h (stories already cited in this chat first, then ones matching a company/region named in the message, then the top-ranked), each as `[article id] title | source, region, age` + summary, inside `<stories>` (untrusted data).
2. Memory: last 3 exchanges per chat, in RAM only (lost on restart).
3. `Summarizer.complete()` (same providers as summaries; 2,048 max tokens). Rules: answer only from `<stories>`, cite `[id]`, never URLs, short plain text, reply in the user's language, decline off-topic.
4. `render_reply`: escapes everything, strips markdown and any model-written URLs, removes the `[id]` markers from the text (they looked like footnotes on a phone) and lists the cited stories below under **📰 Read more** as headline links to **our stored URLs** (unknown ids dropped).
5. Limits: 3 s cooldown, `CHAT_DAILY_LIMIT_USER` (30) and `CHAT_DAILY_LIMIT_TOTAL` (300) per day, in RAM (reset at midnight in `TIMEZONE` and on restart). Over the limit, failure, or no LLM → keyword replies.

### 3.2f Translation (built, unit-tested, live-tested against Gemini)
- `/language` → buttons `g:<en|hi|te>` → `chat_lang`. `/latest`, More pages and `/subscribe` messages pass `lang` to `prepare_digest`, which calls `translate.translate_articles` on the chosen stories just before formatting. The channel, weekly roundup and breaking alerts stay English.
- One LLM call per page (JSON in/out, stories wrapped in `<items>` as untrusted data); results cached in `translations` (article id + language), so a story is translated once. Only title and summary change; URLs and sources come from the database.
- Guards: unparseable JSON, unknown ids or empty titles → English. **Script check**: an item is kept only if ≥97% of its non-Latin letters are in the language's Unicode block (Devanagari / Telugu) — in a live test Gemini Flash-Lite mixed Tamil, Kannada and Bengali letters into Telugu. Rejected items stay English, are not cached, and are retried next time. Footer says "Translated by AI from English".

### 3.2e Personal subscriptions (built, unit-tested)
- `/subscribe [region] [company]` (private chats only) saves a row in `subscriptions` (filter defaults to the chat's `/region` and `/company`); `/unsubscribe` deletes it.
- At `DIGEST_TIME`, after the channel digest (first attempt only), each subscriber gets the top 8 of the last 24 h for their filter, with the /latest buttons; no matching stories = no message. 0.1 s between messages. A user who blocked the bot (`Forbidden`) is unsubscribed; banned users are skipped.

### 3.2d Weekly roundup (built, unit-tested, previewed against Gemini)
- `WEEKLY_ROUNDUP=sun 18:00` (TIMEZONE; `off` disables) → `weekly.py`: top 10 of the last 7 days (ranking with a 7-day half-life, same per-source cap), posted to the main channel; stories are **not** marked posted.
- With an LLM: a ≤80-word overview of the 3 biggest themes that refers to the list by number (`[2]`); numbers not in the list, URLs and markdown are removed and the text is escaped. LLM down or none → list only. A week with < 3 stories is skipped. Failure → admins are told.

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
| `chat_usage` | AI chat answers per user per day (daily limits survive restarts; only today kept) |
| `llm_usage` | LLM calls, failures and tokens per day and kind (`summary` / `chat`), shown in `/status` |
| `banned` | User ids the bot ignores (`/ban`, `/unban`); checked before every handler |
| `subscriptions` | Chats that get the daily private digest, with their region / company filter |
| `chat_lang`, `translations` | A chat's chosen language; cached translated title + summary per story and language (pruned with the stories) |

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
| `src/ainews/summarizer.py` | Extractive + optional LLM summaries (`PROVIDERS` table: Gemini, Claude, OpenAI, Groq, Ollama) |
| `src/ainews/db.py` | All SQL (swap for Postgres here) |
| `src/ainews/digest.py` | Ranking output → Telegram HTML parts `(text, ids)` |
| `src/ainews/pipeline.py` | `run_ingest`, `prepare_digest`, `publish_daily`, `publish_breaking` |
| `src/ainews/publishers/` | `telegram.py`, `console.py`, plus the lookup table |
| `src/ainews/chat.py` | LLM chat: story context, prompt, per-chat memory, daily limits, `[id]` → link rendering |
| `src/ainews/bot.py` | Commands, inline-button keyboards + `on_button` (callback data validated by `parse_callback`), scheduled jobs, digest retry, admin alerts |
| `tests/test_core.py` | 15 original tests (end to end with fake HTTP) |
| `tests/test_fixes.py` | Regression tests for the 2026-12-04 fixes |
| `tests/test_llm.py` | LLM providers with a fake network: request shape, fallbacks, retries, config checks |
| `tests/test_chat.py` | LLM chat with a fake LLM: rendering, context, memory, limits, bot routing/fallbacks |
| `tests/conftest.py` | Forces `LLM_PROVIDER=none`, empty keys, `PUBLISHERS=console` for all tests |
| `tests/test_bot.py` | Inline buttons: callback-data limits/validation, button handler with fake Telegram objects |
| `config/sources.yaml` | Source list |
| `deploy/` | `install.sh`, hardened `ainews.service` (systemd) |
| `Dockerfile`, `docker-compose.yml` | Container option (non-root uid 10001) |
| `docs/` | Project docs: this file, `AGENTS.md`, `SETUP_GUIDE.md`, `PROJECT_STATE.md`, `LEARNING_LOG.md`, `scope.md`, `implementation.md` |

## 7. Planned 📐
Built on 2026-12-12 and removed from this list: weekly roundup, personal subscriptions, paging (More ▸), translation of digests (Hindi, Telugu). Still planned, only if readers ask (order in `PROJECT_STATE.md` → Future scope):
- LLM-based tagging and ranking (if a week of real output scores below 80% relevance)
- Embedding-based story clustering instead of fuzzy titles
- Non-English sources (translating incoming titles with the existing `translate.py`)
- More languages, topic subscriptions
- Postgres and a small web archive (would add a web server and an open port)
