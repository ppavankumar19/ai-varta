from __future__ import annotations

from datetime import datetime, timezone

import feedparser

from ..db import Database
from ..models import RawItem
from ..net import Http
from ..normalize import clean_text, clean_title
from .base import Fetcher


def _entry_dt(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None


class RssFetcher(Fetcher):
    """RSS 2.0 / Atom via feedparser, with ETag / Last-Modified conditional requests."""

    def fetch(self, http: Http, db: Database) -> list[RawItem]:
        src = self.source
        etag, modified = db.get_source_state(src.id)
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if modified:
            headers["If-Modified-Since"] = modified

        resp = http.get(src.url, headers=headers)
        if resp.status_code == 304:
            return []

        parsed = feedparser.parse(resp.content)
        if parsed.bozo and not parsed.entries:
            raise ValueError(f"unparseable feed: {parsed.bozo_exception}")
        # Save cache validators only after a successful parse; otherwise the next poll would get
        # 304 Not Modified and silently skip the items we failed to read.
        db.set_source_state(src.id, resp.headers.get("etag"), resp.headers.get("last-modified"))

        items: list[RawItem] = []
        for e in parsed.entries[: src.max_items]:
            link, title = e.get("link"), clean_title(e.get("title", ""))
            if not link or not title:
                continue
            content = e["content"][0].get("value", "") if e.get("content") else ""
            summary = e.get("summary") or e.get("description") or ""
            # Default: the feed's summary/description (usually a clean teaser). Some feeds put
            # something else there (Google's blog: image alt text), so a source can opt into
            # `text_from: content`. Either way, fall back to the other field if one is empty.
            raw = (content or summary) if src.text_from == "content" else (summary or content)
            items.append(
                RawItem(source=src, title=title, url=link, published=_entry_dt(e), text=clean_text(raw))
            )
        return items
