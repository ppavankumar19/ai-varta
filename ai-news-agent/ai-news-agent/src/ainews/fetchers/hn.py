from __future__ import annotations

from datetime import datetime, timezone

from ..db import Database
from ..models import RawItem
from ..net import Http
from ..normalize import clean_title
from .base import Fetcher

MIN_POINTS = 30


class HackerNewsFetcher(Fetcher):
    """Hacker News via the free Algolia API. `url` is a full search URL, e.g.
    https://hn.algolia.com/api/v1/search_by_date?tags=story&query=AI&hitsPerPage=40
    Low-score stories are dropped (MIN_POINTS) to keep noise out."""

    def fetch(self, http: Http, db: Database) -> list[RawItem]:
        data = http.get(self.source.url).json()
        items: list[RawItem] = []
        for h in data.get("hits", []):
            title = clean_title(h.get("title") or "")
            if not title or (h.get("points") or 0) < MIN_POINTS:
                continue
            url = h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}"
            created = h.get("created_at_i")
            published = datetime.fromtimestamp(created, tz=timezone.utc) if created else None
            items.append(RawItem(self.source, title, url, published, ""))
        return items[: self.source.max_items]
