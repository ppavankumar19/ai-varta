# AI News → Telegram

Python agent that collects AI news from company blogs, AI outlets, regional media and government feeds
(US, EU, UK, China, India, global), removes duplicates, ranks and summarises stories, and posts a compact
**daily digest to a Telegram channel**. The same bot answers `/latest cn`, `/latest OpenAI`, etc.

- Docs: [`docs/scope.md`](docs/scope.md) (goals, sources, phases) · [`docs/implementation.md`](docs/implementation.md) (architecture, deployment, security, extension)
- Free by default (RSS + extractive summaries); optional LLM summaries.
- One process, SQLite, no open ports.
- Phase 2 included: breaking-news alerts, per-region channels, Hacker News source, daily DB backups, Docker.

## Quickstart (local test, 5 minutes)
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
cp .env.example .env            # leave PUBLISHERS=console for now (edit the line)
ainews check-sources            # which feeds work from this machine?
ainews ingest                   # fetch + dedupe + tag + store
ainews digest                   # print the digest
pytest -q                       # optional: pip install -r requirements-dev.txt first
```

## Telegram setup
1. Talk to **@BotFather** → `/newbot` → copy the token into `TELEGRAM_BOT_TOKEN`.
2. Create a channel; add the bot as **Administrator** with *Post messages*. Set `TELEGRAM_CHANNEL_ID=@yourchannel`
   (private channel: use the numeric `-100…` id, see implementation.md §4).
3. Message **@userinfobot** to get your numeric id → `TELEGRAM_ADMIN_IDS`.
4. Set `PUBLISHERS=telegram`, `TIMEZONE`, `DIGEST_TIME` in `.env`.
5. Test posting: `ainews digest --post` (publishes and marks stories as posted).

## Run in production (Ubuntu server)
```bash
sudo bash deploy/install.sh          # → /opt/ai-news-agent, user 'ainews', venv, systemd unit
sudo nano /opt/ai-news-agent/.env
sudo systemctl enable --now ainews
journalctl -u ainews -f
```
Full step-by-step (including verification and firewall) is in [`docs/implementation.md`](docs/implementation.md) §5.

## Commands
| CLI | What it does |
|---|---|
| `ainews run` | bot + hourly ingest + daily digest (what systemd runs) |
| `ainews ingest` | fetch all sources once |
| `ainews digest [--region cn] [--company OpenAI] [--unposted] [--post]` | print or publish a digest |
| `ainews weekly [--post]` | print or publish the weekly roundup (top 10 of 7 days + short AI overview) |
| `ainews check-sources [--all]` | test every feed (run this after editing sources) |
| `ainews check-llm` | test the LLM provider on one stored story (saves and posts nothing) |
| `ainews backup` | consistent DB copy in `data/backups/` (also automatic after each daily digest) |
| `ainews stats` / `ainews prune` | health overview / delete data older than 90 days |

| Telegram | |
|---|---|
| `/latest [region] [company]` | top 8 stories now, with **More stories ▸** (next 8, up to 40) and 🌍 Region · 🏢 Company · 🔄 Refresh buttons |
| `/region cn` · `/company OpenAI` · `/region all` | save default filters (`/region` or `/company` alone shows a button picker) |
| `/start` | greeting with quick-start buttons |
| plain text (private chat) | with an LLM: any question ("what did Google announce?") → short answer with source links, follow-ups and any language; without: `news` · `OpenAI` · `India` → latest stories. `hi` → greeting |
| `/subscribe [region] [company]` · `/unsubscribe` | private daily message at `DIGEST_TIME` with the top stories of the last 24 h (uses your saved /region and /company unless given) |
| `/language` | headlines and summaries in English, हिन्दी or తెలుగు (AI-translated once per story, cached; channel stays English) |
| `/help` | how to use (the `/` menu shows /latest, /region, /company, /subscribe, /language, /help) |
| `/regions` `/companies` `/sources` | lists (still work; listed under "More" in /help) |
| `/status` `/ingest` `/publish` | admin only (`/status` also shows today's AI calls, tokens and top chat users) |
| `/ban <id>` `/unban <id>` | admin only: the bot ignores a banned user; `/ban` alone lists them |

## Phase 2 features: delivery & operations (all opt-in via `.env`)
- **Breaking alerts:** `BREAKING_THRESHOLD=5.5`, `BREAKING_MAX_PER_DAY=3` – fresh high-scoring stories are posted right after an ingest; they are then left out of the daily digest.
- **Per-region channels:** `REGION_CHANNELS=cn=@ai_news_cn,in=@ai_news_in` – extra daily digests filtered by region (bot must be admin in each channel). The main digest is unaffected.
- **Hacker News:** set `enabled: true` on `hn-ai` in `sources.yaml` (type `hn`).
- **Backups:** automatic after each digest into `data/backups/` (`BACKUP_KEEP=7`).
- **Docker:** `cp .env.example .env && mkdir -p data logs && sudo chown 10001 data logs && docker compose up -d --build`.

## Phase 2: interactive bot & AI (built 2026-12-12)
- **Easy to use:** welcome by first name with 3 buttons (max 2 per row, so labels fit on phones); `/` menu of 6 (`/latest`, `/region`, `/company`, `/subscribe`, `/language`, `/help`); region/company buttons under every `/latest`; plain words work (`news`, `India`, `what can u do`).
- **Clearer digest:** 🔥 Top stories first, then Launches → Policy → Research → Industry; numbered, linked headlines with source and age. The channel post ends with "Ask @Ai_Vartha_Bot".
- **AI summaries + chat (optional):** `LLM_PROVIDER=gemini` + `GEMINI_API_KEY` (or `anthropic`, `openai`, `groq`, `ollama`). Questions in a private chat get short answers from the collected stories, with source links, in the user's language. Limits: `CHAT_DAILY_LIMIT_USER=30`, `CHAT_DAILY_LIMIT_TOTAL=300`. Test: `ainews check-llm`. Details: `docs/SETUP_GUIDE.md` §4a–4b.

## What's next
Deploy to a server, then tune with a week of real data. Future ideas (more languages, topic subscriptions, smarter duplicate merging, an archive page) are listed in `docs/PROJECT_STATE.md` → Future scope and are built only if readers ask.

## Add a source (no code)
Append to `config/sources.yaml`:
```yaml
- {id: my-source, name: My Source, type: rss, url: "https://example.com/feed", region: jp, kind: news, weight: 1.0, ai_filter: true}
```
then `ainews check-sources` and restart the service. For API-based sources or new delivery channels see
implementation.md §7.

## Settings
Everything is in `.env` (see `.env.example`): schedule, digest size, dedupe strictness, LLM on/off, alert thresholds, health-check URL.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `check-sources` FAIL for a feed | URL changed or blocked; find the new feed URL or set `enabled: false` |
| Nothing posted | `ainews stats`; check `PUBLISHERS=telegram`, bot is channel admin, `TELEGRAM_CHANNEL_ID` correct |
| `Conflict: terminated by other getUpdates` | Two instances share one token; stop the other |
| Digest has off-topic items | Add `ai_filter: true` to that source or lower its `weight` |
| Different stories merged | Raise `DEDUPE_THRESHOLD` (e.g. 88) |
| Same story appears twice | Lower `DEDUPE_THRESHOLD` (e.g. 75) |
| Wrong posting time | Set `TIMEZONE` (IANA name), `DIGEST_TIME` and `WEEKLY_ROUNDUP` (`sun 18:00` or `off`) |
