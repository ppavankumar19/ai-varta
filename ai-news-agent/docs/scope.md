# Scope — AI News Telegram Agent

## 1. Purpose
Automatically collect AI news and developments from many companies, labs, outlets and governments
worldwide, remove duplicates, rank by importance, summarise, and deliver a compact digest to a
Telegram channel every day, plus an interactive bot for on-demand lookups.

## 2. Assumptions (change any of these in `.env` / `config/sources.yaml`)

| Topic | Assumption | Why |
|---|---|---|
| Telegram mode | **Bot API** (not a user-account client) | Official, stable, ToS-compliant, no phone-number login or ban risk |
| Delivery | One **public or private channel** for the daily digest + the same bot answers commands in DMs/groups, and plain-text questions in DMs | Channel = broadcast only (members can't post; commands there are ignored); bot = on-demand filtering and Q&A |
| Language | English output; sources mostly English | Keeps MVP simple. Multilingual is Phase 3 |
| Hosting | One Ubuntu VM, one systemd service, SQLite file | Zero extra infrastructure; plenty for <100 sources |
| Cost | Free by default (RSS + extractive summaries). LLM summaries optional | No mandatory paid APIs |
| Volume | ~15–25 sources, ~100–300 raw items/day, 8–15 posted | Digest must stay readable |
| Timezone | Configurable (`TIMEZONE`, `DIGEST_TIME`), default UTC 08:00 | Server-local time is error-prone |

## 3. Target regions
`us`, `eu`, `uk`, `cn`, `in`, `global` in the MVP (sources exist for each); `jp`, `kr`, `me` are
already supported by the tagger and only need sources added (Phase 2).

A story gets a **primary region** (the source's region) and extra **region tags** detected from the
text (e.g. a US outlet writing about the EU AI Act is tagged `us` + `eu`). Filters match either.

## 4. Data sources (by priority)

| Tier | Type | Examples (all in `config/sources.yaml`) | Access |
|---|---|---|---|
| 1 | Company / lab blogs | OpenAI, Google AI, DeepMind, Microsoft AI, NVIDIA, Hugging Face, AWS ML | RSS/Atom |
| 1 | AI-focused outlets | TechCrunch AI, The Verge AI, MIT Technology Review, VentureBeat AI, The Decoder | RSS/Atom |
| 2 | Regional outlets | Sixth Tone, Pandaily, SCMP (CN); Yonhap (KR); Analytics India Magazine and others (IN) | RSS |
| 2 | Government / policy | GOV.UK AI search feed, EU Digital Strategy news (AI-filtered) | Atom/RSS |
| 3 | Research | arXiv cs.AI (disabled by default — very high volume) | RSS |
| 3 | No-feed sites | Anthropic news page (HTML scraper, disabled by default) | HTML, robots.txt honoured |
| Later | APIs | Hacker News (Algolia), GDELT, NewsAPI-type aggregators, Reddit, X | Official APIs, key + quota |

**Source-selection rules:** prefer first-party feeds over aggregators; prefer RSS over scraping;
every source gets a `weight` (credibility) and a `kind` (news / company / policy / research).
Feed URLs rot — `ainews check-sources` is the acceptance test before every deployment.

## 5. Cadence
- **Collection:** hourly (`INGEST_INTERVAL_MIN=60`). Conditional GET (ETag / Last-Modified) keeps it cheap.
- **Delivery:** one digest per day at `DIGEST_TIME` (top 12 by default, max 3 per source).
- **On demand:** `/latest [region] [company]` any time.
- **Breaking alerts (opt-in):** immediate post when a fresh item scores ≥ `BREAKING_THRESHOLD`, capped per 24 h.
- Real-time (<1 min) is explicitly **not** a goal: RSS polling and a readable digest are the product.

## 6. Features by phase
**MVP (Phase 1):** 15+ sources · fetch with retries · exact + fuzzy dedupe · company/region/topic tags ·
importance score · extractive summaries · SQLite · daily digest to channel · bot commands
`/latest /region /company /sources /status /publish` · logging, source-failure alerts.

**Phase 2 (implemented, opt-in):** breaking alerts · per-region channels · Hacker News source · daily DB backups · Dockerfile · LLM summaries (env switch) · healthchecks.io ping.
**Phase 2 (built 2026-12-12, interactive bot & AI):** interactive bot (welcome by first name, inline buttons for region/company, plain-text replies with chat shorthand, short `/` menu, short help) · clearer digest (Top stories → Launches → Policy → Research → Industry, numbered linked headlines, story age) · switchable LLM provider (`LLM_PROVIDER=gemini|anthropic|openai|groq|ollama`, Gemini active) for summaries · LLM chat grounded in stored stories (source links, per-chat memory, any language, daily limits, keyword fallback) · channel footer pointing readers to the bot.
**Phase 2 (still to do, data-driven):** tune weights/keywords after a week of output on the server. (JP, KR and Middle East sources added 2026-12-12.)

**Phase 2 (also built 2026-12-12, owner asked):** offline handling (description/About note, missed messages answered) · `/ban` `/unban`, saved chat limits, AI usage in `/status`, red-team run · 6 new JP/KR/ME/CN/IN sources (29 total) · stricter topic hashtags, no-hype summaries · More stories ▸ paging · weekly Sunday roundup · `/subscribe` daily private digest · breaking alerts on (threshold 4.2) · `/language` English/Hindi/Telugu · mobile-friendly layout.

**Phase 3 (future scope, only if readers ask):** more languages · topic subscriptions · regional channels (built, needs channels) · embeddings-based duplicate merging · non-English sources · LLM tagging/ranking if relevance < 80% · searchable archive/web page · Postgres. Full list and order: `PROJECT_STATE.md` → Future scope.

## 7. Out of scope
- Republishing full article text (only headline + ≤300-char summary + link, with attribution).
- Scraping paywalled or login-protected content, or bypassing robots.txt / rate limits.
- Using a personal Telegram account (userbot) for posting.
- Fact-checking. Tags such as tone/impact are heuristics, not verdicts.

## 8. Legal & licensing notes (not legal advice)
- Link + short snippet + source name is the standard aggregator pattern; do not copy full text.
- Respect each site's ToS and robots.txt; identify yourself with a real `USER_AGENT`.
- News APIs: many free tiers are development-only or forbid redistribution — read the current terms
  before using one in a public channel. arXiv asks clients to rate-limit (≈1 request / 3 s).
- Government feeds in many countries are open licence, but check attribution requirements.

## 9. Success criteria
| # | Criterion | How to verify |
|---|---|---|
| 1 | ≥10 sources live (target 15–17) | `ainews check-sources` shows ≥10 OK |
| 2 | Digest posted daily without manual action for 7 days | Channel history + `/status` |
| 3 | Duplicates: no story appears twice in one digest | Manual review of first week |
| 4 | Adding a new RSS source takes < 5 minutes, no code | Add YAML line → `check-sources` |
| 5 | A failing source is reported to admins within 3 polling cycles | Break a URL on purpose |
| 6 | Digest has ≥80% relevant items (human spot check) | Weekly review; tune weights/keywords |
| 7 | Crash/reboot recovers automatically | `systemctl` restart + reboot test |

## 10. Risks
| Risk | Mitigation |
|---|---|
| Feed URL changes/removal | `check-sources`, failure alerts, easy YAML edits |
| Site blocks the bot | Polite UA, throttling, conditional GET; fall back to alternate feed |
| Noisy/irrelevant items | `ai_filter`, source weights, per-source cap, clickbait penalties |
| Telegram limits (4096 chars, ~20 msgs/min) | Auto-splitting, 1.2 s send spacing, 429 `retry_after` handling |
| LLM prompt injection from article text | Article wrapped as untrusted data; output is plain text, HTML-escaped |
| Token leak | `.env` mode 600, token-safe logging, non-root service user |
