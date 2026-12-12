# SETUP_GUIDE.md — AI Varta

Tested on: Windows WSL2 (Linux 6.18), Python 3.12.3. Python 3.11+ is required.
Production target: one Ubuntu 22.04/24.04 server.

## 1. Local setup ✅ (verified 2026-12-04)

### 1.1 Python environment
```bash
cd ~/ai-varta/ai-news-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt     # app deps + pytest
pip install -e .                        # installs the `ainews` command
```

### 1.2 Settings
```bash
cp .env.example .env
nano .env        # for local testing set: PUBLISHERS=console
```
`.env` is gitignored. Every setting is documented in `.env.example`.

### 1.3 Tests
```bash
pytest -q        # expected: 29 passed
```

### 1.4 Check the feeds
```bash
ainews check-sources          # enabled sources only
ainews check-sources --all    # include disabled ones
```
This uses a throwaway in-memory database, so it doesn't change any saved state. On 2026-12-04, from a WSL laptop, 15 of 20 worked after two URL fixes (12 of the 17 enabled) (see `PROJECT_STATE.md`). Fix the URL of a failing source, or set `enabled: false` in `config/sources.yaml`.

### 1.5 Dry run (posts nothing)
```bash
ainews ingest        # fetch → dedupe → tag → store   (prints new / dups / ok / failed)
ainews digest        # print today's digest to the terminal
ainews stats         # database counts + last fetch result per source
```
To keep test data out of the real database, add a scratch path in front of the command, e.g. `DB_PATH=/tmp/test.db ainews ingest`.

## 2. Telegram setup ✅ (done 2026-12-04: bot @Ai_Vartha_Bot, channel @ai_vartha_news)
1. In Telegram, talk to **@BotFather** → `/newbot` → copy the token into `TELEGRAM_BOT_TOKEN` in `.env`. Never paste it in chat or commit it.
2. Create a channel and add the bot as **Administrator** with *Post messages*.
3. Channel id: `@yourchannel` for a public channel. For a private channel, post a message in it, open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser (before starting the bot), and copy `channel_post.chat.id` (it starts with `-100`).
4. Your numeric user id: message **@userinfobot** → put it in `TELEGRAM_ADMIN_IDS`.
5. Set `PUBLISHERS=telegram`, `TIMEZONE` (e.g. `Asia/Kolkata`), `DIGEST_TIME` (e.g. `08:00`) and `WEEKLY_ROUNDUP` (default `sun 18:00`; `off` to disable). Preview the weekly post any time with `ainews weekly`.
6. Test one real post: `ainews digest --post` (publishes, and marks those stories as posted).
7. Run the bot locally: `ainews run`, then send `/help` and `/latest` to the bot.

### 2.1 Channel description (set by hand in Telegram)
Channel → Edit → Description (max 255 characters). Suggested text:
```
🤖 Your daily dose of AI news, simply explained.

☀️ Top stories every morning at 8 AM IST
🌍 From AI labs, tech media & governments worldwide

💬 Got a question? Ask @Ai_Vartha_Bot
```
The channel is broadcast-only: members can't post, and commands typed in the channel are ignored. Questions go to the bot's private chat (the digest footer links it). Until the bot runs 24/7 on a server, the 8 AM line is a promise only if the laptop bot is running at 08:00.

**Links:** some Indian ISPs block or redirect `t.me` (on this network it resolved to an ISP address, not Telegram's 149.154.x.x). Share **`https://telegram.me/<channel>`** instead, or the `@username` to search in the app. The bot is unaffected: it uses `api.telegram.org`.

**`TELEGRAM_CHANNEL_ID` must be the channel, not the bot.** Setting it to the bot's own `@username` makes posting fail. `TELEGRAM_ADMIN_IDS` is *your* user id (from @userinfobot), not the bot's id (the bot id is the number before `:` in the token) and not a phone number.

Only one copy of the bot may run per token. A second copy causes `Conflict: terminated by other getUpdates`.

## 3. Server deployment 📐 (not done yet)
```bash
# from your machine
scp -r ai-news-agent user@SERVER:~/
# on the server
cd ~/ai-news-agent
sudo bash deploy/install.sh              # → /opt/ai-news-agent, user 'ainews', venv, systemd unit
sudo nano /opt/ai-news-agent/.env        # token, channel, admin ids, TIMEZONE, DIGEST_TIME, PUBLISHERS=telegram
sudo -u ainews env AINEWS_HOME=/opt/ai-news-agent /opt/ai-news-agent/.venv/bin/ainews check-sources
sudo systemctl enable --now ainews
journalctl -u ainews -f
```
Firewall: `sudo ufw allow OpenSSH && sudo ufw enable`. The bot needs no inbound ports.

**Docker alternative:**
```bash
cp .env.example .env && mkdir -p data logs && sudo chown 10001 data logs
docker compose up -d --build
```

## 4. Optional features (all in `.env`)
| Feature | Setting |
|---|---|
| LLM summaries | `LLM_PROVIDER=gemini` + `GEMINI_API_KEY=…` (or `anthropic` + `ANTHROPIC_API_KEY`, `openai`, `groq`, `ollama`); `LLM_MODEL=` empty = provider default. Test with `ainews check-llm` (see §4a) |
| Breaking alerts | `BREAKING_THRESHOLD=5.5`, `BREAKING_MAX_PER_DAY=3` |
| Per-region channels | `REGION_CHANNELS=cn=@ai_news_cn,in=@ai_news_in` |
| Down alert | `HEALTHCHECK_URL=` (healthchecks.io or an Uptime Kuma push URL); see §4c |
| Hacker News / arXiv | `enabled: true` on `hn-ai` / `arxiv-cs-ai` in `sources.yaml` |

### 4a. LLM summaries: switching providers
Only `.env` changes; restart the bot afterwards. Leave `LLM_MODEL=` empty unless you want a specific model.

| Provider | `.env` lines | Key from | Notes |
|---|---|---|---|
| Gemini | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY=…` | Google AI Studio → Get API key | default `gemini-3.5-flash-lite`; free tier exists (Google may use free-tier prompts to improve products; public news only here) |
| Claude | `LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY=…` | Claude Console (`ant auth login`, or create a key) | default `claude-haiku-5-5`; uses the `anthropic` SDK (in requirements.txt) |
| OpenAI | `LLM_PROVIDER=openai`, `OPENAI_API_KEY=…`, `LLM_MODEL=<model>` | platform.openai.com | no default model: set one |
| Groq | `LLM_PROVIDER=groq`, `GROQ_API_KEY=…`, `LLM_MODEL=<model>` | console.groq.com | no default model: set one from Groq's current list |
| Ollama (local) | `LLM_PROVIDER=ollama`, `LLM_MODEL=llama3.2` (`LLM_BASE_URL=` for another machine) | none | run `ollama pull <model>` first; slow on CPU |

`ainews check-llm` summarises one stored story with the chosen provider, prints it next to the free summary with the time taken, and saves/posts nothing. A wrong key shows the provider's error there. In normal runs any LLM error falls back to the free summary (logged as a warning). Summaries already in the database are kept; only new stories get LLM summaries.

### 4b. LLM chat
With an LLM configured, plain-text questions in a private chat with the bot get conversational answers built from the stored stories, with source links. Daily caps: `CHAT_DAILY_LIMIT_USER=30`, `CHAT_DAILY_LIMIT_TOTAL=300` (in `.env`; reset at midnight in `TIMEZONE`; saved in the database, so a restart doesn't reset them). An answer slower than 45 s is dropped and the user gets the normal keyword reply.

**Watching use and abuse (admin):** `/status` shows today's AI calls, failures, tokens and the top chat users by id (never message text). `/ban <id>` makes the bot ignore that user completely; `/unban <id>` undoes it; `/ban` alone lists banned ids. Admins can't be banned. `LLM_PROVIDER=none` turns it off (keyword replies only). User messages are sent to the LLM provider (on Gemini's free tier, Google may use them to improve its products).

### 4b2. Breaking alerts and regional channels
- **Breaking alerts** are on: `BREAKING_THRESHOLD=4.2`, `BREAKING_MAX_PER_DAY=2` (measured on a week of real data: ~3 alerts a week, e.g. a major model launch or a new AI bill). Raise the threshold for fewer alerts; `0` turns them off.
- **Regional channels** (e.g. an India-only digest): create a public channel in Telegram (e.g. `@ai_vartha_india`), add the bot as an **admin with "Post messages"**, then set `REGION_CHANNELS=in=@ai_vartha_india` in `.env` (several: `in=@a,cn=@b`) and restart. Each gets its region's digest at `DIGEST_TIME`, before the main channel. Region codes: `/regions`.

### 4c. When the bot is offline
- **Users:** the bot's description (shown before Start) says that if it doesn't reply it is briefly offline and will answer when back. Messages sent while it is down are kept by Telegram (up to 24 h) and answered after a restart, with one "Sorry for the slow reply, I was offline" note per chat.
- **You (alert):** create a free check at healthchecks.io → Period **1 hour**, Grace **30 minutes** → copy the ping URL into `HEALTHCHECK_URL=` → restart. The bot pings after every hourly fetch; if pings stop, healthchecks.io emails you (it can also message you on Telegram: Integrations → Telegram).
- A bot cannot reply while its program is stopped; nothing on Telegram's side can send an automatic "I'm down" message. The 08:00 digest is skipped if the bot is not running at 08:00.

## 5. Add a news source (no code)
Tip: if an outlet also republishes world wire news, set `region: global`; the region keywords in `tagging.py` then tag only its local stories.

Append one line to `config/sources.yaml`:
```yaml
- {id: my-source, name: My Source, type: rss, url: "https://example.com/feed", region: jp, kind: news, weight: 1.0, ai_filter: true}
```
Then run `ainews check-sources` and restart the bot. Use `ai_filter: true` for feeds that aren't only about AI.
If a feed's summaries look like image descriptions or junk, add `text_from: content` to read the entry's content field instead (used by `google-ai`).

## 6. Troubleshooting
| Symptom | Fix |
|---|---|
| `check-sources` shows 403 / 429 | The site blocks bots or rate-limits. Try again from the server; otherwise find another feed URL or disable the source |
| `check-sources` shows 410 Gone | The feed was removed; find the new URL |
| Off-topic stories in the digest | Add `ai_filter: true` to that source or lower its `weight` |
| Different stories merged | Raise `DEDUPE_THRESHOLD` (e.g. 88) |
| Same story appears twice | Lower `DEDUPE_THRESHOLD` (e.g. 75) |
| Nothing posted | `ainews stats`; check `PUBLISHERS=telegram`, that the bot is a channel admin, and `TELEGRAM_CHANNEL_ID` |
| Wrong posting time | Set `TIMEZONE` (IANA name) and `DIGEST_TIME` |
| Channel link `t.me/...` doesn't open | ISP blocks `t.me`: use `https://telegram.me/<channel>` or search `@<channel>` in Telegram |
| Posts not visible on other phones | They must **join** the channel; new public channels can take hours to appear in search |
| Posts disappear after a day | Channel auto-delete is on: Channel → Edit → Auto-delete messages → Off |
| `No module named ainews` | Activate the venv and run `pip install -e .` from `ai-news-agent/` |
