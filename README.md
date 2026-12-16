# AI Varta

An AI news agent for Telegram. It collects AI news from company blogs, AI outlets, regional media and
government feeds (US, EU, UK, China, India, global), removes duplicates, ranks and summarizes the
stories, and posts a compact **daily digest to a Telegram channel**. The same bot answers
`/latest cn`, `/latest OpenAI` and similar commands on demand.

**Status: code complete, not deployed yet.** All tests pass (192). A live run from a laptop collected
83 stories from 12 working sources and built a 12-story digest. Telegram setup and server deployment are next.

## Built
- 29 configured sources (27 enabled) (RSS/Atom, HTML scraper with robots.txt check, Hacker News API); add a source with one YAML line
- Polite fetching: per-site throttle, retries, conditional GET (ETag / 304)
- Exact (canonical URL) and fuzzy (headline similarity) de-duplication; wider coverage raises a story's score
- Rule-based tags: 22 companies, 9 regions, 8 topics, tone, and a transparent importance score
- Ranking with time decay and a 3-per-source cap
- Free extractive summaries, or optional Claude summaries with automatic fallback
- Daily digest in Telegram HTML, delivered message by message, with no re-posts after a partial failure
- Bot commands: `/latest [region] [company]`, `/region`, `/company`, `/sources`, plus admin `/status` `/ingest` `/publish`
- Opt-in: breaking alerts, per-region channels, daily DB backups, healthcheck ping
- Runs as one process with SQLite and no open ports; hardened systemd unit or Docker

## Planned
- Deploy to an Ubuntu server and run for a week, then tune scoring on real output
- More regions (JP, KR, Middle East) and multilingual sources
- Embedding-based story clustering, weekly roundup, subscriptions, dashboard

## Known limitations
- Some feeds block bots from home connections (403/429/timeouts); six were replaced on 2026-12-14. Run `ainews check-sources` from the server.
- Tagging is rule-based (regex), so it can mislabel a story. It's a ranking aid, not ground truth.

## Quick start
Needs Python 3.11+.

```bash
git clone git@github.com:ppavankumar19/ai-varta.git
cd ai-varta/ai-news-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e .
cp .env.example .env        # set PUBLISHERS=console for a local test
pytest -q                   # 192 passed
ainews check-sources        # which feeds work from this machine
ainews ingest && ainews digest
```

## Documentation
- [SETUP_GUIDE.md](ai-news-agent/docs/SETUP_GUIDE.md): setup, Telegram, deployment, troubleshooting
- [ARCHITECTURE.md](ai-news-agent/docs/ARCHITECTURE.md): design, data flow, code map
- [PROJECT_STATE.md](ai-news-agent/docs/PROJECT_STATE.md): roadmap, measured results, next steps
- [LEARNING_LOG.md](ai-news-agent/docs/LEARNING_LOG.md): concepts and lessons
- [AGENTS.md](ai-news-agent/docs/AGENTS.md): rules for AI coding agents
- [ai-news-agent/docs/scope.md](ai-news-agent/docs/scope.md): requirements and success criteria
- [ai-news-agent/docs/implementation.md](ai-news-agent/docs/implementation.md): detailed implementation and security
