# AI Varta

An AI news agent for Telegram. Every hour it collects AI news from company blogs, tech media,
regional outlets and government feeds (US, EU, UK, China, India, Japan, Korea, Middle East, global),
removes duplicates, tags and ranks the stories, and summarizes them. Once a day it posts a compact
**digest to a Telegram channel**. The same bot answers commands such as `/latest India` or
`/latest OpenAI`, and with an optional AI model it answers plain questions ("what did Google
announce?") using only the stories it collected, with links to the sources.

- **Free by default:** RSS feeds and extractive summaries. An LLM is optional.
- **Simple to run:** one Python process, one SQLite file, no open ports, no web server.
- **Live on Telegram:** bot [@Ai_Vartha_Bot](https://telegram.me/Ai_Vartha_Bot), channel [@ai_vartha_news](https://telegram.me/ai_vartha_news).

**Status:** code complete and tested (192 tests pass). Telegram is set up and the first digests were
posted from a laptop. It isn't deployed to a server yet, so scheduled posts only go out while
`ainews run` is running.

---

## Contents
1. [Features](#1-features)
2. [Requirements](#2-requirements)
3. [Install](#3-install)
4. [Configure](#4-configure)
5. [Try it locally (posts nothing)](#5-try-it-locally-posts-nothing)
6. [Connect Telegram](#6-connect-telegram)
7. [Optional: AI model](#7-optional-ai-model)
8. [Optional features](#8-optional-features)
9. [Run in production](#9-run-in-production)
10. [Using the bot](#10-using-the-bot)
11. [Command-line reference](#11-command-line-reference)
12. [Add or change news sources](#12-add-or-change-news-sources)
13. [All settings](#13-all-settings)
14. [Maintenance](#14-maintenance)
15. [Troubleshooting](#15-troubleshooting)
16. [Project layout](#16-project-layout)
17. [Roadmap](#17-roadmap)
18. [Documentation](#18-documentation)

---

## 1. Features

### Built
**Collecting news**
- 29 sources configured, 27 enabled: RSS/Atom feeds, an HTML scraper that respects robots.txt, and the Hacker News API. Adding a source takes one line of YAML.
- Polite fetching: at most one request per second per site, retries with backoff, and conditional requests (ETag / 304) so unchanged feeds aren't downloaded again.
- Regional coverage: US, EU, UK, China, India, Japan, Korea, Middle East, plus global outlets.

**Cleaning and ranking**
- Exact de-duplication (cleaned URL) and fuzzy de-duplication (similar headlines). When several outlets cover the same story, its score goes up.
- Rule-based tags: 22 companies, 9 regions, 8 topics, tone, and an importance score you can read and tune.
- Ranking with time decay (a story loses half its weight every 48 hours) and at most 3 stories per source.

**Delivery**
- Daily digest to the channel: 🔥 Top stories first, then Launches → Policy → Research → Industry. Headlines are numbered and linked, with the source and the story's age.
- Sent message by message: after a partial failure, a retry never re-posts what already went out.
- Breaking-news alerts for very high-scoring fresh stories (opt-in, capped per day).
- Weekly roundup: the week's top 10 every Sunday, with a short AI overview when an LLM is set.
- Extra per-region channels (for example an India-only digest).
- Private daily subscriptions with `/subscribe`.

**Interactive bot**
- Greets users by first name, with buttons; the `/` menu has 6 commands.
- `/latest` with 🌍 Region · 🏢 Company · 🔄 Refresh buttons and **More stories ▸** paging (up to 40 stories).
- Saved default region and company per chat. If a saved filter finds nothing, the bot widens it and says so.
- Plain words work without an AI model: `news`, `India`, `OpenAI`, `hi`, `what can u do`.
- Headlines in English, हिन्दी or తెలుగు with `/language`. Translations are cached, and output in the wrong script is rejected.

**AI (optional)**
- Choose a provider: Gemini, Claude, OpenAI, Groq, or a local Ollama.
- AI summaries. If the AI call fails, the free summary is used.
- Chat: questions in a private chat get short answers built only from the stored stories, with source links, in the user's language. Daily limits per user and in total.
- Defences against instructions hidden in news text: the model never writes links (the bot builds them from stored URLs), and all output is cleaned before sending.

**Operations**
- Admin commands: `/status` (database, AI calls and tokens, last fetch per source), `/ingest`, `/publish`, `/ban`, `/unban`.
- Admins get an alert when a source keeps failing or a digest can't be sent.
- Messages and button taps sent while the bot was offline are answered when it comes back, with one apology per chat.
- Daily database backups, removal of data older than 90 days, rotating logs, and an optional health-check ping.
- Hardened systemd unit or Docker image.

---

## 2. Requirements

| Need | Notes |
|---|---|
| Python **3.11+** | Tested with 3.12.3 |
| Linux, macOS or Windows WSL | Production target: Ubuntu 22.04 / 24.04 |
| A Telegram account | To create the bot and channel |
| Internet access (outbound only) | No inbound port, domain or TLS certificate needed |
| Optional: an LLM API key | Gemini has a free tier. Ollama runs locally without a key |

A small server (1 vCPU, 512 MB–1 GB RAM) is enough.

---

## 3. Install

```bash
git clone git@github.com:ppavankumar19/ai-varta.git
cd ai-varta/ai-news-agent

python3 -m venv .venv
source .venv/bin/activate              # Windows PowerShell: .venv\Scripts\Activate.ps1

pip install -r requirements-dev.txt    # app dependencies + pytest
pip install -e .                       # installs the `ainews` command

pytest -q                              # expected: 192 passed
```

The tests need no network and no keys. They always turn the AI off and print to the console instead
of posting, whatever your `.env` says.

---

## 4. Configure

```bash
cp .env.example .env
nano .env
```

For a first local test, set only:

```env
PUBLISHERS=console        # print digests to the terminal instead of posting
TIMEZONE=Asia/Kolkata     # any IANA time zone name
```

`.env` holds secrets. It is git-ignored; keep it private (`chmod 600 .env`). Every setting is
documented in `.env.example`, and listed in [§13](#13-all-settings).

---

## 5. Try it locally (posts nothing)

```bash
ainews check-sources      # tests every enabled feed from this machine (OK / FAIL + item count)
ainews ingest             # fetch → clean → de-duplicate → tag → store    (prints new / dups / ok / failed)
ainews digest             # print today's digest
ainews stats              # database counts + last result per source
ainews weekly             # preview the weekly roundup
```

To keep test data out of the real database, put a scratch path in front of a command:
`DB_PATH=/tmp/test.db ainews ingest`.

Some sites block home connections (403 / 429). That's normal; check again from the server
([§15](#15-troubleshooting)).

---

## 6. Connect Telegram

1. **Create the bot:** in Telegram, message **@BotFather** → `/newbot` → copy the token into
   `TELEGRAM_BOT_TOKEN`. Never share or commit it (if it leaks: @BotFather → `/revoke`).
2. **Create a channel** and add the bot as an **Administrator** with *Post messages*.
3. **Channel id** → `TELEGRAM_CHANNEL_ID`:
   - Public channel: `@yourchannel`.
   - Private channel: post a message in it, then (before starting the bot) open
     `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy `channel_post.chat.id`
     (starts with `-100`).
   - It must be the **channel**, not the bot's own username.
4. **Your user id:** message **@userinfobot** → put the number in `TELEGRAM_ADMIN_IDS` (comma-separate
   several admins). This is *your* id, not the bot's id and not a phone number.
5. **Schedule:** set `TIMEZONE`, `DIGEST_TIME` (e.g. `08:00`) and `WEEKLY_ROUNDUP` (`sun 18:00`, or `off`).
6. **Switch to Telegram:** `PUBLISHERS=telegram`.
7. **Test one real post:** `ainews digest --post` (publishes, and marks those stories as posted).
8. **Run the bot:** `ainews run`, then send `/start`, `/help` and `/latest` to your bot.

Only **one copy** of the bot can run per token. A second copy causes
`Conflict: terminated by other getUpdates`.

**Channel description** (set by hand: Channel → Edit → Description), for example:
```
🤖 Your daily dose of AI news, simply explained.
☀️ Top stories every morning at 8 AM IST
🌍 From AI labs, tech media & governments worldwide
💬 Got a question? Ask @Ai_Vartha_Bot
```

---

## 7. Optional: AI model

Without an AI model the bot uses free extractive summaries and keyword replies. With one you get
better summaries, chat answers, translation and the weekly overview. Only `.env` changes; restart
the bot afterwards.

| Provider | `.env` | Key from | Default model |
|---|---|---|---|
| Gemini | `LLM_PROVIDER=gemini` · `GEMINI_API_KEY=…` | Google AI Studio → Get API key | `gemini-3.5-flash-lite` (free tier available) |
| Claude | `LLM_PROVIDER=anthropic` · `ANTHROPIC_API_KEY=…` | Claude Console | `claude-haiku-5-5` |
| OpenAI | `LLM_PROVIDER=openai` · `OPENAI_API_KEY=…` · `LLM_MODEL=…` | platform.openai.com | none: set `LLM_MODEL` |
| Groq | `LLM_PROVIDER=groq` · `GROQ_API_KEY=…` · `LLM_MODEL=…` | console.groq.com | none: set `LLM_MODEL` |
| Ollama (local) | `LLM_PROVIDER=ollama` · `LLM_MODEL=llama3.2` | no key (`ollama pull <model>` first) | none: set `LLM_MODEL` |

Leave `LLM_MODEL=` empty to use the default. `LLM_BASE_URL=` is only needed for a remote Ollama or a proxy.

**Test it:**
```bash
ainews check-llm      # summarises one stored story with the AI, next to the free summary; saves and posts nothing
```
A wrong key shows the provider's error here. In normal runs, any AI error falls back to the free
version and is logged as a warning.

**Chat limits:** `CHAT_DAILY_LIMIT_USER=30` and `CHAT_DAILY_LIMIT_TOTAL=300` AI answers per day.
They reset at midnight in `TIMEZONE`; restarts don't reset them. An answer slower than 45 s is
dropped and the user gets the normal keyword reply.

**Privacy:** user questions are sent to the chosen provider. On Gemini's free tier, Google may use
prompts to improve its products. `LLM_PROVIDER=none` turns the AI off.

---

## 8. Optional features

All of these are set in `.env`; restart the bot after a change.

| Feature | How to turn it on |
|---|---|
| **Breaking-news alerts** | `BREAKING_THRESHOLD=4.2` (about 3 alerts a week on real data), `BREAKING_MAX_PER_DAY=2`. Raise the threshold for fewer alerts; `0` = off. Alerted stories are left out of the daily digest |
| **Per-region channels** | Create a channel, add the bot as admin with *Post messages*, then `REGION_CHANNELS=in=@ai_vartha_india` (several: `in=@a,cn=@b`). Each gets its region's digest at `DIGEST_TIME`, before the main channel |
| **Weekly roundup** | `WEEKLY_ROUNDUP=sun 18:00` (default), or `off` |
| **Down alert** | Create a free check at healthchecks.io (period 1 hour, grace 30 minutes) and put its ping URL in `HEALTHCHECK_URL`. The bot pings after every successful fetch; if the pings stop, you get an email (or a Telegram message) |
| **Source-failure alerts** | `ALERT_AFTER_FAILURES=3`: admins get a message when a source fails this many times in a row |
| **Hacker News / arXiv** | Set `enabled: true` on `hn-ai` / `arxiv-cs-ai` in `config/sources.yaml` |
| **Backups** | Automatic after each daily digest into `data/backups/`; `BACKUP_KEEP=7` copies |

---

## 9. Run in production

### Option A: Ubuntu server with systemd (recommended)

```bash
# 1. copy the project to the server (from your machine)
scp -r ai-news-agent user@SERVER:~/

# 2. on the server: install to /opt/ai-news-agent, create user 'ainews', venv and systemd unit
cd ~/ai-news-agent
sudo bash deploy/install.sh

# 3. settings: token, channel, admin ids, TIMEZONE, DIGEST_TIME, PUBLISHERS=telegram, LLM key
sudo nano /opt/ai-news-agent/.env

# 4. check the feeds from the server, then do a dry run
sudo -u ainews env AINEWS_HOME=/opt/ai-news-agent /opt/ai-news-agent/.venv/bin/ainews check-sources
sudo -u ainews env AINEWS_HOME=/opt/ai-news-agent /opt/ai-news-agent/.venv/bin/ainews ingest
sudo -u ainews env AINEWS_HOME=/opt/ai-news-agent /opt/ai-news-agent/.venv/bin/ainews digest

# 5. go live and watch the log
sudo systemctl enable --now ainews
journalctl -u ainews -f
```

Then, in Telegram, send `/status` to the bot (as admin) and `/publish` once to confirm the channel post.

**Firewall:** the bot needs no inbound ports. Allow SSH only: `sudo ufw allow OpenSSH && sudo ufw enable`.
Use SSH keys and turn off password login.

The service runs as the unprivileged `ainews` user and can write only to `data/` and `logs/`.
It restarts automatically if it crashes.

### Option B: Docker

```bash
cd ai-news-agent
cp .env.example .env && nano .env
mkdir -p data logs && sudo chown 10001 data logs     # the container runs as user 10001
docker compose up -d --build
docker compose logs -f
```

`data/` and `logs/` are mounted from the host; `config/` is mounted read-only.

### What runs automatically

| When | What |
|---|---|
| Every `INGEST_INTERVAL_MIN` (60 min) | Fetch all sources → admin alerts → breaking alerts |
| Daily at `DIGEST_TIME` | Regional digests → main channel digest → prune + backup → private subscriptions. A failed digest is retried every 15 min, up to 3 times, then admins are alerted |
| `WEEKLY_ROUNDUP` (Sunday 18:00) | Weekly top 10 to the main channel |

After a restart, the first fetch waits until a full interval has passed since the last fetch, so
quick restarts don't hammer the news sites.

---

## 10. Using the bot

### For everyone

| Command | What it does |
|---|---|
| `/start` | Greeting with quick-start buttons |
| `/latest [region] [company]` | Top 8 stories now, with **More stories ▸**, 🌍 Region, 🏢 Company and 🔄 Refresh buttons. Example: `/latest in`, `/latest OpenAI`, `/latest cn Alibaba` |
| `/region [code\|all]` | Save a default region (alone: button picker) |
| `/company [name\|all]` | Save a default company (alone: button picker) |
| `/subscribe [region] [company]` | Private daily message at `DIGEST_TIME` with the top stories of the last 24 h (uses your saved filters unless given). Private chats only |
| `/unsubscribe` | Stop the daily message |
| `/language` | Headlines and summaries in English, हिन्दी or తెలుగు (needs an AI model; the channel stays English) |
| `/help` | How to use |
| `/regions` · `/companies` · `/sources` | Lists |

**Region codes:** `global` · `us` · `eu` · `uk` · `cn` · `in` · `jp` · `kr` · `me`

**Companies:** OpenAI, Anthropic, Google, Meta, Microsoft, NVIDIA, Amazon, Apple, xAI, Mistral,
DeepSeek, Alibaba, Baidu, Tencent, ByteDance, Huawei, Samsung, Hugging Face, Moonshot, Zhipu,
Reliance, Sarvam

**Plain messages (private chat):**
- With an AI model: ask anything about recent AI news, in any language. Answers come only from
  collected stories and end with **📰 Read more** links. Follow-up questions work.
- Without one: `news`, `latest`, a company (`OpenAI`) or a country (`India`) gets the matching
  stories; `hi` gets the greeting; `help` gets the help.

The channel is broadcast-only. Readers ask questions in the bot's private chat; the digest footer
links to it.

### For admins (ids in `TELEGRAM_ADMIN_IDS`)

| Command | What it does |
|---|---|
| `/status` | Database counts, today's AI calls / failures / tokens, top chat users by id (never message text), last fetch result per source |
| `/ingest` | Fetch all sources now |
| `/publish` | Publish the daily digest now |
| `/ban <user id>` | The bot ignores that user completely (`/ban` alone lists banned users). Admins can't be banned |
| `/unban <user id>` | Undo a ban |

Non-admins get no reply to admin commands.

---

## 11. Command-line reference

Run from `ai-news-agent/` with the venv active (or use the full path `.venv/bin/ainews`).

| Command | What it does |
|---|---|
| `ainews run` | Production mode: bot + scheduler (what systemd and Docker run) |
| `ainews ingest` | Fetch all sources once |
| `ainews digest` | Print a digest. Options: `--region cn`, `--company OpenAI`, `--unposted`, `--post` (publish and mark as posted) |
| `ainews weekly [--post]` | Print or publish the weekly roundup |
| `ainews check-sources [--all]` | Test every enabled feed (`--all`: disabled ones too). Changes no saved state. Exit code 1 if any fail |
| `ainews check-llm` | Test the AI provider on one stored story; saves and posts nothing |
| `ainews stats` | Article counts and last fetch result per source |
| `ainews backup` | Consistent database copy in `data/backups/` |
| `ainews prune` | Delete data older than 90 days |

---

## 12. Add or change news sources

No code needed for RSS/Atom feeds. Add one line to `ai-news-agent/config/sources.yaml`:

```yaml
- {id: my-source, name: My Source, type: rss, url: "https://example.com/feed", region: jp, kind: news, weight: 1.0, ai_filter: true}
```

Then run `ainews check-sources` and restart the bot.

| Field | Meaning |
|---|---|
| `id` | Unique short name (required) |
| `name` | Shown in Telegram (required) |
| `type` | `rss`, `atom`, `html` or `hn` (required) |
| `url` | Feed URL, or the listing page for `html` (required) |
| `region` | `global us eu uk cn in jp kr me` |
| `kind` | `news`, `company`, `policy` or `research`: decides the digest section and a score bonus |
| `weight` | 0.5–2.0 credibility multiplier (default 1.0) |
| `ai_filter` | `true` keeps only AI-related items (use for general news feeds) |
| `companies` | Always tag these companies (e.g. `[OpenAI]` for OpenAI's blog) |
| `max_items` | Items per fetch (default 30) |
| `text_from` | `summary` (default) or `content`, if a feed's summary field is junk |
| `enabled` | `true` / `false` |
| `link_selector`, `url_contains` | `html` sources only: CSS selector for article links, and a URL filter |

Tips:
- If an outlet also carries world news, set `region: global`; region keywords then tag only its local stories.
- Feed URLs change. Re-run `ainews check-sources` regularly, especially on the server.
- A new source **type** (an API, for example) needs a small fetcher class in `src/ainews/fetchers/`, registered in `fetchers/__init__.py`.

---

## 13. All settings

All settings live in `ai-news-agent/.env`. Defaults are in brackets.

| Setting | Meaning |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather |
| `TELEGRAM_CHANNEL_ID` | `@channel` or `-100…` id of the main channel |
| `TELEGRAM_ADMIN_IDS` | Comma-separated numeric user ids of admins |
| `TIMEZONE` [`UTC`] | IANA name, e.g. `Asia/Kolkata`, `Europe/London` |
| `DIGEST_TIME` [`08:00`] | Daily digest time (24 h, in `TIMEZONE`) |
| `WEEKLY_ROUNDUP` [`sun 18:00`] | Day and time of the weekly roundup, or `off` |
| `INGEST_INTERVAL_MIN` [`60`] | Minutes between fetches |
| `DIGEST_SIZE` [`12`] | Stories in the channel digest |
| `LOOKBACK_HOURS` [`30`] | How far back the channel digest looks |
| `MAX_ITEM_AGE_HOURS` [`72`] | Older items are ignored when fetching |
| `PER_SOURCE_CAP` [`3`] | Max stories per source in one digest |
| `DEDUPE_THRESHOLD` [`82`] | 0–100: higher = stricter duplicate matching |
| `BREAKING_THRESHOLD` [`0` = off] | Score needed for a breaking alert (example: `4.2`) |
| `BREAKING_MAX_PER_DAY` [`3`] | Max breaking alerts per rolling 24 h |
| `REGION_CHANNELS` [empty] | `cn=@ai_news_cn,in=@ai_news_in` |
| `PUBLISHERS` [`console`] | `telegram`, `console`, or both (comma-separated) |
| `LLM_PROVIDER` [`none`] | `none`, `gemini`, `anthropic`, `openai`, `groq` or `ollama` |
| `GEMINI_API_KEY` · `ANTHROPIC_API_KEY` · `OPENAI_API_KEY` · `GROQ_API_KEY` | Only the chosen provider's key is needed |
| `LLM_MODEL` [provider default] | Model name |
| `LLM_BASE_URL` [provider default] | Only for a remote Ollama or a proxy |
| `CHAT_DAILY_LIMIT_USER` [`30`] · `CHAT_DAILY_LIMIT_TOTAL` [`300`] | AI answers per day |
| `ALERT_AFTER_FAILURES` [`3`] | Alert admins after this many failures in a row of one source |
| `HEALTHCHECK_URL` [empty] | Pinged after each successful fetch |
| `BACKUP_KEEP` [`7`] | Database backups kept |
| `USER_AGENT` | Sent to news sites; put a way to contact you in it |
| `HTTP_MIN_INTERVAL` [`1.0`] | Seconds between requests to the same site |
| `DB_PATH` [`data/ainews.db`] · `SOURCES_FILE` [`config/sources.yaml`] · `LOG_DIR` [`logs`] | Paths, relative to the project folder |

`.env.example` ships with the recommended values (for example `PUBLISHERS=telegram` and
`BREAKING_THRESHOLD=4.2`). The brackets above are what the code uses when a setting is missing.

---

## 14. Maintenance

| Task | How |
|---|---|
| Watch the log | `journalctl -u ainews -f` (Docker: `docker compose logs -f`), or `ai-news-agent/logs/ainews.log` |
| Health at a glance | `/status` in Telegram, or `ainews stats` |
| Restart after changing `.env` or sources | `sudo systemctl restart ainews` (Docker: `docker compose restart`) |
| Update the code | `git pull` (or copy again), `sudo bash deploy/install.sh` (keeps `.env` and `data/`), `sudo systemctl restart ainews` |
| Update dependencies | `/opt/ai-news-agent/.venv/bin/pip install -U -r requirements.txt`, then restart |
| Backups | Automatic daily in `data/backups/`; manual: `ainews backup` |
| Restore a backup | Stop the service, delete `data/ainews.db-wal` and `data/ainews.db-shm` if present, copy a backup over `data/ainews.db`, start the service |
| Rotate a leaked bot token | @BotFather → `/revoke`, put the new token in `.env`, restart |

---

## 15. Troubleshooting

| Symptom | Fix |
|---|---|
| `check-sources` shows 403 / 429 | The site blocks bots or rate-limits. Try from the server; otherwise find another feed URL or set `enabled: false` |
| `check-sources` shows 404 / 410 | The feed moved or was removed; find the new URL |
| Nothing posted | `ainews stats`; check `PUBLISHERS=telegram`, that the bot is a channel admin with *Post messages*, and `TELEGRAM_CHANNEL_ID` |
| `Conflict: terminated by other getUpdates` | Two copies are running with one token; stop the other |
| Wrong posting time | Set `TIMEZONE` (IANA name), `DIGEST_TIME` and `WEEKLY_ROUNDUP` |
| Off-topic stories | Add `ai_filter: true` to that source, or lower its `weight` |
| Different stories merged | Raise `DEDUPE_THRESHOLD` (e.g. 88) |
| Same story appears twice | Lower `DEDUPE_THRESHOLD` (e.g. 75) |
| AI not used | `ainews check-llm`; check `LLM_PROVIDER`, the matching key, and `LLM_MODEL` for OpenAI / Groq / Ollama. The startup log says why it was turned off |
| `/language` shows English | Translation needs an AI model |
| `/latest` says "Nothing matching yet" | Run `ainews ingest`, or clear saved filters with `/region all` and `/company all` |
| `t.me/...` links don't open | Some ISPs block `t.me`; use `https://telegram.me/<name>` or search `@name` in Telegram |
| Posts not visible on other phones | People must **join** the channel; new public channels can take hours to appear in search |
| Posts disappear after a day | Channel → Edit → Auto-delete messages → Off |
| `No module named ainews` / `ainews: command not found` | Activate the venv and run `pip install -e .` in `ai-news-agent/` |
| Bot doesn't reply | It's stopped: check `systemctl status ainews`. Messages sent meanwhile are answered when it's back (Telegram keeps them up to 24 h) |

---

## 16. Project layout

```
ai-varta/
├── README.md                 this file
└── ai-news-agent/
    ├── config/sources.yaml   news sources (one line each)
    ├── .env.example          all settings, documented
    ├── deploy/               install.sh + hardened systemd unit
    ├── Dockerfile, docker-compose.yml
    ├── data/                 SQLite database + backups (not in git)
    ├── logs/                 rotating log files (not in git)
    ├── docs/                 project documentation (see below)
    ├── src/ainews/
    │   ├── __main__.py       command line (9 commands)
    │   ├── bot.py            Telegram bot: commands, buttons, chat, scheduled jobs
    │   ├── pipeline.py       fetch → clean → de-duplicate → tag → store; ranking; publishing
    │   ├── fetchers/         rss, html (robots.txt aware), hn
    │   ├── normalize.py      clean text, canonical URLs
    │   ├── dedupe.py         fuzzy headline matching
    │   ├── tagging.py        companies, regions, topics, tone, score
    │   ├── summarizer.py     free summaries + 5 AI providers with fallback
    │   ├── chat.py           AI answers from stored stories, with source links
    │   ├── translate.py      Hindi / Telugu translation with checks + cache
    │   ├── digest.py         Telegram message formatting
    │   ├── weekly.py         weekly roundup
    │   ├── publishers/       telegram, console
    │   ├── db.py             SQLite storage (11 tables)
    │   └── config.py         settings + source validation
    └── tests/                192 offline tests
```

**Tech stack:** Python 3.11+, python-telegram-bot (with its job scheduler), httpx, feedparser,
BeautifulSoup + lxml, rapidfuzz, tenacity, PyYAML, python-dotenv, SQLite, and optionally the
`anthropic` SDK. Testing with pytest.

---

## 17. Roadmap

**Next**
- Deploy to an Ubuntu server and run `check-sources` there.
- Set up the health-check alert and check the bot on Android and iPhone.
- After a week of real digests: check that at least 80 % of stories are worth reading, then tune
  source weights, keywords, `DEDUPE_THRESHOLD` and `BREAKING_THRESHOLD`.

**Later, only if readers ask for it**
- More languages (Tamil, Kannada, Bengali…)
- Topic subscriptions (`/subscribe policy`)
- Smarter duplicate merging with embeddings ("covered by 5 sources")
- Non-English sources (Japanese, Chinese, Korean sites) using the existing translation
- AI-based tagging, if rule-based relevance stays below 80 %
- Searchable archive web page (would need a web server)
- PostgreSQL, only at thousands of users

**Known limitations**
- Some feeds block bots from home connections (403/429/timeouts); six were replaced on 2026-12-14. Run `ainews check-sources` from the server.
- Tagging is rule-based (regex), so it can mislabel a story. It's a ranking aid, not ground truth.
- Japan and Korea coverage is still thin, because only English-language sources are used.

---

## 18. Documentation

| Document | What's in it |
|---|---|
| [PROJECT_GUIDE.md](ai-news-agent/docs/PROJECT_GUIDE.md) | **Complete explanation:** architecture, full flow, every command, database, important code, libraries and why each was chosen, concepts |
| [SETUP_GUIDE.md](ai-news-agent/docs/SETUP_GUIDE.md) | Setup, Telegram, deployment, troubleshooting in more detail |
| [ARCHITECTURE.md](ai-news-agent/docs/ARCHITECTURE.md) | Design, data flow, code map |
| [PROJECT_STATE.md](ai-news-agent/docs/PROJECT_STATE.md) | Roadmap, measured results, session log, future scope |
| [LEARNING_LOG.md](ai-news-agent/docs/LEARNING_LOG.md) | Concepts and lessons from real bugs |
| [implementation.md](ai-news-agent/docs/implementation.md) | Implementation plan, security, how to extend |
| [scope.md](ai-news-agent/docs/scope.md) | Requirements and success criteria |
| [AGENTS.md](ai-news-agent/docs/AGENTS.md) | Rules for AI coding agents working on this repo |
