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
) -> list[tuple[str, list]]:
    """Digest as a list of (message_html, [article ids in that message])."""
    if not articles:
        return []
    filt = " ".join(x for x in [FLAGS.get(region or "", "") + (f" {region.upper()}" if region else ""), company or ""] if x)
    header = f"🤖 <b>AI Digest</b> — {now:%d %b %Y}" + (f" · {html.escape(filt.strip())}" if filt.strip() else "")
    blocks: list[tuple[str, list]] = [(header, [])]
    for kind, label in SECTIONS:
        items = [a for a in articles if a.kind == kind]
        if not items:
            continue
        formatted = [(format_item(a), [a.id]) for a in items]
        first_text, first_ids = formatted[0]
        formatted[0] = (f"<b>{label}</b>\n\n{first_text}", first_ids)  # keep heading glued to first item
        blocks.extend(formatted)
    n_src = len({a.source_id for a in articles})
    blocks.append((f"<i>{len(articles)} stories from {n_src} sources · /latest for more</i>", []))
    return split_parts(blocks)


def build_digest(
    articles: list[Article],
    *,
    now: datetime,
    region: str | None = None,
    company: str | None = None,
) -> list[str]:
    return [text for text, _ in build_digest_parts(articles, now=now, region=region, company=company)]
