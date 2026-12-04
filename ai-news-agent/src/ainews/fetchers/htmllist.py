from __future__ import annotations

import logging
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from ..db import Database
from ..models import RawItem
from ..net import Http
from .base import Fetcher

log = logging.getLogger(__name__)


def _nearby_date(anchor, levels: int = 3) -> datetime | None:
    """Find <time datetime="..."> inside the link or in its closest containers (a card/teaser)."""
    node = anchor
    for _ in range(levels + 1):
        if node is None:
            break
        # Stop once the container holds other links too: we've left this item's card and any
        # <time> found further up would belong to a different story.
        if node is not anchor and len(node.find_all("a", href=True)) > 1:
            break
        t = node.find("time", attrs={"datetime": True}) if hasattr(node, "find") else None
        if t is not None:
            try:
                dt = datetime.fromisoformat(t["datetime"].strip().replace("Z", "+00:00"))
            except ValueError:
                return None
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        node = node.parent
    return None


class HtmlFetcher(Fetcher):
    """Last resort for sites without a feed: collect article links from a listing page.

    Honours robots.txt. Relies on `link_selector` (CSS) and optional `url_contains`.
    The publish date is read from a nearby <time datetime="..."> when the page has one;
    otherwise it is left unknown (None) and the pipeline decides (see Pipeline.run_ingest).
    """

    def _allowed(self, http: Http, url: str) -> bool:
        parts = urlsplit(url)
        robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
        rp = RobotFileParser()
        try:
            rp.parse(http.get(robots_url).text.splitlines())
        except Exception:
            return True  # no robots.txt reachable -> allowed
        return rp.can_fetch(http.client.headers.get("User-Agent", "*"), url)

    def fetch(self, http: Http, db: Database) -> list[RawItem]:
        src = self.source
        if not src.link_selector:
            raise ValueError("html source requires link_selector")
        if not self._allowed(http, src.url):
            raise PermissionError(f"robots.txt disallows fetching {src.url}")

        soup = BeautifulSoup(http.get(src.url).text, "lxml")
        seen: set[str] = set()
        items: list[RawItem] = []
        for a in soup.select(src.link_selector):
            href = a.get("href")
            title = a.get_text(" ", strip=True)
            if not href or len(title) < 20:
                continue
            url = urljoin(src.url, href)
            if src.url_contains and src.url_contains not in url:
                continue
            if url in seen or url.rstrip("/") == src.url.rstrip("/"):
                continue
            seen.add(url)
            items.append(RawItem(source=src, title=title, url=url, published=_nearby_date(a), text=""))
            if len(items) >= src.max_items:
                break
        return items
