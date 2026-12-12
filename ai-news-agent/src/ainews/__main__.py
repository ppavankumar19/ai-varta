"""CLI: python -m ainews <run|ingest|digest|weekly|check-sources|check-llm|stats|prune>  (or the `ainews` script)."""
from __future__ import annotations

import argparse
import logging
import sys
import time

from .config import load_settings, load_sources
from .db import Database
from .fetchers import get_fetcher
from .logging_setup import setup_logging
from .net import Http
from .pipeline import Pipeline, publish_daily
from .publishers import build_publishers, build_region_publishers
from .tagging import REGION_CODES, match_company

log = logging.getLogger("ainews")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ainews", description="AI news aggregator -> Telegram")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="start the Telegram bot + scheduler (production mode)")
    sub.add_parser("ingest", help="fetch all sources once")
    d = sub.add_parser("digest", help="build a digest (prints it; use --post to publish)")
    d.add_argument("--region")
    d.add_argument("--company")
    d.add_argument("--unposted", action="store_true", help="only stories not yet posted")
    d.add_argument("--post", action="store_true", help="send via configured PUBLISHERS and mark as posted")
    w = sub.add_parser("weekly", help="build the weekly roundup (prints it; use --post to publish)")
    w.add_argument("--post", action="store_true", help="send via configured PUBLISHERS")
    c = sub.add_parser("check-sources", help="test every source and report item counts")
    c.add_argument("--all", action="store_true", help="include disabled sources")
    sub.add_parser("check-llm", help="test the LLM summary provider on one stored story (saves and posts nothing)")
    sub.add_parser("stats", help="show database stats and last fetch results")
    sub.add_parser("backup", help="write a consistent copy of the database to data/backups/")
    sub.add_parser("prune", help="delete data older than 90 days")
    args = p.parse_args(argv)

    settings = load_settings()
    setup_logging(settings)
    sources = load_sources(settings.sources_file)

    if args.cmd == "check-sources":
        return _check_sources(settings, sources, include_disabled=args.all)

    db = Database(settings.db_path)
    http = Http(settings.user_agent, settings.http_min_interval)
    pipeline = Pipeline(settings, db, sources, http)

    if args.cmd == "check-llm":
        return _check_llm(pipeline)
    if args.cmd == "run":
        from .bot import AppContext, run_bot

        run_bot(AppContext(settings, db, pipeline, build_publishers(settings), build_region_publishers(settings)))
    elif args.cmd == "ingest":
        rep = pipeline.run_ingest()
        print(f"new={rep.new} dups={rep.dups} ok={rep.ok_sources} failed={rep.failed}")
    elif args.cmd == "digest":
        region = args.region.lower() if args.region else None
        if region and region not in REGION_CODES:
            p.error(f"region must be one of {sorted(REGION_CODES)}")
        company = match_company(args.company) if args.company else None
        if args.post:
            n, ok = publish_daily(pipeline, build_publishers(settings), region, company)
            print(f"published={n} ok={ok}")
        else:
            dg = pipeline.prepare_digest(region=region, company=company, unposted_only=args.unposted)
            if not dg.messages:
                print("(no matching stories - run `ainews ingest` first)")
            for m in dg.messages:
                print(m, "\n" + "-" * 60)
    elif args.cmd == "weekly":
        from .weekly import build_weekly, publish_weekly

        if args.post:
            print(f"ok={publish_weekly(pipeline, build_publishers(settings))}")
        else:
            msgs = build_weekly(pipeline)
            if not msgs:
                print("(too few stories this week)")
            for m in msgs:
                print(m, "\n" + "-" * 60)
    elif args.cmd == "stats":
        print(db.stats())
        for r in db.last_fetches():
            print(("OK  " if r["ok"] else "FAIL"), r["source_id"], r["new_items"], r["error"] or "")
    elif args.cmd == "backup":
        if str(settings.db_path) == ":memory:":
            p.error("cannot back up an in-memory database")
        print(db.backup(settings.db_path.parent / "backups", settings.backup_keep))
    elif args.cmd == "prune":
        db.prune(90)
        print("pruned")
    return 0


def _check_sources(settings, sources, include_disabled: bool) -> int:
    http = Http(settings.user_agent, settings.http_min_interval)
    scratch = Database(":memory:")  # don't touch real cache state
    bad = 0
    for s in sources:
        if not s.enabled and not include_disabled:
            continue
        try:
            items = get_fetcher(s).fetch(http, scratch)
            print(f"OK    {s.id:<20} {len(items):>3} items" + ("" if s.enabled else "  (disabled)"))
        except Exception as exc:
            bad += 1
            print(f"FAIL  {s.id:<20} {type(exc).__name__}: {str(exc)[:90]}")
    print(f"\n{bad} failing source(s)")
    return 1 if bad else 0


def _check_llm(pipeline) -> int:
    from .summarizer import extractive_summary

    sm = pipeline.summarizer
    print(f"Provider: {sm.describe()}")
    if not sm.use_llm:
        print("No LLM configured: set LLM_PROVIDER and that provider's key in .env (see the log line above).")
        return 1
    stories = [a for a in pipeline.db.candidates(time.time() - 7 * 24 * 3600) if a.text]
    if not stories:
        print("No stored story with text yet: run `ainews ingest` first.")
        return 1
    a = max(stories, key=lambda x: x.published_ts)
    print(f"Story:    {a.title}  ({a.source_name})\n")
    print(f"Free (extractive):\n  {extractive_summary(a.text, a.title) or '(empty)'}\n")
    t0 = time.monotonic()
    try:
        text = sm.llm_summary(a)
    except Exception as exc:
        print(f"LLM FAILED after {time.monotonic() - t0:.1f}s: {type(exc).__name__}: {str(exc)[:400]}")
        return 1
    print(f"LLM ({time.monotonic() - t0:.1f}s):\n  {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
