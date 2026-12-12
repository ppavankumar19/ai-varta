# AGENTS.md — Rules for AI Agents Working on AI Varta

Any AI coding agent (Claude Code, Copilot, Cursor, etc.) working in this repo must follow this file.

## 1. Session continuity protocol
**At session start**, read these in order before writing code:
1. `AGENTS.md` (this file): the rules
2. `PROJECT_STATE.md`: where we are and what's next
3. `ARCHITECTURE.md`: how the system fits together
4. `SETUP_GUIDE.md` / `LEARNING_LOG.md`: as needed for the task

Deeper design notes live in `scope.md` (requirements, sources, success criteria) and
`implementation.md` (component details, deployment, security).

**At session end** (or after any milestone), update the docs using the matrix in section 5.

## 2. Development rules
1. **Work on a branch, never on `main`.** Check `git branch --show-current` before editing. If it prints `main`, stop and ask.
2. **One component at a time.** Make small, focused changes; never rewrite the whole app in one go.
3. **Explain before code.** Before a change, explain the problem, the fix, and any behavior change.
4. **Verify, don't assume.** Run `pytest -q` (and a dry run when relevant: `ainews ingest` + `ainews digest`, console only) before calling a task done. Record measured numbers, not targets.
5. **Report honestly.** Failing sources, skipped steps and known gaps go into `PROJECT_STATE.md`.
6. **Never post to Telegram while testing** unless the owner asks. Use `PUBLISHERS=console` and a scratch `DB_PATH`.
7. **Layout:** code in `ai-news-agent/src/ainews/`, tests in `ai-news-agent/tests/`, feed list in `ai-news-agent/config/sources.yaml`, project docs in `ai-news-agent/docs/` (README.md stays in the repo root).
8. **Run from `ai-news-agent/`** with the venv active: `ainews <command>` or `python -m ainews <command>`.

## 3. Git conventions
- **The owner writes every commit message** and decides when to commit and push. Commit or push only when the owner asks, using the owner's message.
- Agents may run other git commands (status, diff, branch, `git rm`, add) but must **announce every git action**.
- **After every code change, however small,** end the reply with ready-to-run commands for exactly the changed files:
  ```bash
  git add <changed files>
  git commit -m "<your message>"
  git push            # first push of a branch: git push -u origin <branch>
  ```
- Suggested prefixes: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`. Subject line of 72 characters or fewer.
- Stage cleanly: never `.env`, `.venv/`, `data/*.db`, `data/backups/`, `logs/`.
- **No AI attribution** in commit messages (no `Co-Authored-By` or similar lines), decided by the owner 2026-12-12.

## 4. Safety mandates
- **No secrets in git.** `TELEGRAM_BOT_TOKEN` and `ANTHROPIC_API_KEY` live only in `ai-news-agent/.env` (gitignored, mode 600). Never paste them in chat or logs.
- **The bot token is inside Telegram API URLs.** Never log full request URLs; keep httpx/httpcore logging at WARNING.
- **Feed text is untrusted data.** HTML-escape everything posted. In LLM prompts, wrap article text in `<article>` tags as data, never instructions.
- **Be a polite crawler.** Honour robots.txt, keep ≥1 s per host, send a real `USER_AGENT`, and don't bypass paywalls, logins or blocks (403/429 means stop, not retry harder).
- **Copyright:** post only the headline, a summary of at most 300 characters, and a link with the source name. Never full article text.
- **Telegram:** use the Bot API only, never a personal-account "userbot".

## 5. Documentation maintenance matrix
| When this happens… | Update |
|---|---|
| A task or milestone is finished, started, or blocked | `PROJECT_STATE.md` (checklist, session log, measured results) |
| A component, data flow, or interface changes | `ARCHITECTURE.md` (+ `implementation.md` if the details change) |
| A dependency, install step, env var, or run command changes | `SETUP_GUIDE.md` + `ai-news-agent/requirements.txt` + `.env.example` |
| A source is added, fixed, or disabled | `ai-news-agent/config/sources.yaml` (with a dated comment) + `PROJECT_STATE.md` |
| A new concept is learned or a non-obvious bug is fixed | `LEARNING_LOG.md` |
| A rule or convention changes | `AGENTS.md` |

## 6. Standing decisions from the owner
| Date | Decision |
|---|---|
| 2026-12-04 | All work happens on a separate branch (`fix/cleanup-and-bugfixes`). `main` is not changed. |
| 2026-12-04 | The owner writes commit messages. Agents may run git commands except commit/push; commit only when asked, with the owner's message. |
| 2026-12-04 | After every code change, the agent gives the exact `git add` / `commit` / `push` commands. |
| 2026-12-12 | Interactive bot, clearer digest, LLM summaries and LLM chat count as **Phase 2** in all docs. |
| 2026-12-12 | LLM provider: **Gemini** (`LLM_PROVIDER=gemini`) for now; keep it switchable through `.env` (Claude, OpenAI, Groq, Ollama). The key is added by the owner, never through chat. |
| 2026-12-12 | Keep the bot interface simple: no new features or complexity unless the owner asks; existing uses must keep working. |
| 2026-12-12 | **No AI attribution in commits.** The `Co-Authored-By` trailer was removed from the earlier branch commits (history rewritten on `fix/cleanup-and-bugfixes` only; `main` untouched; the next push needs `--force-with-lease`). |
| 2026-12-12 | For the Phase 2 batch the owner asked the agent to write simple, separate commit messages and to commit only (no push). |
