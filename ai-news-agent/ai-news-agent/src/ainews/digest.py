"""Format ranked articles into Telegram-HTML messages (<= 4096 chars each)."""
from __future__ import annotations

import html
import re
from datetime import datetime

from .models import Article

SECTIONS = [
    ("policy", "🏛 Policy &amp; Regulation"),
    ("company", "🏢 Company &amp; Product Updates"),
    ("research", "🔬 Research"),
    ("news", "📰 Industry News"),
]
FLAGS = {"us": "🇺🇸", "eu": "🇪🇺", "uk": "🇬🇧", "cn": "🇨🇳", "in": "🇮🇳", "jp": "🇯🇵", "kr": "🇰🇷", "me": "🌍", "global": "🌐"}
IMPACT = {"high": "🔥 ", "medium": "⭐ ", "low": ""}
TONE = {"positive": "🟢", "negative": "🔴", "neutral": ""}
MSG_LIMIT = 3800  # Telegram hard limit is 4096; keep headroom


def _hashtags(a: Article, limit: int = 4) -> str:
    tags = [re.sub(r"\W", "", c) for c in a.companies] + list(a.topics)
    seen, out = set(), []
    for t in tags:
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append("#" + t)
    return " ".join(out[:limit])


def format_item(a: Article) -> str:
    title = html.escape(a.title[:200])
    link = html.escape(a.url, quote=True)
    lines = [f"{IMPACT[a.impact]}<b>{title}</b>"]
    if a.summary:
        lines.append(html.escape(a.summary[:300]))
    meta = f'{FLAGS.get(a.region, "🌐")} {html.escape(a.source_name)} {TONE[a.tone]} · <a href="{link}">Read</a>'
    lines.append(meta.replace("  ", " "))
    tags = _hashtags(a)
    if tags:
        lines.append(html.escape(tags))
    return "\n".join(lines)


def split_messages(blocks: list[str], limit: int = MSG_LIMIT) -> list[str]:
    messages, cur = [], ""
    for b in blocks:
        b = b[:limit]
        if cur and len(cur) + 2 + len(b) > limit:
            messages.append(cur)
            cur = b
        else:
            cur = f"{cur}\n\n{b}" if cur else b
    if cur:
        messages.append(cur)
    return messages


def build_digest(
    articles: list[Article],
    *,
    now: datetime,
    region: str | None = None,
    company: str | None = None,
) -> list[str]:
    if not articles:
        return []
    filt = " ".join(x for x in [FLAGS.get(region or "", "") + (f" {region.upper()}" if region else ""), company or ""] if x)
    header = f"🤖 <b>AI Digest</b> — {now:%d %b %Y}" + (f" · {html.escape(filt.strip())}" if filt.strip() else "")
    blocks = [header]
    for kind, label in SECTIONS:
        items = [a for a in articles if a.kind == kind]
        if not items:
            continue
        formatted = [format_item(a) for a in items]
        formatted[0] = f"<b>{label}</b>\n\n{formatted[0]}"  # keep heading glued to first item
        blocks.extend(formatted)
    n_src = len({a.source_id for a in articles})
    blocks.append(f"<i>{len(articles)} stories from {n_src} sources · /latest for more</i>")
    return split_messages(blocks)
