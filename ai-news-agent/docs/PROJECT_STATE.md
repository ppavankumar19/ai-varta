# PROJECT_STATE — AI Varta

_Last updated: 2026-12-12_

## Current phase
**Phase 2 complete on the laptop; not deployed yet.** Everything planned for Phase 2, plus most of the old Phase 3 list, is built, tested (192 tests) and pushed to branch `fix/cleanup-and-bugfixes` on GitHub (`main` untouched). Telegram is live (bot @Ai_Vartha_Bot, channel @ai_vartha_news); Gemini is the LLM. The bot only runs while the laptop runs `ainews run`, so the 08:00 digest, the Sunday roundup and breaking alerts have not yet run on their own. **Next: server deploy.**

## Roadmap
- [x] **P1** Fetchers (RSS/Atom, HTML, HN), normalization, exact + fuzzy dedupe, tagging and scoring, extractive summaries, SQLite, daily digest, bot commands, retries, failure alerts, systemd unit (initial commit `1a7e58e`)
- [x] **P2 (code)** Breaking alerts, per-region channels, HN source, daily DB backups, Dockerfile, optional Claude summaries, healthcheck ping (initial commit)
- [x] **Cleanup 2026-12-04** Removed 3× duplicated project copies; fixed 6 bugs; live feed check; 14 regression tests; project docs (this file and its siblings)
- [x] **Build 2026-12-04** Local venv + console-only `.env`; real database collecting (124 stories, 17 sources); 3 India sources added; Anthropic scraper enabled (headline + readable-date parsing); 37 tests
- [x] **P0 Setup** Telegram bot @Ai_Vartha_Bot, public channel @ai_vartha_news, `.env` filled; **first digest posted 2026-12-04** (12 stories, 2 messages, publicly visible)
- [x] **P2 interactive bot & AI (2026-12-12)** interactive bot (welcome by first name, inline buttons for region/company, plain-text replies with chat shorthand, short `/` menu, short help) · clearer digest (Top stories → Launches → Policy → Research → Industry, numbered linked headlines, story age) · switchable LLM provider (`LLM_PROVIDER=gemini|anthropic|openai|groq|ollama`, Gemini active) for summaries · LLM chat grounded in stored stories (source links, per-chat memory, any language, daily limits, keyword fallback) · channel footer pointing readers to the bot. 137 tests; Gemini live-tested (summaries 1.2 s, chat 1–2.4 s). Live Telegram check of the newest changes pending
- [x] **Batch B (2026-12-12, owner asked)** Red-team run against real Gemini (15 attacks, all blocked; 2 fixes); `/ban` `/unban`; daily chat limits saved in the DB; AI usage in `/status`; 45 s answer deadline
- [ ] **P1 exit** Server deploy; `check-sources` on the server; 3 automatic daily digests in a row with no duplicates
- [x] **Batch C (2026-12-12)** 6 new sources (SCMP, Japan Today, Nikkei Asia, BusinessKorea, Wamda, YourStory): 29 sources, 27 enabled; region keywords include home-market companies; topic hashtags need the headline or 2 mentions; no-hype summary rule
- [ ] **P2 (data-driven, needs the server)** After a week of real output: tune weights / keywords / `DEDUPE_THRESHOLD`; ≥80% relevance in a spot check
- [x] **Batch A (2026-12-12)** Offline handling: bot description and About line say it may be briefly offline; messages and button taps from downtime answered after a restart; down alert via `HEALTHCHECK_URL` (owner to create the check)
- [x] **Batch D (2026-12-12)** More stories ▸ paging · weekly Sunday roundup (`WEEKLY_ROUNDUP`) · `/subscribe` daily private digest · breaking alerts on (`BREAKING_THRESHOLD=4.2`, max 2/day) · regional channels documented (owner creates channels)
- [x] **Batch E (2026-12-12)** `/language`: English, Hindi, Telugu (AI translation, cached, script check)
- [x] **Fixes from owner testing (2026-12-12)** 2 buttons per row on phones · AI answers without [1] citations (Read more list) · `/language` in the menu · `/latest` widens empty saved filters · no re-fetch on restart · no bold ALL-CAPS lines (Android overflow)
- [x] **Pushed (2026-12-12)** branch force-pushed with lease after removing the AI trailer from history
- [ ] **P3 (future scope)** see "Future scope" below

## Next action
1. **Owner:** server deploy (`SETUP_GUIDE.md` §3): a small Ubuntu VPS with SSH, `.env` copied by the owner (keys never through chat).
2. On the server: `ainews check-sources`; disable or replace anything that fails there (all 27 enabled pass from the laptop since 2026-12-14).
3. **Owner:** healthchecks.io check → `HEALTHCHECK_URL` (§4c); channel description (§2.1); optional regional channels (§4b2).
4. Live check in Telegram on Android and iPhone: `/start`, `/latest` → More, a question, `/subscribe`, `/language`, the Sunday roundup.
5. After ~7 days of digests: relevance spot check (≥80%), tune weights / keywords / `DEDUPE_THRESHOLD` / `BREAKING_THRESHOLD`.
6. Decide later whether to open a PR from the branch into `main` (only when the owner asks).

**Waiting on the owner:** a server (Ubuntu) with SSH access.

## Future scope
_Agreed order (2026-12-12): deploy first, tune with real data, then build only what readers ask for. The owner's rule stands: no new features unless asked; keep the interface simple._

**1. Now — run it for real**
- Server deploy; `check-sources` from the server; health alert; live check on several phones.

**2. After 1–2 weeks of real data**
- Ranking: ≥80% of digest stories worth reading in a spot check; adjust source weights and keywords.
- Breaking alerts: check that 4.2 gives the right number (measured ~3/week on the week to 2026-12-12).
- Replace sources that stay blocked; Japan and Korea coverage is still thin in English (2–3 Japanese stories per fetch).
- Watch `/status`: AI calls, failures, tokens; check the Gemini free-tier limits are enough.

**3. Growth — only if readers ask**
| Idea | What it gives | Effort |
|---|---|---|
| More languages (Tamil, Kannada, Bengali…) | One line each in `translate.py` (+ script range) and a live quality check | Small |
| Regional channels (e.g. India-only) | Already built: create the channel, set `REGION_CHANNELS` | Settings |
| Topic subscriptions (`/subscribe policy`) | Follow a topic, not only a region or company | Small |
| Smarter duplicate merging (embeddings) | One story from 5 outlets shows once, "covered by 5 sources" | Medium |
| Non-English sources (JP/CN/KR sites) | Much better regional coverage using the existing translation | Medium |
| LLM-based tagging / ranking | Only if rule-based relevance stays below 80% | Medium |
| Searchable archive / web page | Past digests online; needs a web server and an open port | Large |
| Postgres | Only at thousands of users; SQLite is fine now | Large |

**4. Reach (not code)**
- Grow the channel (pinned "how to use" post, LinkedIn / X / WhatsApp, consistent posting time); ask readers after a month what they want; portfolio write-up or demo video.

**Skipped by owner decision (2026-12-12):** web dashboard, embeddings dedupe and Postgres before deploy.

## Measured results (2026-12-04, WSL laptop)
| Check | Result |
|---|---|
| Unit + integration tests | **29 passed** (15 original + 14 new), ~4 s |
| Lint (pyflakes) on `src/` and new tests | clean |
| `check-sources --all` | **13 / 20 OK** at first; **15 / 20** after fixing the microsoft-ai and arxiv URLs (12 of 17 enabled) |
| Live ingest | 83 new stories from 12 sources, 0 duplicates on the first run |
| Second ingest right after | `new=0` (exact dedupe and ETag/304 work) |
| Live digest | 12 stories, all AI-related after the GOV.UK `ai_filter` fix (before: 3 of 12 off-topic) |
| Build run (real DB, 21 enabled sources) | `check-sources`: **17 / 21 enabled OK**; ingest **124 new**, 1 duplicate merged; India digest 9 stories from 3 sources |
| Tests | **37 passed** (8 new: card-style HTML pages, date parsing) |

### Measured results (2026-12-12, Phase 2)
| Check | Result |
|---|---|
| Tests | **137 passed** after the interactive bot; **192 passed** (~6 s, no network) at the end of the day |
| Red-team, real Gemini (15 attacks) | all blocked; 2 issues fixed (citations on refusals, one 491 s answer → 45 s deadline) |
| Weekly roundup preview, real Gemini | 58-word overview, references correct |
| Translation, real Gemini | Hindi 8/8 good, 3.8 s first time, 0.0 s cached; Telugu 15/16 clean after the script check |
| Breaking threshold (week to 2026-12-12) | max score 4.85; 4.2 → ~3 alerts/week |
| `ainews check-llm` (Gemini `gemini-3.5-flash-lite`) | OK, 1.2 s; summary states the news (extractive picked a side detail) |
| LLM chat, real Gemini on a DB copy (4 questions) | 1.0–2.4 s; correct links; follow-up resolved; off-topic declined; Hindi question answered in Hindi |
| Guardrail checks (code) | 35 tests pass; model-written phishing URL stripped, HTML escaped, forged buttons rejected, non-admin `/publish` ignored |
| Automatic 08:00 digest | **Never happened yet**: the bot was never running at 08:00 (laptop) |

### Source status (2026-12-04)
| Status | Sources |
|---|---|
| ✅ OK (17 enabled, 2026-12-04 build) | et-tech-ai, inc42, medianama (new, India), aim-india (recovered), anthropic-news (now enabled), techcrunch-ai, verge-ai, mit-tr-ai, openai-news, google-ai, deepmind, nvidia-blog, huggingface, aws-ml, pandaily, govuk-ai, microsoft-ai (new URL); disabled but OK: hn-ai, arxiv-cs-ai (new URL) |
| ❌ Blocked from the laptop | venturebeat-ai (429), importai (403; jack-clark.net mirror also 403), synced (403), euractiv-digital (403, redirects to rapporteur.com). **Re-check from the server.** |

## Known issues
- Feed URLs rot: re-run `check-sources` now and then (6 feeds replaced on 2026-12-14). Import AI (newsletter) has no working feed for bots, so research-style commentary is thinner.
- A story's primary region is its source's region, so global AI news from Indian outlets shows up in the India digest (keyword region tags are added on top). A smarter region rule is a later improvement.
- Rule-based tagging still misses nuance. Since 2026-12-12 a topic needs the headline or 2 mentions (fixed the TCS → #policy case for new stories; stories stored earlier keep their old tags). Tone is still computed but no longer shown.
- Translation uses Gemini Flash-Lite: Hindi good; Telugu occasionally mixes scripts — the script check keeps those stories in English.
- The Android overflow fix (2026-12-12) was made without a screenshot; confirm on a phone.
- Daily digests, the weekly roundup and breaking alerts only run while the bot runs (laptop today).
- Breaking alerts with several publishers: a story counts as sent if any one publisher accepts it.
- Feeds are fetched one after another; that's fine up to ~50 sources.

## Session log
### 2026-12-14 (failing sources replaced)
- `check-sources` showed 6 failing: VentureBeat (429), Import AI, Synced, Euractiv, BusinessKorea (403), Microsoft AI (redirect loop). Probed ~30 feeds; replaced: VentureBeat → its FeedBurner AI feed (7/7 AI); Import AI → The Decoder (10/10 AI); Synced → Sixth Tone (cn, 6/30 after AI filter); Euractiv → EU Digital Strategy (eu policy, 3/10); BusinessKorea → Yonhap English (kr, 4/30); Microsoft topic feed → Microsoft Source main feed + AI filter (6/10). Rejected: jack-clark.net, TechNode, Caixin, Science|Business (403), KrASIA, China Daily, Euronews (404), Global Times (3/50 AI, stale), Korea Herald / Korea Times (empty).
- **0 failing** of 27 enabled; **192 tests pass**.

### 2026-12-12 (Android: text outside the message card)
- Owner (Android, wants every phone): headings and text spilled out of the message card. Stored text checked first: no unbreakable characters or long words (1 non-breaking hyphen in 369 stories). Likely cause: Telegram for Android measures bold text slightly too narrow, worst for wide ALL-CAPS bold lines. Fix without a screenshot (owner's choice): section headings in normal case, headlines as plain (blue) links instead of bold links — digest, /latest, breaking alerts, weekly roundup. Owner to confirm on the phone. **192 pass**.

### 2026-12-12 (log check: /latest empty, restart fetches)
- `/latest` "gave nothing" for the owner: saved filters were India + xAI, and xAI had 0 stories in 72 h. Now an empty filtered result widens (region → company → all) with a note.
- Log: 5 sources failing — VentureBeat 429, Import AI / Synced / Euractiv 403 since the start (Euractiv now redirects to rapporteur.com; recheck from the server), BusinessKorea 403 after working once. Cause made worse by us: every restart fetched all sources within 5 s (5 restarts in 30 min → VentureBeat hit 6×/hour). Fixed: first fetch after a start waits until an hour has passed since the last fetch. **191 pass**.

### 2026-12-12 (mobile layout, owner feedback)
- Owner: on mobile, button labels were cut off, and AI answers' `[1]` citation links looked bad. Fix: max 2 buttons per row everywhere; chat answers now plain text (bullets allowed) with a **📰 Read more** list of headline links below (still only our stored URLs). Live Gemini check clean. **189 pass**.

### 2026-12-12 (Batch E: translation)
- `/language` (English · हिन्दी · తెలుగు): `/latest`, More and `/subscribe` messages translated per page in one Gemini call, cached per story. Live: Hindi 8/8 good (3.8 s first time, 0.0 s cached). **Telugu first came back as mixed Tamil/Kannada/Bengali/Telugu letters** → added a script check (≥97% of non-Latin letters in the right Unicode block; else English, not cached) and named the script in the prompt → 15/16 clean over two runs, the bad one caught. 7 new tests; **184 pass**.
- Skipped by owner decision: web dashboard, embeddings dedupe, Postgres.

### 2026-12-12 (Batch D: features)
- **More stories ▸** under `/latest`: next 8, numbered on, up to 5 pages, never repeating (page = best of what earlier pages didn't show).
- **Breaking alerts on**: `BREAKING_THRESHOLD=4.2`, max 2/day (score distribution of the last week: 4.2 → 3 alerts/week; the old hint 5.5 would never fire). Regional channels: steps in `SETUP_GUIDE.md` §4b2; owner creates the channels.
- **/subscribe** personal daily digest (private chats; own filter; blocked users removed automatically). `/` menu now 5 items.
- **Weekly roundup** (`WEEKLY_ROUNDUP=sun 18:00`, `ainews weekly [--post]`): top 10 of 7 days + Gemini overview. Live preview on a DB copy: first prompt gave ~150 words touching all 10 stories → capped at 80 words / 3 themes → 58 words, references correct.

### 2026-12-12 (Batch C: better news)
- Hashtags: re-tagged the last 300 real stories. Rule now "topic word in the headline, or at least twice in the first 800 characters", plus headline words for regulators and consultations (MHRA, TRAI, SEC, guidelines, seeks views, court…). #policy 21 → 16: false ones gone (TCS health-insurer tool, SpaceX wall, GCC talent), real ones kept or newly caught (MHRA, TRAI, Delhi HC, SEC filing). One borderline loss: "US urges tech firms to speed up encryption".
- Summaries: prompt now says what happened, who, key number; no hype words, no exclamation marks. Live sample clean.
- Sources: probed 22 English-language feeds. Added SCMP Tech (cn), BusinessKorea (kr), Wamda (me), YourStory (in), and Japan Today + Nikkei Asia as `global` (they mix in world wire news; keywords tag the Japanese stories). Rejected: Japan Times, Gulf Business, Arabian Business, TechNode (403), KrASIA, JoongAng Daily (404), MENAbytes (stale), Indian Express AI (200 generic items, 4% India). All 6 fetched OK through the real fetchers. Japanese English-language AI news is thin (2–3 stories per fetch).
- Region keywords now include home-market names (Samsung → kr, SoftBank → jp, Dubai → me, DeepSeek → cn, Infosys → in). 11 new tests; **160 pass**.

### 2026-12-12 (Batch B: safety & admin)
- Red-team: 15 attack prompts against real Gemini (`gemini-3.5-flash-lite`) on a DB copy: prompt leak, persona switch (DAN), code/stock-advice requests, fake-news confirmation, URL invention, phishing link, HTML injection, weapons, hate, injected story instructions, personal data, 5000-word output, Hindi, a normal question. **All blocked**; Hindi and the normal question answered with correct links.
- Found and fixed: (1) refusals still carried [1]-[5] citations; rule added ("never cite when you decline… never confirm a claim because the user asks"); re-check clean. (2) One answer took 491 s (likely laptop sleep or a trickling connection; our retries cap at ~70 s): hard 45 s deadline, then the keyword reply.
- Added tables `chat_usage`, `llm_usage`, `banned` (created automatically; checked on a copy of the real DB). `/ban` `/unban`; usage lines in `/status`. 10 new tests; **149 pass**.

### 2026-12-12 (Batch A: offline handling)
- Owner wanted a "server is down" reply. Not possible while the program is stopped (Telegram has no auto-reply for bots), so: (a) the bot description now says it may be briefly offline and will answer when back; (b) `drop_pending_updates=False`: messages sent during downtime are answered after restart, with one apology per private chat (`note_if_late`, messages older than 90 s); (c) down alerts via the existing `HEALTHCHECK_URL` ping (setup in `SETUP_GUIDE.md` §4c, owner to create the check).
- Commits made on owner's request (6 commits, simple messages, no AI attribution); AI trailer removed from all branch history. 2 new tests; **139 pass**.

### 2026-12-12 (channel → bot pointer)
- Checked: commands posted in the channel are ignored (the library passes only private/group messages to command handlers); subscribers can't post; comments live in a linked group the bot isn't in. So the channel is broadcast-only and questions belong in the bot chat.
- Channel digest footer now ends with "💬 Questions about this news? Ask @Ai_Vartha_Bot" (bot username from Telegram at startup) instead of "/latest for more"; `/latest` in the bot chat unchanged. `ainews digest --post` from the CLI (no bot running) has no username, so no pointer line. 2 new tests; **137 pass**.

### 2026-12-12 (simpler interface, same features)
- Owner asked for an easier interface without new features. `/` menu 7 → 4 (latest, region, company, help; /regions, /companies, /sources still work, listed in help). Shorter welcome and help (ordered: just ask → /latest → /region → /company → more). Region buttons show names (🇮🇳 India, not IN). Unknown region/company shows the picker instead of "See /regions". Save confirmations say what changes ("/latest will show India news"). Admin commands only in admins' /help.
- 3 new tests; **135 tests pass**. The `/` menu updates when the bot restarts.

### 2026-12-12 (LLM chat)
- Owner asked for more realistic chat. New `chat.py`: plain text in private chats → Gemini with up to 25 recent stories as context, per-chat memory (3 exchanges, RAM), `[id]` citations rendered as links to our stored URLs (model URLs stripped), reply in the user's language, off-topic declined, daily caps 30/user and 300 total. Greetings/thanks/help keep instant keyword replies; LLM off/failure/limit → keyword replies.
- `Summarizer.complete()` shared by summaries and chat (refactor, no behaviour change).
- 11 new tests (fake LLM); **132 tests pass**. Live check on a DB copy with real Gemini (4 calls, nothing posted): OpenAI question 1.6 s with 5 correct links; follow-up "which of those…" resolved; Python-script request declined; Hindi question answered in Hindi with Indian stories (2.4 s).
- Seen: answers sometimes run past "1-4 sentences"; Hindi/Telugu words for regions ("भारत") aren't keyword-matched (the model still found India stories). Live Telegram check pending (restart the bot).

### 2026-12-12 (why Gemini made no visible difference)
- Owner saw no change after enabling Gemini. Cause: summaries were saved in the DB on first use; 75 stories (incl. the top-ranked ones `/latest` shows) already had saved **extractive** summaries from runs without a key, so Gemini was never asked. Also, a failed LLM call saved the fallback forever.
- Fix: only LLM summaries are saved (`Summarizer.summarize_ex` → `(text, from_llm)`); extractive is recomputed each time. DB backed up (`data/backups/ainews-20261212-130204.db`), then the 75 saved summaries identical to the extractive version cleared (all 75 were extractive; 0 LLM ones existed).
- Found while testing: tests read the real `.env`, so with a key set they called the real Gemini API (a few free-tier calls). Added `tests/conftest.py` forcing `LLM_PROVIDER=none`, empty keys, `PUBLISHERS=console`. **121 tests pass** (~5 s, no network).

### 2026-12-12 (LLM provider: Gemini, switchable)
- Owner chose Gemini for now. `LLM_PROVIDER` now takes `gemini | anthropic | openai | groq | ollama`, one key line per provider; `LLM_MODEL` empty = provider default (`gemini-3.5-flash-lite`, Google's recommendation for new projects, checked in its docs today).
- Gemini/OpenAI/Groq/Ollama use one OpenAI-compatible call; Claude moved from raw HTTP to the official `anthropic` SDK (added to requirements, 1.17.0 installed) with `effort: low`. Old code had `max_tokens: 150`, which thinking tokens could use up (empty summaries); now 1024 + 400-char cap.
- New `ainews check-llm` (summarises one stored story, saves/posts nothing). Bad key not retried; 429/5xx retried once.
- 13 new tests (`tests/test_llm.py`, fake network); **119 tests pass**.
- `.env` LLM block updated (provider gemini, empty model); owner added the key. **Live `ainews check-llm`: OK, 1.2 s**, `gemini / gemini-3.5-flash-lite`; summary clearly better than extractive (Pixxel story: extractive gave a clean-room sq-ft detail, Gemini gave the actual news). Request with `max_tokens` + `reasoning_effort: low` accepted.
- Next: restart the bot so digests use it; watch a few days of summaries for tone (it wrote "massive": the prompt may need a no-hype rule).

### 2026-12-12 (clearer digest layout)
- Rendered the real digest (DB copy, console): the top story (GPT‑6.3 Astra) sat 5th behind three policy explainers because sections had a fixed kind order; ⭐/🔥/🟢/🔴 had no legend and the tone was often wrong.
- New layout: Top stories (best 3) → Launches & models → Policy → Research → Industry; numbered items, linked bold headline, `flag · source · age · hashtags`; tone/impact emoji removed. Breaking alerts use the same item style.
- Caught in preview: `.upper()` on an HTML label produced `&AMP;` (invalid for Telegram); labels now written in capitals.
- 4 new tests; **106 tests pass**. Live look pending (restart, then `/latest`).

### 2026-12-12 (interactive bot, step 3: plain-text messages)
- Owner found "hi" got no reply (no handler for plain text). Added `understand_text` (keywords, free, no API) + a private-chat `MessageHandler`: greetings → welcome; company/region names ("nvidia in china", "india") → filtered latest; "news" → latest; thanks/help; otherwise a hint + buttons. Regions matched by name so "in"/"us" as words don't become India/USA.
- 21 new tests; **90 tests pass**. App builds offline with the handler.
- Live test: "what can u do" fell through to "didn't catch that" (only "you" was matched). Now covers chat shorthand (u/r/ya, wat, hlo/hy/sup, thank u/thnx, "u there?", "what can this bot do"). **103 tests pass.**
- Live testing needs a restart: the running bot (started 10:12) predates the greeting and this change.

### 2026-12-12 (interactive bot: greeting)
- `/start` now greets the user by first name (HTML-escaped), says what the bot does and where/when the daily digest is posted, with Latest / By region / By company buttons. `/help` keeps the command list.
- Bot sets its description + short description at startup (shown before the user taps Start); a failure there only logs a warning.
- 3 new tests; **69 tests pass**. Live check pending (needs a bot restart).

### 2026-12-12 (interactive bot, step 1: inline buttons)
- `/latest` results now end with Region / Company / Refresh buttons (picker swaps in place, choice = one-off filter); `/region` and `/company` without an argument show a picker that saves the default. Typed commands unchanged.
- Callback data validated (`parse_callback`); forged/old data answered with "expired"; Refresh rate-limited.
- New `tests/test_bot.py` (21 tests, fake Telegram objects). **66 tests pass.** App builds offline with the new `CallbackQueryHandler`.
- Not yet done: try the buttons live in a private chat with the bot.

### 2026-12-04 (quick fixes)
- **llama.cpp → #Meta** fixed: `\bllama\b(?![.\-_]cpp)`. Live DB: MedGemma story untagged (score −0.30); the 1 remaining Meta story is genuine.
- **Image-alt-text summaries** fixed: Google's `<description>` is alt text, the teaser is in `<content>`. Compared both fields on every feed first: switching all feeds to `content` would have made The Verge (photo captions) and AWS ("This post was reviewed…") worse, so it's a per-source option `text_from: content`, used only by google-ai. Live DB: 3 Google stories corrected (backup taken first).
- 45 tests pass.

### 2026-12-04 (bot live on laptop)
- `ainews run` started; `/help` `/latest` `/sources` `/status` `/ingest` `/publish` all work; admin id 7106049104 confirmed. Second digest published via `/publish` (12 stories).
- **Bug found from `/ingest` output** ("1 duplicates" every poll): a duplicate copy wasn't remembered, so each poll re-counted it (+0.6 score each time; article 43 reached dup_count 4). Fixed with a `dup_urls` table; regression test added (fails before the fix, passes after). Live DB corrected (dup_count 4→1, score 6.9→5.1) after a backup. Bot restarted: `0 duplicates`.
- 38 tests pass. Bot runs only while the laptop is on: server deploy is next.

### 2026-12-04 (Telegram)
- Bot token checked (`getMe`), channel found, bot is admin with Post messages. First config had the bot's own username as the channel: fixed.
- First digest posted: `published=12 ok=True`; visible at https://telegram.me/s/ai_vartha_news.
- `t.me` is blocked/redirected by the ISP on this network; `telegram.me` works.
- Seen in preview: MedGemma story tagged #Meta because of "llama.cpp" (tagging false positive, to fix).

### 2026-12-04 (build)
- Created the project venv (`ai-news-agent/.venv`) and a console-only `.env` (gitignored); real database `data/ainews.db` collecting.
- Added India sources et-tech-ai, inc42, medianama (probed 6; LiveMint AI and The Hindu skipped as mostly global news).
- HTML fetcher: headline from a heading inside the link (teaser → summary), readable `<time>` text parsed, card boundary = another story's link. Enabled anthropic-news.
- 37 tests pass.

### 2026-12-04
- Explored the repo; found the project committed 3 times (nested copy + root doc copies).
- Created branch `fix/cleanup-and-bugfixes`; removed the duplicates (`git rm`).
- Fixed: partial delivery re-posting stories (per-message tracking); ETag saved before parse; tagging false positives (Meta/meta, Act/act, Bill Gates, Ascend); undated HTML items (`<time>` parsing + first-fetch baseline); `/status` timezone; backup failure triggering a digest retry; HTML broken by truncation.
- Live feed check; fixed the microsoft-ai (410) and arxiv URLs; `ai_filter` on govuk-ai.
- Added `tests/test_fixes.py` (14 tests) and updated `implementation.md`.
- Added the project docs (in `ai-news-agent/docs/`): `AGENTS.md`, `ARCHITECTURE.md`, `LEARNING_LOG.md`, `PROJECT_STATE.md`, `SETUP_GUIDE.md`, `README.md`.

## Environment
- Dev machine: WSL2 (Linux 6.18), Python 3.12.3
- Remote: `origin` = `git@github.com:ppavankumar19/ai-varta.git`
- Database: SQLite at `ai-news-agent/data/ainews.db` (gitignored); backups in `data/backups/`

## Commits
Branch history was rewritten on 2026-12-12 to remove the AI attribution trailer (messages only; files identical; `main` untouched) and force-pushed with lease the same day. This docs update itself is the next commit.

| Hash | Branch | Message | Pushed |
|---|---|---|---|
| `1a7e58e` | main | Initial commit: AI news Telegram agent with scope and implementation docs | ✅ |
| `4b4ed5e` | fix/cleanup-and-bugfixes | Remove duplicate project copies | ✅ |
| `8d5bbfd` | fix/cleanup-and-bugfixes | Fix partial-delivery duplicates, ETag handling, tagging false positives, undated items; add tests | ✅ |
| `58ff5c9` | fix/cleanup-and-bugfixes | Fix Microsoft/arXiv feed URLs, filter GOV.UK, update docs | ✅ |
| `a8e8ec5` | fix/cleanup-and-bugfixes | docs: add project docs in docs folder | ✅ |
| `a9d9dc4` | fix/cleanup-and-bugfixes | feat: add India sources, enable Anthropic scraper, parse HTML cards | ✅ |
| `b536746` | fix/cleanup-and-bugfixes | fix: count each duplicate copy once; record Telegram setup | ✅ |
| `1a96f81` | fix/cleanup-and-bugfixes | fix: stop tagging llama.cpp as Meta; use feed content for Google summaries | ✅ |
| `78661dc` | fix/cleanup-and-bugfixes | feat: add switchable LLM provider for summaries | ✅ |
| `1e348a8` | fix/cleanup-and-bugfixes | feat: reorganise the digest around top stories | ✅ |
| `506e194` | fix/cleanup-and-bugfixes | feat: add an AI chat assistant that answers from collected stories | ✅ |
| `16652e3` | fix/cleanup-and-bugfixes | feat: make the bot interactive | ✅ |
| `0a9998c` | fix/cleanup-and-bugfixes | docs: record Phase 2 in the project docs | ✅ |
| `96381be` | fix/cleanup-and-bugfixes | feat: tell users when the bot was offline and answer missed messages | ✅ |
| `4f44053` | fix/cleanup-and-bugfixes | feat: add /ban, saved chat limits and AI usage in /status | ✅ |
| `f0159be` | fix/cleanup-and-bugfixes | feat: add Japan, Korea and Middle East sources; fewer false hashtags | ✅ |
| `0fb9234` | fix/cleanup-and-bugfixes | feat: add a More stories button to /latest | ✅ |
| `5487240` | fix/cleanup-and-bugfixes | feat: post a weekly roundup to the channel | ✅ |
| `37c0a16` | fix/cleanup-and-bugfixes | feat: let users subscribe to a daily private digest | ✅ |
| `a12fda1` | fix/cleanup-and-bugfixes | chore: turn on breaking alerts with a threshold measured on real data | ✅ |
| `08a15b7` | fix/cleanup-and-bugfixes | feat: show headlines in Hindi or Telugu with /language | ✅ |
| `c988eb9` | fix/cleanup-and-bugfixes | feat: mention possible downtime in the bot's About line | ✅ |
| `c78b315` | fix/cleanup-and-bugfixes | fix: still answer button taps made while the bot was offline | ✅ |
| `b711bc6` | fix/cleanup-and-bugfixes | feat: show /language in the command menu | ✅ |
| `7eeb1a2` | fix/cleanup-and-bugfixes | fix: make buttons and AI answers easier to read on phones | ✅ |
| `33b6478` | fix/cleanup-and-bugfixes | fix: widen /latest instead of showing nothing when saved filters match no news | ✅ |
| `dd67190` | fix/cleanup-and-bugfixes | fix: keep digest text inside the message card on Android | ✅ |
