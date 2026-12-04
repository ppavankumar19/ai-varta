"""Telegram bot (long polling) + scheduled jobs, in a single asyncio process."""
from __future__ import annotations

import asyncio
import html
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

from telegram import BotCommand, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

from .config import Settings
from .db import Database
from .pipeline import Pipeline, publish_breaking, publish_daily
from .tagging import COMPANIES, REGION_CODES, match_company

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
COOLDOWN_S = 3.0
MAX_DIGEST_RETRIES = 3

HELP = (
    "<b>AI News Bot</b>\n\n"
    "/latest [region] [company] – top stories now (e.g. <code>/latest cn</code>, <code>/latest OpenAI</code>)\n"
    "/region &lt;code|all&gt; – remember a default region filter\n"
    "/company &lt;name|all&gt; – remember a default company filter\n"
    "/regions – list region codes · /companies – list tracked companies\n"
    "/sources – list monitored sources\n"
    "/help – this message\n\n"
    "Admins: /status · /ingest · /publish"
)


@dataclass
class AppContext:
    settings: Settings
    db: Database
    pipeline: Pipeline
    publishers: list
    region_publishers: dict = field(default_factory=dict)
    cooldown: dict = field(default_factory=dict)


def _ctx(context: ContextTypes.DEFAULT_TYPE) -> AppContext:
    return context.application.bot_data["ctx"]


def _is_admin(c: AppContext, update: Update) -> bool:
    u = update.effective_user
    return bool(u and u.id in c.settings.admin_ids)


def _limited(c: AppContext, update: Update) -> bool:
    uid = update.effective_user.id if update.effective_user else 0
    now = time.monotonic()
    if now - c.cooldown.get(uid, 0.0) < COOLDOWN_S:
        return True
    c.cooldown[uid] = now
    return False


async def _reply(update: Update, text: str) -> None:
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW)


def parse_filter(args: list[str], saved: tuple) -> tuple:
    region, company = saved
    for a in args:
        low = a.lower()
        if low in ("all", "any", "none"):
            region = company = None
        elif low in REGION_CODES:
            region = low
        elif match_company(a):
            company = match_company(a)
    return region, company


# ------------------------------------------------------------------ commands
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, HELP)


async def cmd_latest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if _limited(c, update):
        return
    chat_id = update.effective_chat.id
    region, company = parse_filter(context.args or [], c.db.get_prefs(chat_id))
    d = await asyncio.to_thread(
        c.pipeline.prepare_digest, region=region, company=company, limit=8, lookback_hours=72
    )
    if not d.messages:
        await _reply(update, "Nothing matching yet. Try <code>/latest all</code> or check back after the next fetch.")
        return
    for m in d.messages:
        await _reply(update, m)


async def cmd_region(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if not context.args:
        await _reply(update, "Usage: <code>/region cn</code> · see /regions. Use <code>/region all</code> to clear.")
        return
    val = context.args[0].lower()
    chat_id = update.effective_chat.id
    _, company = c.db.get_prefs(chat_id)
    if val in ("all", "any", "none"):
        c.db.set_prefs(chat_id, None, company)
        await _reply(update, "Region filter cleared.")
    elif val in REGION_CODES:
        c.db.set_prefs(chat_id, val, company)
        await _reply(update, f"Default region set to <b>{html.escape(val)}</b>.")
    else:
        await _reply(update, "Unknown region. See /regions.")


async def cmd_company(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if not context.args:
        await _reply(update, "Usage: <code>/company OpenAI</code> · see /companies. Use <code>/company all</code> to clear.")
        return
    name = " ".join(context.args)
    chat_id = update.effective_chat.id
    region, _ = c.db.get_prefs(chat_id)
    if name.lower() in ("all", "any", "none"):
        c.db.set_prefs(chat_id, region, None)
        await _reply(update, "Company filter cleared.")
    elif match_company(name):
        c.db.set_prefs(chat_id, region, match_company(name))
        await _reply(update, f"Default company set to <b>{html.escape(match_company(name))}</b>.")
    else:
        await _reply(update, "Unknown company. See /companies.")


async def cmd_regions(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, "Regions: " + ", ".join(f"<code>{r}</code>" for r in sorted(REGION_CODES)))


async def cmd_companies(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, "Companies: " + ", ".join(html.escape(n) for n in COMPANIES))


async def cmd_sources(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    lines = [f"<b>{len(c.pipeline.sources)} sources</b>"]
    for s in c.pipeline.sources:
        lines.append(f"• {html.escape(s.name)} <i>({s.region}, {s.kind})</i>")
    await _reply(update, "\n".join(lines)[:3800])


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if not _is_admin(c, update):
        return
    st = c.db.stats()
    tz = ZoneInfo(c.settings.timezone)
    lines = [f"<b>DB</b>: {st['total']} articles · {st['unposted']} unposted · {st['last24h']} new in 24h"]
    for r in c.db.last_fetches():
        when = datetime.fromtimestamp(r["ts"], tz).strftime("%d %b %H:%M")
        icon = "✅" if r["ok"] else "❌"
        extra = f"+{r['new_items']}" if r["ok"] else html.escape((r["error"] or "")[:60])
        lines.append(f"{icon} {html.escape(r['source_id'])} · {when} · {extra}")
    await _reply(update, "\n".join(lines)[:3800])


async def cmd_ingest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if not _is_admin(c, update):
        return
    await _reply(update, "Fetching…")
    rep = await asyncio.to_thread(c.pipeline.run_ingest)
    await _reply(update, f"Done: {rep.new} new, {rep.dups} duplicates, {len(rep.failed)} failed sources.")


async def cmd_publish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if not _is_admin(c, update):
        return
    n, ok = await asyncio.to_thread(publish_daily, c.pipeline, c.publishers)
    await _reply(update, f"Published {n} stories." if ok else "Publishing failed; see logs.")


# ------------------------------------------------------------------ scheduled jobs
async def _notify_admins(context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    for admin in _ctx(context).settings.admin_ids:
        try:
            await context.bot.send_message(admin, text, link_preview_options=NO_PREVIEW)
        except Exception as exc:
            log.warning("could not notify admin %s: %s", admin, type(exc).__name__)


async def ingest_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    try:
        rep = await asyncio.to_thread(c.pipeline.run_ingest)
    except Exception:
        log.exception("ingest job crashed")
        return
    for alert in rep.alerts:
        await _notify_admins(context, alert)
    try:
        await asyncio.to_thread(publish_breaking, c.pipeline, c.publishers)
    except Exception:
        log.exception("breaking alert job crashed")


async def digest_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    attempt = int(context.job.data or 0)
    try:
        # Regional channels first and WITHOUT marking posted, so the main digest still sees the stories.
        for region, pub in c.region_publishers.items():
            try:
                await asyncio.to_thread(publish_daily, c.pipeline, [pub], region, None, False)
            except Exception:
                log.exception("regional digest '%s' failed", region)
        n, ok = await asyncio.to_thread(publish_daily, c.pipeline, c.publishers)
    except Exception:
        log.exception("digest job crashed")
        n, ok = 0, False
    # Housekeeping is independent of delivery: a failing backup must not trigger a digest retry.
    try:
        await asyncio.to_thread(c.db.prune, 90)
        await asyncio.to_thread(c.db.backup, c.settings.db_path.parent / "backups", c.settings.backup_keep)
    except Exception:
        log.exception("prune/backup after digest failed")
    if ok:
        log.info("daily digest published (%d stories)", n)
        return
    if attempt < MAX_DIGEST_RETRIES:
        log.warning("digest delivery failed; retry %d/%d in 15 min", attempt + 1, MAX_DIGEST_RETRIES)
        context.job_queue.run_once(digest_job, 900, data=attempt + 1, name="digest-retry")
    else:
        await _notify_admins(context, "🚨 Daily digest failed after retries. Check the logs.")


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("handler error: %s", type(context.error).__name__, exc_info=context.error)


async def _post_init(app: Application) -> None:
    await app.bot.set_my_commands(
        [
            BotCommand("latest", "Top AI stories now"),
            BotCommand("region", "Set default region filter"),
            BotCommand("company", "Set default company filter"),
            BotCommand("regions", "List region codes"),
            BotCommand("companies", "List tracked companies"),
            BotCommand("sources", "List monitored sources"),
            BotCommand("help", "Help"),
        ]
    )


def build_application(ctx: AppContext) -> Application:
    s = ctx.settings
    if not s.telegram_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set (see .env.example)")
    app = Application.builder().token(s.telegram_token).post_init(_post_init).build()
    app.bot_data["ctx"] = ctx

    for name, fn in [
        ("start", cmd_start), ("help", cmd_start), ("latest", cmd_latest), ("region", cmd_region),
        ("company", cmd_company), ("regions", cmd_regions), ("companies", cmd_companies),
        ("sources", cmd_sources), ("status", cmd_status), ("ingest", cmd_ingest), ("publish", cmd_publish),
    ]:
        app.add_handler(CommandHandler(name, fn))
    app.add_error_handler(on_error)

    hh, mm = (int(x) for x in s.digest_time.split(":"))
    app.job_queue.run_repeating(ingest_job, interval=s.ingest_interval_min * 60, first=5, name="ingest")
    app.job_queue.run_daily(digest_job, time=dtime(hh, mm, tzinfo=ZoneInfo(s.timezone)), data=0, name="digest")
    return app


def run_bot(ctx: AppContext) -> None:
    app = build_application(ctx)
    log.info("bot started; digest daily at %s %s", ctx.settings.digest_time, ctx.settings.timezone)
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)
