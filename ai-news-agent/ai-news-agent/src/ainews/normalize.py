"""Cleaning + canonical identity of articles."""
from __future__ import annotations

import hashlib
import re
import warnings
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup, MarkupResemblesLocatorWarning

warnings.filterwarnings("ignore", category=MarkupResemblesLocatorWarning)

_TRACKING = {"fbclid", "gclid", "ref", "ref_src", "mc_cid", "mc_eid", "cmpid", "ncid", "source"}
_BOILERPLATE = re.compile(r"\s*The post .{0,200}? appeared first on .{0,100}?\.?\s*$", re.I)


def clean_text(markup: str, limit: int = 1500) -> str:
    if not markup:
        return ""
    text = BeautifulSoup(markup, "lxml").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    text = _BOILERPLATE.sub("", text)
    return text[:limit]


def clean_title(title: str) -> str:
    return re.sub(r"\s+", " ", BeautifulSoup(title or "", "lxml").get_text(" ", strip=True)).strip()


def canonical_url(url: str) -> str:
    p = urlsplit(url.strip())
    host = p.netloc.lower().removeprefix("www.")
    query = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=True)
        if k.lower() not in _TRACKING and not k.lower().startswith("utm_")
    ]
    path = p.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))


def url_hash(canonical: str) -> str:
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()


def title_norm(title: str) -> str:
    t = re.sub(r"[^\w\s]", " ", title.lower())
    return re.sub(r"\s+", " ", t).strip()
