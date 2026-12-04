from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from ..db import Database
from ..models import RawItem
from ..net import Http
from ..normalize import clean_text
from .base import Fetcher

log = logging.getLogger(__name__)

_HEADINGS = "h1, h2, h3, h4, h5, h6"
# Human-readable dates seen on listing pages ("Oct 18, 2026", "18 October 2026", "2026-10-18").
_DATE_FORMATS = ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d", "%b %d %Y", "%B %d %Y")


def parse_date(raw: str) -> datetime | None:
    """ISO-8601 or a common human-readable date -> aware UTC datetime, else None."""
    s = re.sub(r"\s+", " ", (raw or "").strip()).replace("Sept ", "Sep ")
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        dt = None
        for fmt in _DATE_FORMATS:
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _nearby_date(anchor, own_url: str, item_urls: set[str], base_url: str, levels: int = 3) -> datetime | None:
    """Find a <time> inside the link or in its closest containers (the story's card).

    Climbing stops as soon as a container also holds a *different story's* link: any <time>
    above that point belongs to another story. Other links in the same card (category tag,
    image link to the same story) don't count."""
    node = anchor
    for _ in range(levels + 1):
        if node is None or not hasattr(node, "find"):
            break
        if node is not anchor:
            hrefs = {urljoin(base_url, x["href"]) for x in node.find_all("a", href=True)}
            if (hrefs & item_urls) - {own_url}:
                break
        t = node.find("time")
        if t is not None:
            return parse_date(t.get("datetime") or t.get_text(" ", strip=True))
        node = node.parent
    return None


def _title_and_text(anchor) -> tuple[str, str]:
    """Card links often wrap a headline plus a teaser; keep them apart."""
    heading = anchor.select_one(_HEADINGS)
    if heading is not None:
        teaser = anchor.find("p")
        return heading.get_text(" ", strip=True), clean_text(str(teaser)) if teaser else ""
    return anchor.get_text(" ", strip=True), ""


class HtmlFetcher(Fetcher):
    """Last resort for sites without a feed: collect article links from a listing page.

    Honours robots.txt. Relies on `link_selector` (CSS) and optional `url_contains`.
    Title = the heading inside the link if there is one (its <p> becomes the summary text),
    otherwise the link text. The publish date comes from a <time> in the story's card
    (`datetime` attribute or readable text); otherwise it is unknown (None) and the
    pipeline decides (see Pipeline.run_ingest).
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
        found: list[tuple] = []  # (anchor, url, title, text)
        seen: set[str] = set()
        for a in soup.select(src.link_selector):
            href = a.get("href")
            if not href:
                continue
            title, text = _title_and_text(a)
            if len(title) < 20:
                continue
            url = urljoin(src.url, href)
            if src.url_contains and src.url_contains not in url:
                continue
            if url in seen or url.rstrip("/") == src.url.rstrip("/"):
                continue
            seen.add(url)
            found.append((a, url, title, text))
            if len(found) >= src.max_items:
                break

        return [
            RawItem(source=src, title=title, url=url, text=text,
                    published=_nearby_date(a, url, seen, src.url))
            for a, url, title, text in found
        ]
