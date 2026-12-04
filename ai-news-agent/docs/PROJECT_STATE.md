# PROJECT_STATE — AI Varta

_Last updated: 2026-12-04_

## Current phase
**Phase 1 (MVP) — code complete, not deployed.** All MVP components and the Phase 2 opt-in features exist and pass tests. On 2026-12-04 a cleanup + bug-fix pass was done on branch `fix/cleanup-and-bugfixes` (`main` untouched). Telegram setup and server deployment have not started.

## Roadmap
- [x] **P1** Fetchers (RSS/Atom, HTML, HN), normalization, exact + fuzzy dedupe, tagging and scoring, extractive summaries, SQLite, daily digest, bot commands, retries, failure alerts, systemd unit (initial commit `1a7e58e`)
- [x] **P2 (code)** Breaking alerts, per-region channels, HN source, daily DB backups, Dockerfile, optional Claude summaries, healthcheck ping (initial commit)
- [x] **Cleanup 2026-12-04** Removed 3× duplicated project copies; fixed 6 bugs; live feed check; 14 regression tests; project docs (this file and its siblings)
- [x] **Build 2026-12-04** Local venv + console-only `.env`; real database collecting (124 stories, 17 sources); 3 India sources added; Anthropic scraper enabled (headline + readable-date parsing); 37 tests
- [x] **P0 Setup** Telegram bot @Ai_Vartha_Bot, public channel @ai_vartha_news, `.env` filled; **first digest posted 2026-12-04** (12 stories, 2 messages, publicly visible)
- [ ] **P1 exit** Server deploy; `check-sources` on the server; 3 automatic daily digests in a row with no duplicates
- [ ] **P2 (data-driven)** After a week of real output: tune weights / keywords / `DEDUPE_THRESHOLD`; ≥80% relevance in a spot check; ≥25 sources; add JP / KR / Middle East / more CN and IN sources
- [ ] **P3** Embedding clustering, multilingual + translation, weekly roundup, inline buttons / subscriptions, Postgres, dashboard

## Next action
1. **Owner:** decide whether commits keep the `Co-Authored-By` trailer (all branch commits have it and are pushed; removing it means a force-push of the branch).
2. ~~Run the bot and test commands~~ done 2026-12-04. Next: deploy to a server for 24/7 (`SETUP_GUIDE.md` §3); fix the #Meta/llama.cpp tag and alt-text summaries.
3. Server deploy (`SETUP_GUIDE.md` §3) and `check-sources` **from the server**: disable whatever still fails.
4. After ~7 days of digests: review relevance, tune scoring.
5. Decide later whether to open a PR from the branch into `main` (only when the owner asks).

**Waiting on the owner:** Telegram bot token, channel id, admin user id (put in `ai-news-agent/.env`, never in chat); a server (Ubuntu) with SSH access; preferred `TIMEZONE` and `DIGEST_TIME`; whether to enable Claude summaries (needs `ANTHROPIC_API_KEY`).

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

### Source status (2026-12-04)
| Status | Sources |
|---|---|
| ✅ OK (17 enabled, 2026-12-04 build) | et-tech-ai, inc42, medianama (new, India), aim-india (recovered), anthropic-news (now enabled), techcrunch-ai, verge-ai, mit-tr-ai, openai-news, google-ai, deepmind, nvidia-blog, huggingface, aws-ml, pandaily, govuk-ai, microsoft-ai (new URL); disabled but OK: hn-ai, arxiv-cs-ai (new URL) |
| ❌ Blocked from the laptop | venturebeat-ai (429), importai (403; jack-clark.net mirror also 403), synced (403), euractiv-digital (403, redirects to rapporteur.com). **Re-check from the server.** |

## Known issues
- 4 enabled sources fail from the laptop (above).
- Tagging: `\bllama\b` matches "llama.cpp" → false #Meta tag (seen 2026-12-04).
- A story's primary region is its source's region, so global AI news from Indian outlets shows up in the India digest (keyword region tags are added on top). A smarter region rule is a later improvement.
- Some company feeds use image alt text as the description ("Three angled card overlays…"), which becomes the extractive summary. Claude summaries avoid it.
- Rule-based tagging still misses nuance; tone (🟢/🔴) is a rough heuristic.
- Breaking alerts with several publishers: a story counts as sent if any one publisher accepts it.
- Feeds are fetched one after another; that's fine up to ~50 sources.

## Session log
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
| Hash | Branch | Message | Pushed |
|---|---|---|---|
| `1a7e58e` | main | Initial commit: AI news Telegram agent with scope and implementation docs | ✅ |
| `88567d7` | fix/cleanup-and-bugfixes | Remove duplicate project copies | ✅ |
| `e84d25d` | fix/cleanup-and-bugfixes | Fix partial-delivery duplicates, ETag handling, tagging false positives, undated items; add tests | ✅ |
| `fced004` | fix/cleanup-and-bugfixes | Fix Microsoft/arXiv feed URLs, filter GOV.UK, update docs | ✅ |
| `a4a6d0d` | fix/cleanup-and-bugfixes | docs: add project docs in docs folder | ✅ |
