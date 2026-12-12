"""Telegram bot (long polling) + scheduled jobs, in a single asyncio process."""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, Forbidden
from telegram.ext import (
    Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler,
    TypeHandler, filters,
)

from .config import Settings
from .chat import ChatAssistant, ChatLimitReached
from .db import Database
from .digest import FLAGS
from .pipeline import Pipeline, publish_breaking, publish_daily
from .tagging import _COMPANY_RE, COMPANIES, REGION_CODES, match_company
from .translate import LANGUAGES
from .weekly import parse_schedule, publish_weekly

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
COOLDOWN_S = 3.0
MAX_DIGEST_RETRIES = 3

HELP = (
    "<b>How to use AI Varta</b>\n\n"
    "💬 <b>Just ask</b> in your own words, any language:\n"
    "<i>what's new with OpenAI?</i> · <i>AI news from India</i> · <i>news</i>\n\n"
    "📰 /latest – today's top AI stories (buttons below it change region or company)\n"
    "🌍 /region – always show one region\n"
    "🏢 /company – always follow one company\n"
    "🔔 /subscribe – get the top stories here every morning (/unsubscribe to stop)\n"
    "🌐 /language – headlines in English, हिन्दी or తెలుగు\n\n"
    "<i>More:</i> /regions · /companies · /sources\n"
    "<i>Answers to questions are written by an AI model from the stories I collected. "
    "Tap the links to check the source.</i>"
)
ADMIN_HELP = "\n\n<i>Admin:</i> /status · /ingest · /publish · /ban · /unban"

# Shown by Telegram on the empty chat screen, before the user taps Start (limits: 512 / 120 characters).
BOT_DESCRIPTION = (
    "👋 Hi! I'm AI Varta. I collect the day's AI news from labs, tech media and governments worldwide, "
    "and answer your questions about it.\n\n"
    "Tap Start to begin.\n\n"
    "⏳ If I don't reply, I'm briefly offline for maintenance. Your message is kept, and I'll answer "
    "as soon as I'm back."
)
# The "About" line on the bot's profile (max 120 characters); people who already chat with the bot see this one.
BOT_SHORT_DESCRIPTION = "Daily AI news digest. If I don't reply, I'm briefly offline and will answer when I'm back."


def greeting(first_name: str | None, s: Settings) -> str:
    name = html.escape(first_name.strip()) if first_name and first_name.strip() else "there"
    lines = [
        f"👋 <b>Hi {name}, welcome to AI Varta!</b>",
        "",
        "I collect the day's AI news from labs, tech media and governments worldwide.",
        "",
        "Tap a button, or just ask me something like <i>what's new with OpenAI?</i>",
    ]
    if s.telegram_channel.startswith("@"):  # private channels use a numeric id: nothing useful to show
        lines.insert(4, f"📬 Daily digest: {html.escape(s.telegram_channel)} at "
                        f"{html.escape(s.digest_time)} ({html.escape(s.timezone)}).")
        lines.insert(5, "")
    return "\n".join(lines)


@dataclass
class AppContext:
    settings: Settings
    db: Database
    pipeline: Pipeline
    publishers: list
    region_publishers: dict = field(default_factory=dict)
    cooldown: dict = field(default_factory=dict)
    chat: ChatAssistant | None = None  # created on first use (needs the pipeline's LLM client)
    banned: set | None = None          # user ids; loaded from the database on first use


def _chat(c: AppContext) -> ChatAssistant:
    if c.chat is None:
        c.chat = ChatAssistant(c.settings, c.db, c.pipeline.summarizer)
    return c.chat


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


async def _reply(update: Update, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    await update.effective_message.reply_text(
        text, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW, reply_markup=markup
    )


# ------------------------------------------------------------------ inline buttons
# Callback data (Telegram limit: 64 bytes), "*" = no filter:
#   l:<region>:<company>     show /latest with this filter (one-off, not saved)
#   g:<lang>                 save the chat's language for headlines (/language)
#   n:<page>:<region>:<company>  the next page of that /latest (More stories ▸), page 1..MAX_PAGES-1
#   m:<r|c|b>:<region>:<company>  swap the buttons under a /latest result: region picker, company picker, back
#   p:<r|c>:<value>          save a default region / company (the /region and /company pickers)
# Button data comes back from the client, so it is validated like typed input.
ANY = "*"
REGION_ORDER = ["global", "us", "eu", "uk", "cn", "in", "jp", "kr", "me"]
REGION_ORDER += sorted(REGION_CODES - set(REGION_ORDER))  # any region added to tagging later still shows up


def _enc(v: str | None) -> str:
    return v or ANY


def _rows(buttons: list, per_row: int = 2) -> list[list]:  # 2 per row: labels fit on a phone
    return [buttons[i:i + per_row] for i in range(0, len(buttons), per_row)]


REGION_NAMES = {"global": "Global", "us": "USA", "eu": "Europe", "uk": "UK", "cn": "China", "in": "India",
                "jp": "Japan", "kr": "Korea", "me": "Middle East"}


def _region_label(r: str) -> str:
    return f"{FLAGS.get(r, '🌐')} {REGION_NAMES.get(r, r.upper())}"


def region_saved_text(value: str | None) -> str:
    if not value:
        return "Saved: <b>all regions</b>. /latest shows news from everywhere."
    name = html.escape(REGION_NAMES.get(value, value.upper()))
    return f"Saved: <b>{_region_label(value)}</b>. /latest will show {name} news.\nSend /region to change it."


def company_saved_text(value: str | None) -> str:
    if not value:
        return "Saved: <b>all companies</b>. /latest shows news about everyone."
    name = html.escape(value)
    return f"Saved: <b>{name}</b>. /latest will show {name} news.\nSend /company to change it."


MAX_PAGES = 5  # "More ▸" stops after 5 pages (40 stories)


def latest_keyboard(region: str | None, company: str | None, next_page: int | None = None) -> InlineKeyboardMarkup:
    r, c = _enc(region), _enc(company)
    rows = [
        [InlineKeyboardButton("🌍 Region", callback_data=f"m:r:{r}:{c}"),
         InlineKeyboardButton("🏢 Company", callback_data=f"m:c:{r}:{c}")],
        [InlineKeyboardButton("🔄 Refresh", callback_data=f"l:{r}:{c}")],
    ]
    if next_page is not None:
        rows.insert(0, [InlineKeyboardButton("More stories ▸", callback_data=f"n:{next_page}:{r}:{c}")])
    return InlineKeyboardMarkup(rows)


def region_picker(region: str | None, company: str | None) -> InlineKeyboardMarkup:
    r, c = _enc(region), _enc(company)
    rows = _rows([InlineKeyboardButton(_region_label(x), callback_data=f"l:{x}:{c}") for x in REGION_ORDER])
    rows.append([InlineKeyboardButton("All regions", callback_data=f"l:{ANY}:{c}"),
                 InlineKeyboardButton("« Back", callback_data=f"m:b:{r}:{c}")])
    return InlineKeyboardMarkup(rows)


def company_picker(region: str | None, company: str | None) -> InlineKeyboardMarkup:
    r, c = _enc(region), _enc(company)
    rows = _rows([InlineKeyboardButton(n, callback_data=f"l:{r}:{n}") for n in COMPANIES])
    rows.append([InlineKeyboardButton("All companies", callback_data=f"l:{r}:{ANY}"),
                 InlineKeyboardButton("« Back", callback_data=f"m:b:{r}:{c}")])
    return InlineKeyboardMarkup(rows)


def pref_region_keyboard() -> InlineKeyboardMarkup:
    rows = _rows([InlineKeyboardButton(_region_label(x), callback_data=f"p:r:{x}") for x in REGION_ORDER])
    rows.append([InlineKeyboardButton("All regions (clear)", callback_data=f"p:r:{ANY}")])
    return InlineKeyboardMarkup(rows)


def pref_company_keyboard() -> InlineKeyboardMarkup:
    rows = _rows([InlineKeyboardButton(n, callback_data=f"p:c:{n}") for n in COMPANIES])
    rows.append([InlineKeyboardButton("All companies (clear)", callback_data=f"p:c:{ANY}")])
    return InlineKeyboardMarkup(rows)


def _check_region(v: str) -> str | None:
    if v == ANY:
        return None
    if v not in REGION_CODES:
        raise ValueError(v)
    return v


def _check_company(v: str) -> str | None:
    if v == ANY:
        return None
    name = match_company(v)
    if not name:
        raise ValueError(v)
    return name


def parse_callback(data: str | None) -> tuple:
    """Validate button data. Returns ("latest", region, company), ("menu", which, region, company)
    or ("pref", which, value); raises ValueError for anything else (old or forged buttons)."""
    parts = (data or "").split(":")
    if len(parts) == 3 and parts[0] == "l":
        return ("latest", _check_region(parts[1]), _check_company(parts[2]))
    if len(parts) == 2 and parts[0] == "g" and parts[1] in LANGUAGES:
        return ("lang", parts[1])
    if len(parts) == 4 and parts[0] == "n" and parts[1].isdigit() and 1 <= int(parts[1]) < MAX_PAGES:
        return ("more", int(parts[1]), _check_region(parts[2]), _check_company(parts[3]))
    if len(parts) == 4 and parts[0] == "m" and parts[1] in ("r", "c", "b"):
        return ("menu", parts[1], _check_region(parts[2]), _check_company(parts[3]))
    if len(parts) == 3 and parts[0] == "p" and parts[1] == "r":
        return ("pref", "r", _check_region(parts[2]))
    if len(parts) == 3 and parts[0] == "p" and parts[1] == "c":
        return ("pref", "c", _check_company(parts[2]))
    raise ValueError(data)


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
def start_keyboard() -> InlineKeyboardMarkup:
    # Reuses the /latest button actions; "By region/company" opens the one-off pickers.
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📰 Latest news", callback_data=f"l:{ANY}:{ANY}")],
        [InlineKeyboardButton("🌍 By region", callback_data=f"m:r:{ANY}:{ANY}"),
         InlineKeyboardButton("🏢 By company", callback_data=f"m:c:{ANY}:{ANY}")],
    ])


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    user = update.effective_user
    await _reply(update, greeting(user.first_name if user else None, c.settings), start_keyboard())


def help_text(c: "AppContext", update: Update) -> str:
    return HELP + (ADMIN_HELP if _is_admin(c, update) else "")


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, help_text(_ctx(context), update))


async def cmd_latest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if _limited(c, update):
        return
    chat_id = update.effective_chat.id
    region, company = parse_filter(context.args or [], c.db.get_prefs(chat_id))
    await _send_latest(update, c, region, company)


async def _send_latest(update: Update, c: AppContext, region: str | None, company: str | None,
                       page: int = 0) -> None:
    lang = c.db.get_lang(update.effective_chat.id)
    if lang != "en":
        await _typing(update)  # translating a page takes a second or two the first time
    d = await asyncio.to_thread(
        c.pipeline.prepare_digest, region=region, company=company, limit=8, lookback_hours=72, page=page,
        lang=lang,
    )
    if not d.messages and page == 0 and (region or company):
        # Saved filters are easy to forget ("India + xAI" can be empty for days): widen instead of
        # showing nothing, and say so.
        wanted = _filter_label(region, company)
        for r2, c2 in dict.fromkeys([(region, None), (None, company), (None, None)]):
            if (r2, c2) == (region, company):
                continue
            d = await asyncio.to_thread(
                c.pipeline.prepare_digest, region=r2, company=c2, limit=8, lookback_hours=72, lang=lang)
            if d.messages:
                region, company = r2, c2
                await _reply(update, f"No news for <b>{wanted}</b> in the last 3 days, so here's "
                                     f"<b>{_filter_label(region, company)}</b> instead.\n"
                                     "<i>Saved filters: /region and /company (choose \"All\" to clear).</i>")
                break
    more = page + 1 if d.has_more and page + 1 < MAX_PAGES else None
    keyboard = latest_keyboard(region, company, more)
    if not d.messages:
        text = ("That's everything from the last 3 days. 🙂" if page else
                "Nothing matching yet. Pick another filter below, or check back after the next fetch.")
        await _reply(update, text, keyboard)
        return
    for i, m in enumerate(d.messages):
        await _reply(update, m, keyboard if i == len(d.messages) - 1 else None)


async def cmd_region(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    chat_id = update.effective_chat.id
    if not context.args:
        current = c.db.get_prefs(chat_id)[0]
        now = _region_label(current) if current else "all regions"
        await _reply(update, f"Now showing: <b>{now}</b>. Which region do you want?", pref_region_keyboard())
        return
    val = context.args[0].lower()
    _, company = c.db.get_prefs(chat_id)
    if val in ("all", "any", "none"):
        c.db.set_prefs(chat_id, None, company)
        await _reply(update, region_saved_text(None))
    elif val in REGION_CODES:
        c.db.set_prefs(chat_id, val, company)
        await _reply(update, region_saved_text(val))
    else:
        await _reply(update, "I don't know that region. Pick one:", pref_region_keyboard())


async def cmd_company(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    chat_id = update.effective_chat.id
    if not context.args:
        current = c.db.get_prefs(chat_id)[1]
        now = html.escape(current) if current else "all companies"
        await _reply(update, f"Now following: <b>{now}</b>. Which company do you want?", pref_company_keyboard())
        return
    name = " ".join(context.args)
    region, _ = c.db.get_prefs(chat_id)
    if name.lower() in ("all", "any", "none"):
        c.db.set_prefs(chat_id, region, None)
        await _reply(update, company_saved_text(None))
    elif match_company(name):
        c.db.set_prefs(chat_id, region, match_company(name))
        await _reply(update, company_saved_text(match_company(name)))
    else:
        await _reply(update, "I don't follow that company yet. Pick one:", pref_company_keyboard())


def _filter_label(region: str | None, company: str | None) -> str:
    parts = [_region_label(region) if region else "", html.escape(company) if company else ""]
    return " · ".join(p for p in parts if p) or "all AI news"


async def cmd_subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Daily private digest. /subscribe uses the saved /region and /company; /subscribe in OpenAI overrides."""
    c = _ctx(context)
    chat = update.effective_chat
    if chat.type != "private":
        await _reply(update, "Subscriptions work in a private chat with me. 🙂")
        return
    region, company = parse_filter(context.args or [], c.db.get_prefs(chat.id))
    c.db.subscribe(chat.id, region, company)
    await _reply(update, f"🔔 Subscribed! Every day at {html.escape(c.settings.digest_time)} I'll send you the "
                         f"top stories ({_filter_label(region, company)}).\n"
                         "Change it with <code>/subscribe India</code> or <code>/subscribe OpenAI</code>; "
                         "stop with /unsubscribe.")


def language_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=f"g:{code}")
                                  for code, (label, _) in LANGUAGES.items()]])


async def cmd_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    current = LANGUAGES[c.db.get_lang(update.effective_chat.id)][0]
    note = "" if c.pipeline.summarizer.use_llm else "\n<i>(Translation needs an AI model; until one is set up, news stays in English.)</i>"
    await _reply(update, f"Headlines and summaries are in <b>{current}</b>. Choose a language:{note}",
                 language_keyboard())


async def cmd_unsubscribe(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    found = c.db.unsubscribe(update.effective_chat.id)
    await _reply(update, "🔕 Unsubscribed. No more daily messages; /subscribe to start again."
                 if found else "You weren't subscribed. /subscribe to get the top stories every morning.")


async def cmd_regions(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lines = [f"{_region_label(r)} · <code>{r}</code>" for r in REGION_ORDER]
    await _reply(update, "<b>Regions</b>\n" + "\n".join(lines) + "\n\nExample: <code>/latest in</code>, or send /region")


async def cmd_companies(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply(update, "<b>Companies I follow</b>\n" + ", ".join(html.escape(n) for n in COMPANIES)
                 + "\n\nExample: <code>/latest OpenAI</code>, or send /company")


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
    lines += usage_lines(c)
    for r in c.db.last_fetches():
        when = datetime.fromtimestamp(r["ts"], tz).strftime("%d %b %H:%M")
        icon = "✅" if r["ok"] else "❌"
        extra = f"+{r['new_items']}" if r["ok"] else html.escape((r["error"] or "")[:60])
        lines.append(f"{icon} {html.escape(r['source_id'])} · {when} · {extra}")
    await _reply(update, "\n".join(lines)[:3800])


def usage_lines(c: AppContext) -> list[str]:
    """Today's AI use for /status: numbers and user ids only, never message text."""
    day = c.pipeline.today()
    rows = c.db.llm_usage(day)
    if not rows:
        return ["<b>AI today</b>: no calls" + ("" if c.pipeline.summarizer.use_llm else " (no LLM configured)")]
    out = ["<b>AI today</b> (" + html.escape(c.pipeline.summarizer.describe()) + "):"]
    for r in rows:
        out.append(f"· {r['kind']}: {r['calls']} calls, {r['failures']} failed, "
                   f"{r['in_tokens']:,} in / {r['out_tokens']:,} out tokens")
    top = c.db.top_chat_users(day)
    if top:
        out.append(f"· chat limit {c.settings.chat_daily_limit_user}/user · top users: "
                   + ", ".join(f"<code>{r['user_id']}</code> ({r['answers']})" for r in top))
    return out


# ------------------------------------------------------------------ bans
def _banned(c: AppContext) -> set:
    if c.banned is None:
        c.banned = c.db.banned_ids()
    return c.banned


async def block_banned(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs first for every update: banned users get no reply at all (admins can't be banned)."""
    if not isinstance(update, Update) or not update.effective_user:
        return
    c = _ctx(context)
    uid = update.effective_user.id
    if uid in _banned(c) and uid not in c.settings.admin_ids:
        if update.callback_query:
            try:
                await update.callback_query.answer()
            except Exception:
                pass  # includes "Query is too old"
        raise ApplicationHandlerStop


def _user_id_arg(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    args = getattr(context, "args", None) or []
    return int(args[0]) if args and args[0].lstrip("-").isdigit() else None


async def cmd_ban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if not _is_admin(c, update):
        return
    uid = _user_id_arg(context)
    if uid is None:
        ids = sorted(_banned(c))
        listing = ", ".join(f"<code>{i}</code>" for i in ids) if ids else "nobody"
        await _reply(update, f"Banned: {listing}\n\nUse /ban &lt;user id&gt; (ids are in /status) "
                             "and /unban &lt;user id&gt;.")
        return
    if uid in c.settings.admin_ids:
        await _reply(update, "Admins can't be banned.")
        return
    c.db.ban(uid, update.effective_user.id if update.effective_user else None)
    _banned(c).add(uid)
    log.info("admin banned a user")
    await _reply(update, f"Banned <code>{uid}</code>. The bot will ignore them. /unban {uid} to undo.")


async def cmd_unban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    if not _is_admin(c, update):
        return
    uid = _user_id_arg(context)
    if uid is None:
        await _reply(update, "Use /unban &lt;user id&gt;. /ban alone lists banned users.")
        return
    found = c.db.unban(uid)
    _banned(c).discard(uid)
    await _reply(update, f"Unbanned <code>{uid}</code>." if found else f"<code>{uid}</code> wasn't banned.")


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


async def _ack(q, text: str | None = None) -> None:
    """Acknowledge a button tap. Taps made while the bot was offline are answered after a restart,
    but Telegram only accepts an acknowledgement within a short time ("Query is too old"); that is
    harmless, so carry on and still send the reply."""
    try:
        await q.answer(text)
    except BadRequest as exc:
        if "too old" not in str(exc).lower() and "query id is invalid" not in str(exc).lower():
            raise


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    q = update.callback_query
    try:
        action = parse_callback(q.data)
    except ValueError:
        await _ack(q, "This button has expired. Send /latest again.")
        return

    if action[0] == "latest":
        if _limited(c, update):
            await _ack(q, "One moment…")
            return
        await _ack(q)
        await _send_latest(update, c, action[1], action[2])

    elif action[0] == "more":
        if _limited(c, update):
            await _ack(q, "One moment…")
            return
        await _ack(q)
        try:  # the old More button goes away, so the chat doesn't fill with stale ones
            await q.edit_message_reply_markup(reply_markup=latest_keyboard(action[2], action[3]))
        except BadRequest:
            pass
        await _send_latest(update, c, action[2], action[3], page=action[1])

    elif action[0] == "menu":
        _, which, region, company = action
        build = {"r": region_picker, "c": company_picker, "b": latest_keyboard}[which]
        await _ack(q)
        try:
            await q.edit_message_reply_markup(reply_markup=build(region, company))
        except BadRequest as exc:  # double tap: "message is not modified"
            if "not modified" not in str(exc).lower():
                raise

    elif action[0] == "lang":
        c.db.set_lang(update.effective_chat.id, action[1])
        await _ack(q)
        await q.edit_message_text(
            f"Saved: news in <b>{LANGUAGES[action[1]][0]}</b>. Send /latest to see it. "
            "Questions can be asked in any language.", parse_mode=ParseMode.HTML)

    else:  # "pref"
        _, which, value = action
        chat_id = update.effective_chat.id
        region, company = c.db.get_prefs(chat_id)
        if which == "r":
            region = value
            text = region_saved_text(value)
        else:
            company = value
            text = company_saved_text(value)
        c.db.set_prefs(chat_id, region, company)
        await _ack(q)
        await q.edit_message_text(text, parse_mode=ParseMode.HTML)


# ------------------------------------------------------------------ plain-text messages (no LLM)
# Regions by NAME only: the codes "in", "us", "me" are everyday words ("nvidia in china", "tell us").
_TEXT_REGIONS = [
    ("cn", r"china|chinese|beijing|shanghai|shenzhen|\bprc\b|\bcn\b"),
    ("in", r"india|indian|bharat|bengaluru|bangalore|delhi|mumbai|hyderabad"),
    ("us", r"\busa\b|\bu\.s\.a?\.?|america|american|united states|silicon valley|(?-i:\bUS\b)"),
    ("uk", r"\buk\b|britain|british|england|london|united kingdom"),
    ("eu", r"\beu\b|europe|european|brussels"),
    ("jp", r"japan|japanese|tokyo|\bjp\b"),
    ("kr", r"korea|korean|seoul|\bkr\b"),
    ("me", r"middle east|\buae\b|dubai|abu dhabi|saudi|qatar|israel"),
    ("global", r"global|world|worldwide|international"),
]
_TEXT_REGION_RE = [(code, re.compile(p, re.I)) for code, p in _TEXT_REGIONS]
_GREETING_RE = re.compile(
    r"^\W*(hi+|hello+|hey+|hai|hlo+|helo+|hy+|heya|hiya|sup|wassup|namaste|namaskar(am)?|vanakkam|hola|yo|gm|"
    r"good (morning|afternoon|evening|day)|start|menu)\b", re.I)
_THANKS_RE = re.compile(r"\b(thanks?|thank (you|u)|thanku|thx|thnx|tnx|tq|ty|dhanyavad\w*)\b", re.I)
_YOU = r"(you|u|ya|yu)"  # chat shorthand: "what can u do"
_WHO = rf"({_YOU}|it|this( bot)?|the bot|bot)"
_HELP_RE = re.compile(
    rf"\b(help|commands?|how (do|does|to|can)|wh?at (can|do|does|will) {_WHO}( \w+)? do|wh?at (are|r) {_YOU}|"
    rf"who (are|r) {_YOU}|wh?at is this( bot)?|about (this|{_YOU})|features?|guide|instructions?)\b", re.I)
_THERE_RE = re.compile(rf"\b((are|r) )?{_YOU} there\b|\banyone (there|here)\b", re.I)
_NEWS_RE = re.compile(r"\b(news|latest|top|stories|story|updates?|headlines?|today|digest|what'?s new|all)\b", re.I)


def _first_match(text: str, patterns) -> str | None:
    best = None  # (position, value): the earliest mention wins
    for value, regexes in patterns:
        for rx in regexes:
            m = rx.search(text)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), value)
    return best[1] if best else None


def understand_text(text: str) -> tuple:
    """Map a free-text message to an action, by keywords only.
    Returns ("latest", region, company) with None = not mentioned, or ("greet",), ("thanks",), ("help",), ("unknown",)."""
    text = (text or "")[:300]
    company = _first_match(text, [(n, [re.compile(rf"\b{re.escape(n)}\b", re.I), *_COMPANY_RE[n]]) for n in COMPANIES])
    region = _first_match(text, [(code, [rx]) for code, rx in _TEXT_REGION_RE])
    if company or region:
        return ("latest", region, company)
    if _GREETING_RE.search(text) or _THERE_RE.search(text):
        return ("greet",)
    if _THANKS_RE.search(text):
        return ("thanks",)
    if _HELP_RE.search(text):
        return ("help",)
    if _NEWS_RE.search(text):
        return ("latest", None, None)
    return ("unknown",)


_SMALL_TALK_RE = re.compile(  # the whole message is just a greeting / thanks (+ maybe one word: "hi bot")
    rf"(?:{_GREETING_RE.pattern[1:]}|\W*{_THANKS_RE.pattern})(\s+\w+)?[\s\W]*$", re.I)


def is_small_talk(text: str) -> bool:
    return bool(_SMALL_TALK_RE.match((text or "").strip()))


async def _typing(update: Update) -> None:
    try:
        await update.effective_chat.send_action(ChatAction.TYPING)
    except Exception:
        pass  # cosmetic


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    msg = update.effective_message
    text = (msg.text if msg else "") or ""
    action = understand_text(text)
    chat = _chat(c)
    # Conversational answer by the LLM, except for plain greetings/thanks and help (instant, free, with buttons).
    if chat.available and not is_small_talk(text) and action[0] != "help":
        if _limited(c, update):
            return
        user_id = update.effective_user.id if update.effective_user else 0
        try:
            chat.take_quota(user_id)
        except ChatLimitReached as lim:
            if lim.first_time:
                await _reply(update, "You've reached today's limit for AI answers, so I'll show the standard "
                                     "results until tomorrow. 🙂")
        else:
            await _typing(update)
            region, company = (action[1], action[2]) if action[0] == "latest" else (None, None)
            try:
                reply = await asyncio.wait_for(
                    asyncio.to_thread(chat.answer, update.effective_chat.id, text, region, company),
                    timeout=CHAT_DEADLINE_S)
                await _reply(update, reply)
                return
            except Exception as exc:
                log.warning("chat answer failed, using keyword reply: %s",
                            "timed out" if isinstance(exc, TimeoutError) else str(exc)[:300])
        await _keyword_reply(update, c, action, cooldown_done=True)
        return
    await _keyword_reply(update, c, action)


async def _keyword_reply(update: Update, c: AppContext, action: tuple, cooldown_done: bool = False) -> None:
    user = update.effective_user
    if action[0] == "greet":
        await _reply(update, greeting(user.first_name if user else None, c.settings), start_keyboard())
    elif action[0] == "thanks":
        await _reply(update, "You're welcome! 🙂 Ask me anything about AI news, any time.")
    elif action[0] == "help":
        await _reply(update, help_text(c, update))
    elif action[0] == "latest":
        if not cooldown_done and _limited(c, update):
            return
        saved_region, saved_company = c.db.get_prefs(update.effective_chat.id)
        _, region, company = action
        # Like "/latest OpenAI": what the message names wins, saved defaults fill the rest.
        await _send_latest(update, c, region or saved_region, company or saved_company)
    else:
        await _reply(update, "Sorry, I didn't catch that. 🤔 Try <b>news</b>, a company (<i>OpenAI</i>, "
                             "<i>NVIDIA</i>) or a country (<i>India</i>, <i>China</i>), or tap a button:",
                     start_keyboard())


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


async def weekly_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    c = _ctx(context)
    try:
        ok = await asyncio.to_thread(publish_weekly, c.pipeline, c.publishers)
    except Exception:
        log.exception("weekly roundup crashed")
        ok = False
    if not ok:
        await _notify_admins(context, "⚠️ The weekly roundup could not be posted. Check the logs.")


SUBSCRIBER_PAUSE_S = 0.1  # stay far below Telegram's ~30 messages/second


async def send_subscriptions(context: ContextTypes.DEFAULT_TYPE) -> int:
    """The daily private digest for each subscriber (last 24 h, their filter). Users who blocked
    the bot are unsubscribed. Returns how many people got a message."""
    c = _ctx(context)
    sent = 0
    for row in c.db.subscriptions():
        chat_id, region, company = row["chat_id"], row["region"], row["company"]
        if chat_id in _banned(c):
            continue
        try:
            d = await asyncio.to_thread(c.pipeline.prepare_digest, region=region, company=company,
                                        limit=8, lookback_hours=24, lang=c.db.get_lang(chat_id))
            if not d.messages:
                continue
            for i, m in enumerate(d.messages):
                await context.bot.send_message(
                    chat_id, m, parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW,
                    reply_markup=latest_keyboard(region, company) if i == len(d.messages) - 1 else None)
                await asyncio.sleep(SUBSCRIBER_PAUSE_S)
            sent += 1
        except Forbidden:  # the user blocked the bot or deleted the chat
            c.db.unsubscribe(chat_id)
        except Exception as exc:
            log.warning("subscription digest failed: %s", type(exc).__name__)
    if sent:
        log.info("daily subscriptions sent to %d chats", sent)
    return sent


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
    if attempt == 0:  # personal digests once, independent of the channel's retries
        try:
            await send_subscriptions(context)
        except Exception:
            log.exception("subscription digests crashed")
    if ok:
        log.info("daily digest published (%d stories)", n)
        return
    if attempt < MAX_DIGEST_RETRIES:
        log.warning("digest delivery failed; retry %d/%d in 15 min", attempt + 1, MAX_DIGEST_RETRIES)
        context.job_queue.run_once(digest_job, 900, data=attempt + 1, name="digest-retry")
    else:
        await _notify_admins(context, "🚨 Daily digest failed after retries. Check the logs.")


CHAT_DEADLINE_S = 45  # an AI answer slower than this is dropped; the user gets the keyword reply instead
LATE_AFTER_S = 90  # a message this old when we see it arrived while the bot was offline
LATE_NOTE = "Sorry for the slow reply, I was offline for a bit 🙏 Here's my answer:"


async def note_if_late(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before every handler. Messages sent while the bot was down are delivered when it comes
    back (Telegram keeps them up to 24 h); apologise once per chat, then the normal handler answers."""
    if not isinstance(update, Update) or not update.message or not update.effective_chat:
        return
    if update.effective_chat.type != "private":
        return
    age = time.time() - update.message.date.timestamp()
    noted = context.application.bot_data.setdefault("late_noted", set())
    if age > LATE_AFTER_S and update.effective_chat.id not in noted:
        noted.add(update.effective_chat.id)
        try:
            await update.message.reply_text(LATE_NOTE)
        except Exception as exc:
            log.warning("late note failed: %s", type(exc).__name__)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("handler error: %s", type(context.error).__name__, exc_info=context.error)


async def _post_init(app: Application) -> None:
    # The bot's @username (known after login): channel digests tell readers where to ask questions.
    app.bot_data["ctx"].pipeline.bot_username = app.bot.username or ""
    await app.bot.set_my_commands(
        [
            BotCommand("latest", "📰 Today's top AI stories"),
            BotCommand("region", "🌍 Always show one region"),
            BotCommand("company", "🏢 Always follow one company"),
            BotCommand("subscribe", "🔔 Top stories here every morning"),
            BotCommand("language", "🌐 News in English, हिन्दी or తెలుగు"),
            BotCommand("help", "❓ How to use"),
        ]
    )
    # The greeting on the empty chat screen. Cosmetic: never block startup on it.
    try:
        await app.bot.set_my_description(BOT_DESCRIPTION)
        await app.bot.set_my_short_description(BOT_SHORT_DESCRIPTION)
    except Exception as exc:
        log.warning("could not set bot description: %s", type(exc).__name__)


def first_ingest_delay(db: Database, interval_s: float, now: float | None = None) -> float:
    """Seconds until the first fetch after a start. Restarts must not re-fetch every site (polite
    crawling; several restarts in a row got us rate-limited), so wait until a full interval has
    passed since the last fetch. Never fetched, or long ago: start after 5 s."""
    last = db.last_fetch_ts()
    if last is None:
        return 5.0
    return max(5.0, interval_s - ((now or time.time()) - last))


def build_application(ctx: AppContext) -> Application:
    s = ctx.settings
    if not s.telegram_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set (see .env.example)")
    app = Application.builder().token(s.telegram_token).post_init(_post_init).build()
    app.bot_data["ctx"] = ctx

    for name, fn in [
        ("start", cmd_start), ("help", cmd_help), ("latest", cmd_latest), ("region", cmd_region),
        ("company", cmd_company), ("regions", cmd_regions), ("companies", cmd_companies),
        ("sources", cmd_sources), ("status", cmd_status), ("ingest", cmd_ingest), ("publish", cmd_publish),
        ("ban", cmd_ban), ("unban", cmd_unban), ("subscribe", cmd_subscribe), ("unsubscribe", cmd_unsubscribe), ("language", cmd_language),
    ]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(TypeHandler(Update, block_banned), group=-2)  # first: banned users get nothing
    app.add_handler(TypeHandler(Update, note_if_late), group=-1)
    app.add_handler(CallbackQueryHandler(on_button))
    # Plain text, private chats only: in a group the bot would answer everybody's messages.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, on_text))
    app.add_error_handler(on_error)

    hh, mm = (int(x) for x in s.digest_time.split(":"))
    app.job_queue.run_repeating(ingest_job, interval=s.ingest_interval_min * 60,
                                first=first_ingest_delay(ctx.db, s.ingest_interval_min * 60), name="ingest")
    app.job_queue.run_daily(digest_job, time=dtime(hh, mm, tzinfo=ZoneInfo(s.timezone)), data=0, name="digest")
    weekly = parse_schedule(s.weekly_roundup)
    if weekly:
        day, wh, wm = weekly
        app.job_queue.run_daily(weekly_job, time=dtime(wh, wm, tzinfo=ZoneInfo(s.timezone)), days=(day,),
                                name="weekly")
    return app


def run_bot(ctx: AppContext) -> None:
    app = build_application(ctx)
    log.info("bot started; digest daily at %s %s", ctx.settings.digest_time, ctx.settings.timezone)
    # Keep messages sent while the bot was offline and answer them now (note_if_late apologises first).
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)
