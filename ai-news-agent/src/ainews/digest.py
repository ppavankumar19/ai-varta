"""Format ranked articles into Telegram-HTML messages (<= 4096 chars each)."""
from __future__ import annotations

import html
import re
from datetime import datetime

from .models import Article

# Shown in this order, after "Top stories". Most readers come for launches; policy next because it
# changes what companies may do; research and general industry news after that.
# Normal case, not ALL CAPS: Telegram for Android measures bold text slightly too narrow, and
# wide bold capital lines spilled out of the message card on phones.
SECTIONS = [
    ("launches", "🚀 Launches &amp; models"),
    ("policy", "🏛 Policy &amp; regulation"),
    ("research", "🔬 Research"),
    ("industry", "📰 Industry &amp; business"),
]
TOP_N = 3            # "Top stories" block: best-ranked stories, any section
TOP_MIN_TOTAL = 6    # below this many stories a separate top block is just noise
FLAGS = {"us": "🇺🇸", "eu": "🇪🇺", "uk": "🇬🇧", "cn": "🇨🇳", "in": "🇮🇳", "jp": "🇯🇵", "kr": "🇰🇷", "me": "🌍", "global": "🌐"}
MSG_LIMIT = 3800  # Telegram hard limit is 4096; keep headroom


def section_of(a: Article) -> str:
    """Section by what the story is about. Source kind decides, except that a news outlet's story
    tagged as a model/product release counts as a launch (topic tags are too noisy for policy)."""
    if a.kind == "policy":
        return "policy"
    if a.kind == "research":
        return "research"
    if a.kind == "company" or {"models", "products"} & set(a.topics):
        return "launches"
    return "industry"


def _hashtags(a: Article, limit: int = 3) -> str:
    tags = [re.sub(r"\W", "", c) for c in a.companies] + list(a.topics)
    seen, out = set(), []
    for t in tags:
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append("#" + t)
    return " ".join(out[:limit])


def _age(published_ts: float, now_ts: float) -> str:
    if not published_ts or not now_ts:
        return ""
    mins = max(0, int((now_ts - published_ts) // 60))
    if mins < 60:
        return f"{max(mins, 1)}m ago"
    if mins < 24 * 60:
        return f"{mins // 60}h ago"
    return f"{mins // 1440}d ago"


def format_item(a: Article, number: int | None = None, now_ts: float | None = None) -> str:
    title = html.escape(a.title[:200])
    link = html.escape(a.url, quote=True)
    num = f"{number}. " if number else ""
    lines = [f'{num}<a href="{link}">{title}</a>']  # a plain link: long bold lines overflowed on Android
    if a.summary:
        lines.append(html.escape(a.summary[:300]))
    meta = [f'{FLAGS.get(a.region, "🌐")} {html.escape(a.source_name)}']
    age = _age(a.published_ts, now_ts or 0)
    if age:
        meta.append(age)
    tags = _hashtags(a)
    if tags:
        meta.append(html.escape(tags))
    lines.append(" · ".join(meta))
    return "\n".join(lines)


_PARTIAL_ENTITY = re.compile(r"&[#\w]{0,10}$")
_TAG = re.compile(r"<[^>]+>")


def _fit(block: str, limit: int) -> str:
    """Shrink an oversize block without producing broken Telegram HTML.

    Cutting HTML mid-tag or mid-entity makes Telegram reject the whole message, so oversize
    blocks lose their markup (text stays escaped) and any half-cut entity at the end."""
    if len(block) <= limit:
        return block
    plain = _TAG.sub("", block)[: limit - 1]
    return _PARTIAL_ENTITY.sub("", plain) + "…"


def split_parts(blocks: list[tuple[str, list]], limit: int = MSG_LIMIT) -> list[tuple[str, list]]:
    """Pack (text, article_ids) blocks into messages <= limit, keeping track of which
    articles each message carries (so delivery can be tracked per message)."""
    parts: list[tuple[str, list]] = []
    cur, ids = "", []
    for text, block_ids in blocks:
        text = _fit(text, limit)
        if cur and len(cur) + 2 + len(text) > limit:
            parts.append((cur, ids))
            cur, ids = text, list(block_ids)
        else:
            cur = f"{cur}\n\n{text}" if cur else text
            ids = ids + list(block_ids)
    if cur:
        parts.append((cur, ids))
    return parts


def split_messages(blocks: list[str], limit: int = MSG_LIMIT) -> list[str]:
    return [text for text, _ in split_parts([(b, []) for b in blocks], limit)]


def build_digest_parts(
    articles: list[Article],
    *,
    now: datetime,
    region: str | None = None,
    company: str | None = None,
    bot_username: str | None = None,
    start: int = 1,
    note: str = "",
) -> list[tuple[str, list]]:
    """Digest as a list of (message_html, [article ids in that message]).
    `bot_username` set = the channel version: the footer points readers to the bot (commands
    don't work in a channel); unset = a reply inside the bot chat (`/latest for more`).
    `articles` must be best-first (pipeline.select_diverse returns them that way).
    `start` > 1 = a "More" page: numbering continues and there is no Top stories block."""
    if not articles:
        return []
    now_ts = now.timestamp()
    filt = " · ".join(x for x in [
        f"{FLAGS.get(region, '')} {region.upper()}".strip() if region else "",
        html.escape(company) if company else "",
    ] if x)
    if start > 1:
        header = f"➕ <b>More stories</b> ({start}–{start + len(articles) - 1})"
    else:
        header = (f"🤖 <b>AI Varta · AI News Digest</b>\n"
                  f"📅 {now:%A, %d %b %Y} · {len(articles)} {'story' if len(articles) == 1 else 'stories'}")
    header += f"\n🔎 Filter: {filt}" if filt else ""
    blocks: list[tuple[str, list]] = [(header, [])]

    top = articles[:TOP_N] if len(articles) >= TOP_MIN_TOTAL and start == 1 else []
    groups = [("top", "🔥 Top stories", top)]
    rest = articles[len(top):]
    groups += [(key, label, [a for a in rest if section_of(a) == key]) for key, label in SECTIONS]

    number = start - 1
    for _, label, items in groups:
        for i, a in enumerate(items):
            number += 1
            text = format_item(a, number, now_ts)
            if i == 0:  # keep the heading glued to its first item
                text = f"<b>{label}</b>\n\n{text}"  # labels are HTML: never .upper() them (&amp;)
            blocks.append((text, [a.id]))
    n_src = len({a.source_id for a in articles})
    footer = f"<i>{len(articles)} stories from {n_src} sources · tap a headline to read"
    if bot_username:
        footer += f"</i>\n💬 Questions about this news? Ask @{html.escape(bot_username)}"
    else:
        footer += "</i>"
    if note:
        footer += f"\n<i>{html.escape(note)}</i>"
    blocks.append((footer, []))
    return split_parts(blocks)


def build_digest(
    articles: list[Article],
    *,
    now: datetime,
    region: str | None = None,
    company: str | None = None,
) -> list[str]:
    return [text for text, _ in build_digest_parts(articles, now=now, region=region, company=company)]
