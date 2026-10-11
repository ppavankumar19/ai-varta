from __future__ import annotations

from ..config import SourceConfig
from .base import Fetcher
from .hn import HackerNewsFetcher
from .htmllist import HtmlFetcher
from .rss import RssFetcher

# Register new fetcher types here (e.g. "api", "arxiv", "hn").
FETCHERS: dict[str, type[Fetcher]] = {
    "rss": RssFetcher,
    "atom": RssFetcher,
    "html": HtmlFetcher,
    "hn": HackerNewsFetcher,
}


def get_fetcher(source: SourceConfig) -> Fetcher:
    try:
        return FETCHERS[source.type](source)
    except KeyError:
        raise ValueError(f"unknown source type '{source.type}' for {source.id}") from None
