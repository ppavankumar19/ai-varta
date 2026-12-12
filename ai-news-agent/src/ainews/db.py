"""SQLite storage. One connection guarded by a lock (safe across asyncio.to_thread workers)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .models import Article

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  url_hash TEXT UNIQUE NOT NULL,
  url TEXT NOT NULL,
  title TEXT NOT NULL,
  title_norm TEXT NOT NULL,
  source_id TEXT NOT NULL,
  source_name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'news',
  region TEXT NOT NULL DEFAULT 'global',
  regions TEXT NOT NULL DEFAULT '[]',
  companies TEXT NOT NULL DEFAULT '[]',
  topics TEXT NOT NULL DEFAULT '[]',
  tone TEXT NOT NULL DEFAULT 'neutral',
  text TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  score REAL NOT NULL DEFAULT 0,
  dup_count INTEGER NOT NULL DEFAULT 0,
  published_ts REAL NOT NULL,
  created_ts REAL NOT NULL,
  posted_ts REAL
);
CREATE INDEX IF NOT EXISTS idx_articles_pub ON articles(published_ts);
CREATE INDEX IF NOT EXISTS idx_articles_posted ON articles(posted_ts);
CREATE TABLE IF NOT EXISTS source_state(
  source_id TEXT PRIMARY KEY, etag TEXT, last_modified TEXT);
CREATE TABLE IF NOT EXISTS fetch_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id TEXT NOT NULL, ts REAL NOT NULL, ok INTEGER NOT NULL,
  new_items INTEGER NOT NULL DEFAULT 0, error TEXT);
CREATE INDEX IF NOT EXISTS idx_fetch_log_src ON fetch_log(source_id, id);
CREATE TABLE IF NOT EXISTS dup_urls(
  url_hash TEXT PRIMARY KEY, article_id INTEGER NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS prefs(
  chat_id INTEGER PRIMARY KEY, region TEXT, company TEXT);
CREATE TABLE IF NOT EXISTS chat_usage(
  day TEXT NOT NULL, user_id INTEGER NOT NULL, answers INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(day, user_id));
CREATE TABLE IF NOT EXISTS llm_usage(
  day TEXT NOT NULL, kind TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
  in_tokens INTEGER NOT NULL DEFAULT 0, out_tokens INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(day, kind));
CREATE TABLE IF NOT EXISTS subscriptions(
  chat_id INTEGER PRIMARY KEY, region TEXT, company TEXT, created_ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS chat_lang(
  chat_id INTEGER PRIMARY KEY, lang TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS translations(
  article_id INTEGER NOT NULL, lang TEXT NOT NULL, title TEXT NOT NULL, summary TEXT NOT NULL,
  PRIMARY KEY(article_id, lang));
CREATE TABLE IF NOT EXISTS banned(
  user_id INTEGER PRIMARY KEY, ts REAL NOT NULL, by_admin INTEGER);
"""


class Database:
    def __init__(self, path: Path | str):
        path = str(path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(articles)")}
            if "breaking_ts" not in cols:  # lightweight migration for databases created by v0.1
                self._conn.execute("ALTER TABLE articles ADD COLUMN breaking_ts REAL")

    # ---- articles ----
    def article_exists(self, url_hash: str) -> bool:
        """True if this URL is a stored story OR a copy already counted as a duplicate."""
        with self._lock:
            r = self._conn.execute(
                "SELECT 1 FROM articles WHERE url_hash=? UNION ALL SELECT 1 FROM dup_urls WHERE url_hash=? LIMIT 1",
                (url_hash, url_hash),
            ).fetchone()
        return r is not None

    def source_has_articles(self, source_id: str) -> bool:
        with self._lock:
            r = self._conn.execute("SELECT 1 FROM articles WHERE source_id=? LIMIT 1", (source_id,)).fetchone()
        return r is not None

    def recent_titles(self, since_ts: float) -> dict[int, str]:
        with self._lock:
            rows = self._conn.execute(
                # published_ts only: baseline (already-seen, back-dated) items must not take part
                # in fuzzy dedupe, or they would swallow fresh stories with similar titles.
                "SELECT id, title_norm FROM articles WHERE published_ts>=?",
                (since_ts,),
            ).fetchall()
        return {r["id"]: r["title_norm"] for r in rows}

    def insert_article(self, d: dict) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                """INSERT INTO articles(url_hash,url,title,title_norm,source_id,source_name,kind,
                   region,regions,companies,topics,tone,text,score,published_ts,created_ts)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    d["url_hash"], d["url"], d["title"], d["title_norm"], d["source_id"],
                    d["source_name"], d["kind"], d["region"], json.dumps(d["regions"]),
                    json.dumps(d["companies"]), json.dumps(d["topics"]), d["tone"],
                    d["text"], d["score"], d["published_ts"], time.time(),
                ),
            )
            return int(cur.lastrowid)

    def bump_dup(self, article_id: int, bonus: float = 0.6, max_dups: int = 5, url_hash: str | None = None) -> None:
        """Same story seen on another source: more coverage = more important.

        `url_hash` of the duplicate copy is remembered so the same copy, fetched again on the
        next poll, is skipped instead of being counted (and boosting the score) once per poll."""
        with self._lock, self._conn:
            if url_hash is not None:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO dup_urls(url_hash, article_id, ts) VALUES(?,?,?)",
                    (url_hash, article_id, time.time()),
                )
                if cur.rowcount == 0:  # this copy was already counted
                    return
            self._conn.execute(
                """UPDATE articles SET dup_count=dup_count+1,
                   score=score+CASE WHEN dup_count<? THEN ? ELSE 0 END WHERE id=?""",
                (max_dups, bonus, article_id),
            )

    def candidates(
        self,
        since_ts: float,
        region: str | None = None,
        company: str | None = None,
        unposted_only: bool = False,
        limit: int = 400,
    ) -> list[Article]:
        q = "SELECT * FROM articles WHERE published_ts>=?"
        args: list = [since_ts]
        if unposted_only:
            q += " AND posted_ts IS NULL"
        if region:
            q += " AND regions LIKE ?"
            args.append(f'%"{region}"%')
        if company:
            q += " AND companies LIKE ?"
            args.append(f'%"{company}"%')
        q += " ORDER BY score DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._conn.execute(q, args).fetchall()
        return [Article.from_row(r) for r in rows]

    def breaking_candidates(self, since_ts: float, min_score: float, limit: int = 10) -> list[Article]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM articles WHERE published_ts>=? AND score>=?
                   AND breaking_ts IS NULL AND posted_ts IS NULL ORDER BY score DESC LIMIT ?""",
                (since_ts, min_score, limit),
            ).fetchall()
        return [Article.from_row(r) for r in rows]

    def breaking_count_since(self, since_ts: float) -> int:
        with self._lock:
            return self._conn.execute(
                "SELECT COUNT(*) FROM articles WHERE breaking_ts>=?", (since_ts,)
            ).fetchone()[0]

    def mark_breaking(self, article_id: int) -> None:
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute("UPDATE articles SET breaking_ts=?, posted_ts=? WHERE id=?", (now, now, article_id))

    def backup(self, dest: Path | str, keep: int = 7) -> Path:
        """Consistent online copy using SQLite's backup API; prunes old copies."""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / f"ainews-{time.strftime('%Y%m%d-%H%M%S')}.db"
        out = sqlite3.connect(str(target))
        try:
            with self._lock:
                self._conn.backup(out)
        finally:
            out.close()
        for old in sorted(dest.glob("ainews-*.db"))[:-keep]:
            old.unlink(missing_ok=True)
        return target

    def set_summary(self, article_id: int, summary: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("UPDATE articles SET summary=? WHERE id=?", (summary, article_id))

    def mark_posted(self, ids: list[int]) -> None:
        if not ids:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                "UPDATE articles SET posted_ts=? WHERE id=?", [(time.time(), i) for i in ids]
            )

    # ---- per-source HTTP cache state ----
    def get_source_state(self, source_id: str) -> tuple[str | None, str | None]:
        with self._lock:
            r = self._conn.execute(
                "SELECT etag,last_modified FROM source_state WHERE source_id=?", (source_id,)
            ).fetchone()
        return (r["etag"], r["last_modified"]) if r else (None, None)

    def set_source_state(self, source_id: str, etag: str | None, last_modified: str | None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO source_state(source_id,etag,last_modified) VALUES(?,?,?)
                   ON CONFLICT(source_id) DO UPDATE SET etag=excluded.etag,
                   last_modified=excluded.last_modified""",
                (source_id, etag, last_modified),
            )

    # ---- observability ----
    def log_fetch(self, source_id: str, ok: bool, new_items: int, error: str = "") -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO fetch_log(source_id,ts,ok,new_items,error) VALUES(?,?,?,?,?)",
                (source_id, time.time(), int(ok), new_items, error[:500]),
            )

    def consecutive_failures(self, source_id: str) -> int:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ok FROM fetch_log WHERE source_id=? ORDER BY id DESC LIMIT 50", (source_id,)
            ).fetchall()
        n = 0
        for r in rows:
            if r["ok"]:
                break
            n += 1
        return n

    def last_fetches(self) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                """SELECT f.* FROM fetch_log f JOIN
                   (SELECT source_id, MAX(id) mid FROM fetch_log GROUP BY source_id) m
                   ON f.id=m.mid ORDER BY f.source_id"""
            ).fetchall()

    def stats(self) -> dict:
        with self._lock:
            r = self._conn.execute(
                """SELECT COUNT(*) total,
                   SUM(posted_ts IS NULL) unposted,
                   SUM(created_ts>=?) last24h FROM articles""",
                (time.time() - 86400,),
            ).fetchone()
        return {"total": r["total"] or 0, "unposted": r["unposted"] or 0, "last24h": r["last24h"] or 0}

    def prune(self, days: int = 90) -> None:
        cutoff = time.time() - days * 86400
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM articles WHERE created_ts<?", (cutoff,))
            self._conn.execute("DELETE FROM fetch_log WHERE ts<?", (cutoff,))
            self._conn.execute("DELETE FROM translations WHERE article_id NOT IN (SELECT id FROM articles)")
            self._conn.execute("DELETE FROM llm_usage WHERE day<?",
                               (time.strftime("%Y-%m-%d", time.gmtime(cutoff)),))
            self._conn.execute("DELETE FROM dup_urls WHERE ts<?", (cutoff,))

    # ---- per-chat preferences (bot filters) ----
    def get_prefs(self, chat_id: int) -> tuple[str | None, str | None]:
        with self._lock:
            r = self._conn.execute("SELECT region,company FROM prefs WHERE chat_id=?", (chat_id,)).fetchone()
        return (r["region"], r["company"]) if r else (None, None)

    def set_prefs(self, chat_id: int, region: str | None, company: str | None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO prefs(chat_id,region,company) VALUES(?,?,?)
                   ON CONFLICT(chat_id) DO UPDATE SET region=excluded.region, company=excluded.company""",
                (chat_id, region, company),
            )

    # ------------------------------------------------------------------ chat limits, usage, bans
    def take_chat_answer(self, day: str, user_id: int, per_user: int, total: int) -> bool:
        """Count one AI answer for user_id on day, unless a daily limit is reached. Saved, so restarts
        don't reset the limits. Returns False when a limit is reached."""
        with self._lock, self._conn:
            mine = self._conn.execute("SELECT answers FROM chat_usage WHERE day=? AND user_id=?",
                                      (day, user_id)).fetchone()
            everyone = self._conn.execute("SELECT COALESCE(SUM(answers),0) n FROM chat_usage WHERE day=?",
                                          (day,)).fetchone()["n"]
            if (mine["answers"] if mine else 0) >= per_user or everyone >= total:
                return False
            self._conn.execute(
                """INSERT INTO chat_usage(day,user_id,answers) VALUES(?,?,1)
                   ON CONFLICT(day,user_id) DO UPDATE SET answers=answers+1""", (day, user_id))
            self._conn.execute("DELETE FROM chat_usage WHERE day<?", (day,))  # only today matters
        return True

    def last_fetch_ts(self) -> float | None:
        with self._lock:
            r = self._conn.execute("SELECT MAX(ts) t FROM fetch_log").fetchone()
        return r["t"] if r and r["t"] is not None else None

    def top_chat_users(self, day: str, n: int = 5) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                "SELECT user_id, answers FROM chat_usage WHERE day=? ORDER BY answers DESC LIMIT ?", (day, n)
            ).fetchall()

    def add_llm_usage(self, day: str, kind: str, ok: bool, in_tokens: int = 0, out_tokens: int = 0) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO llm_usage(day,kind,calls,failures,in_tokens,out_tokens) VALUES(?,?,1,?,?,?)
                   ON CONFLICT(day,kind) DO UPDATE SET calls=calls+1, failures=failures+excluded.failures,
                   in_tokens=in_tokens+excluded.in_tokens, out_tokens=out_tokens+excluded.out_tokens""",
                (day, kind, 0 if ok else 1, in_tokens, out_tokens),
            )

    def llm_usage(self, day: str) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                "SELECT kind, calls, failures, in_tokens, out_tokens FROM llm_usage WHERE day=? ORDER BY kind",
                (day,),
            ).fetchall()

    def subscribe(self, chat_id: int, region: str | None, company: str | None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO subscriptions(chat_id,region,company,created_ts) VALUES(?,?,?,?)
                   ON CONFLICT(chat_id) DO UPDATE SET region=excluded.region, company=excluded.company""",
                (chat_id, region, company, time.time()))

    def unsubscribe(self, chat_id: int) -> bool:
        with self._lock, self._conn:
            return self._conn.execute("DELETE FROM subscriptions WHERE chat_id=?", (chat_id,)).rowcount > 0

    def subscriptions(self) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute("SELECT chat_id, region, company FROM subscriptions ORDER BY chat_id").fetchall()

    def get_lang(self, chat_id: int) -> str:
        with self._lock:
            r = self._conn.execute("SELECT lang FROM chat_lang WHERE chat_id=?", (chat_id,)).fetchone()
        return r["lang"] if r else "en"

    def set_lang(self, chat_id: int, lang: str) -> None:
        with self._lock, self._conn:
            if lang == "en":
                self._conn.execute("DELETE FROM chat_lang WHERE chat_id=?", (chat_id,))
            else:
                self._conn.execute("INSERT OR REPLACE INTO chat_lang(chat_id,lang) VALUES(?,?)", (chat_id, lang))

    def get_translations(self, article_ids: list[int], lang: str) -> dict[int, tuple[str, str]]:
        if not article_ids:
            return {}
        marks = ",".join("?" * len(article_ids))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT article_id,title,summary FROM translations WHERE lang=? AND article_id IN ({marks})",
                [lang, *article_ids]).fetchall()
        return {r["article_id"]: (r["title"], r["summary"]) for r in rows}

    def save_translations(self, lang: str, items: dict[int, tuple[str, str]]) -> None:
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO translations(article_id,lang,title,summary) VALUES(?,?,?,?)",
                [(aid, lang, t, s) for aid, (t, s) in items.items()])

    def ban(self, user_id: int, by_admin: int | None) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT OR REPLACE INTO banned(user_id,ts,by_admin) VALUES(?,?,?)",
                               (user_id, time.time(), by_admin))

    def unban(self, user_id: int) -> bool:
        with self._lock, self._conn:
            return self._conn.execute("DELETE FROM banned WHERE user_id=?", (user_id,)).rowcount > 0

    def banned_ids(self) -> set[int]:
        with self._lock:
            return {r["user_id"] for r in self._conn.execute("SELECT user_id FROM banned")}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
