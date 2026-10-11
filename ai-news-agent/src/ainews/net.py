"""Polite HTTP client: per-host throttle, retries with backoff, conditional GET support."""
from __future__ import annotations

import logging
import threading
import time
from urllib.parse import urlsplit

import httpx
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

log = logging.getLogger(__name__)


class RetryableHTTP(Exception):
    pass


class Http:
    def __init__(self, user_agent: str, min_interval: float = 1.0, timeout: float = 20.0):
        self.client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "*/*"},
            timeout=timeout,
            follow_redirects=True,
        )
        self.min_interval = min_interval
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def _throttle(self, url: str) -> None:
        host = urlsplit(url).netloc
        with self._lock:
            wait = self._last.get(host, 0.0) + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()

    def get(self, url: str, headers: dict | None = None) -> httpx.Response:
        """GET with throttle + retry on network errors, 429 and 5xx. 304 is returned as-is."""
        self._throttle(url)

        @retry(
            stop=stop_after_attempt(3),
            wait=wait_exponential_jitter(max=15),
            retry=retry_if_exception_type((httpx.TransportError, RetryableHTTP)),
            before_sleep=before_sleep_log(log, logging.WARNING),
            reraise=True,
        )
        def _do() -> httpx.Response:
            r = self.client.get(url, headers=headers)
            if r.status_code in (429, 500, 502, 503, 504):
                raise RetryableHTTP(f"HTTP {r.status_code} for {url}")
            if r.status_code == 304:
                return r
            r.raise_for_status()
            return r

        return _do()

    def close(self) -> None:
        self.client.close()
