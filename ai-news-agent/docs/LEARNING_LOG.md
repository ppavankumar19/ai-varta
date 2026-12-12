# LEARNING_LOG.md — Technical Reference

A running reference for the concepts behind AI Varta. Newest entries go at the top of each section.

---

## 1. Collecting news (ingest) ✅

### RSS / Atom
Most news sites and company blogs publish a **feed**: an XML file listing their latest posts (title, link, date, short description). Reading feeds is free, stable and allowed, so it beats scraping web pages. `feedparser` reads both RSS 2.0 and Atom.

### Conditional GET (ETag / Last-Modified)
The server sends a version tag (`ETag`) with the feed. Next time we send it back (`If-None-Match`). If nothing changed, the server replies **304 Not Modified** with no body, which saves bandwidth on both sides.
- **Lesson (2026-12-04):** save the ETag only *after* the feed is read successfully. Saving it first meant a broken response was remembered as "seen", the next poll got 304, and those items were silently lost.

### Being a polite crawler
≥1 s between requests to the same site, a real User-Agent, robots.txt respected, retries with growing waits (exponential backoff + jitter). A **403** means "you're not allowed" and a **429** means "too many requests": back off, don't push harder.
- **Live check (2026-12-04):** 7 of 20 feeds failed from a home/WSL connection: 403 (Substack, Cloudflare-protected sites), 429 (VentureBeat), a timeout, and 410 Gone (Microsoft retired its feed). Feed URLs rot, so `check-sources` has to be re-run regularly, and on the server itself.

### Scraping real card layouts (2026-12-04)
The Anthropic news page puts each story in an `<article>` card with a category link, an image link, and a link wrapping `<h3>` headline + `<p>` teaser. A `<time>` shows readable text ("Oct 18, 2026") with no `datetime` attribute. Lessons:
- **Take the heading, not the whole link text,** or the title becomes "headline + teaser" run together.
- **Parse readable dates** with a few `strptime` formats; return None rather than guess.
- **Find a card's edge by meaning, not by counting links.** "Stop at the first container with >1 link" stopped too early (the category and image links live in the same card). The right rule: stop when the container holds a *different story's* link.

### Measure before changing a default (2026-12-04)
Google's feed put image alt text in `<description>` ("Three angled card overlays…") and the real teaser in `<content>`. The tempting fix, "prefer content everywhere", was checked first against every feed: it would have made The Verge (photo captions) and AWS ("This post was reviewed and updated…") worse. So the default stayed and one source opts in (`text_from: content`). **Fix the exception, not the rule, and compare before switching.**

### Dates matter
Items without a date get "now", which makes old posts look fresh. For HTML pages we read a nearby `<time datetime>`. **Lesson (2026-12-04):** when looking for a date near a link, stop once the container holds other links, or you pick up a *neighbouring* story's date (a real bug, caught by a test).

---

## 2. De-duplication ✅

### Two stages
1. **Exact:** clean the URL into a *canonical* form (https, no `www.`, no `utm_*` tracking parameters, no `#fragment`), hash it with SHA-1, and treat the hash as a unique key in SQLite.
2. **Fuzzy:** different outlets write different headlines for the same story. `rapidfuzz.token_sort_ratio` sorts the words and compares the strings (0–100). ≥82 = same story.

`token_sort_ratio` vs `token_set_ratio`: *set* ignores extra words, so "OpenAI launches GPT-6" would match "OpenAI launches GPT-6 mini for phones". *Sort* is stricter.

### Duplicates are a signal
**Lesson (2026-12-04): remember what you've already counted.** A duplicate copy was not stored, so its URL was unknown on the next poll, and it was counted again every hour (one story reached `dup_count=4`, +2.4 score instead of +0.6). Spotted because `/ingest` kept saying "1 duplicates" with 0 new items. Fix: store the copy's URL hash in `dup_urls` and treat it as already seen. Any counter fed by polling needs this kind of idempotency.

When 4 outlets cover the same story, it's probably important. So a duplicate isn't just dropped: it adds +0.6 to the original story's score (up to 5 times).

**Lesson (2026-12-04):** in tests, realistic-but-similar fake headlines ("AI lab alpha unveils model 1", "AI lab bravo unveils model 2") were correctly merged by the fuzzy dedupe. Use clearly different headlines in test data.

---

## 3. Tagging and ranking ✅

### Rule-based tagging (regex)
Transparent, free and fast, but literal. Bugs found on 2026-12-04:
| Pattern | False positive | Fix |
|---|---|---|
| `\bmeta\b` (ignore case) | "a meta-analysis" → Meta | Case-sensitive `(?-i:\bMeta\b)` or "meta ai" |
| `ascend` | "Ascending prices" → Huawei | `ascend \d{3}` (chip model numbers) |
| `\bact\b` | "Stocks act strangely" → policy | Case-sensitive `Act` (law names), `ai act` |
| `bill` | "Bill Gates" → policy boost | `bill(?! gates)` (negative lookahead) |

`(?-i:...)` turns case-insensitive matching *off* for one part of a regex. `(?!...)` means "not followed by".

### Time decay
`rank = score × 0.5^(age_hours / 48)`: a story loses half its rank every 48 hours (a *half-life*). This lets a big story from yesterday still beat a small one from an hour ago, but not forever.

### Diversity cap
At most 3 stories per source, so one busy blog can't fill the whole digest.

### Source quality beats clever ranking
**Lesson (2026-12-04):** the GOV.UK "AI" search feed returned "tumble dryer safety" and "Economic Crime Plan". Policy sources get a score bonus, so these took 3 of the 12 slots. The fix was one config line (`ai_filter: true`), not a ranking change. Always look at a real digest.

---

## 4. Delivery (Telegram) ✅

### Bot API vs userbot
A **bot** (token from @BotFather) is the official, allowed way to post. A **userbot** logs in as a person's account; it breaks Telegram's rules and can get the account banned.

### When a link works for the bot but not for people (2026-12-04)
`api.telegram.org` (what the bot uses) and `t.me` (share links) are different hosts. On this network `t.me` resolved to an ISP address (49.205.x.x) instead of Telegram (149.154.x.x): **DNS-level blocking**. Diagnose with `getent hosts t.me` / `curl`; work around with `telegram.me`. Also: channel posts only show on other phones after they **join**, and `getChatMemberCount` tells you how many have.

### Long polling
The bot repeatedly asks Telegram "any new messages?". It needs **no open port, no domain, no TLS certificate**, unlike webhooks. That's ideal for a single small server.

### Limits
4,096 characters per message (we use 3,800 for safety). Roughly 20 messages per minute to a channel (we space sends ≥1.2 s apart). A **429** response includes `retry_after` seconds, which we wait out.

### Telegram HTML
Only a few tags are allowed (`<b> <i> <a> <code>`). Every `<`, `>` and `&` that isn't part of a tag must be escaped (`&lt;`, `&gt;`, `&amp;`), or Telegram rejects the **whole message**. So cutting a long message in the middle of a tag or of `&amp;` breaks it. We strip the markup from oversize blocks instead.

### Idempotent delivery
**Lesson (2026-12-04):** "mark everything posted only if the whole digest was sent" sounds safe, but if message 1 of 3 succeeds and message 2 fails, the retry re-posts message 1. The fix is to track which stories each message carries and mark them posted as soon as *that* message is delivered. General rule: **record progress at the smallest unit that can succeed on its own.**

---

## 5. Python / async patterns ✅
- **One process, many jobs:** python-telegram-bot's `JobQueue` runs the hourly ingest and the daily digest inside the bot process. No cron needed.
- **`asyncio.to_thread`:** HTTP and SQLite calls block. Running them in a thread keeps the bot responsive while an ingest runs.
- **SQLite from threads:** one connection with `check_same_thread=False`, guarded by a lock; WAL mode lets reads and writes overlap.
- **SQLite online backup:** `conn.backup(other)` copies a live database safely, unlike copying the file while it's being written.
- **Testing without the network:** a `FakeHttp` class returns a canned feed, so the whole pipeline (ingest → dedupe → digest → publish) is tested in a few seconds. `monkeypatch` swaps functions (e.g. `time.sleep`) during a test.

### Thinking tokens count against `max_tokens` (2026-12-12)
Newer models (Claude Haiku 5.5, Gemini 3.x) think before answering by default, and that thinking is billed as output and counts toward the token limit. The old summary call used `max_tokens: 150`: enough for a 45-word summary, but the thinking could use it all up and return an empty answer. **Set the effort low, give the limit room (1024), and cap the text you keep instead.** Also: retry only errors that can fix themselves (429, 5xx, network); a bad key returns the same 400 every time.

### Cache only what is expensive, and isolate tests from `.env` (2026-12-12)
Saving every summary meant free ones saved *before* the API key existed blocked Gemini forever, and a single failed call froze the fallback in place. **Cache the expensive result only (the LLM's), recompute the cheap one.** Separately, tests built settings from the real `.env`, so adding a key made the test suite call a paid API. A `conftest.py` that forces safe values (no LLM, console publisher) keeps tests offline whatever the developer's `.env` says.

### Red-team with real calls, not only unit tests (2026-12-12)
Unit tests proved the output side (links stripped, HTML escaped), but only real model calls showed two problems: the model attached citations to its refusals (looking as if sources backed a false claim), and one call hung for 8 minutes. Lesson: run a small set of attack prompts against the real model after every prompt change, and put a hard deadline around any call a user waits for (`asyncio.wait_for`), independent of the HTTP client's per-read timeout.

### Check machine output you can't read yourself (2026-12-12)
A Telugu translation looked plausible at a glance but mixed four scripts. When the output is in a language the team can't review, add a mechanical check (here: Unicode script ranges) that rejects bad output, and never cache output that hasn't passed it.
