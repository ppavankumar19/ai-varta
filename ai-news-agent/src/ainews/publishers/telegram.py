"""Telegram Bot API publisher (plain HTTPS, runs fine inside worker threads)."""
from __future__ import annotations

import logging
import time

import httpx
from tenacity import before_sleep_log, retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from .base import PublishError, Publisher

log = logging.getLogger(__name__)


class _Retryable(Exception):
    pass


class TelegramPublisher(Publisher):
    name = "telegram"
    SEND_INTERVAL = 1.2  # channels allow ~20 msgs/min; stay under it

    def __init__(self, token: str, default_chat_id: str):
        if not token or not default_chat_id:
            raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHANNEL_ID are required for the telegram publisher")
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat = default_chat_id
        self._client = httpx.Client(timeout=20)
        self._last_send = 0.0

    def send(self, messages: list[str], chat_id: str | int | None = None) -> None:
        target = chat_id or self._chat
        for text in messages:
            # Spacing lives here (not between items of one call) because callers send one
            # message per call so that delivery can be tracked per message.
            wait = self._last_send + self.SEND_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                self._send_one(target, text)
            finally:
                self._last_send = time.monotonic()

    @retry(
        stop=stop_after_attempt(4),
        wait=wait_exponential_jitter(max=30),
        retry=retry_if_exception_type((httpx.TransportError, _Retryable)),
        before_sleep=before_sleep_log(log, logging.WARNING),
        reraise=True,
    )
    def _send_one(self, chat_id, text: str) -> None:
        r = self._client.post(
            self._url,
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True},
            },
        )
        if r.status_code == 429:
            retry_after = 5
            try:
                retry_after = int(r.json().get("parameters", {}).get("retry_after", 5))
            except Exception:
                pass
            time.sleep(min(retry_after, 60))
            raise _Retryable("rate limited")
        if r.status_code >= 500:
            raise _Retryable(f"telegram {r.status_code}")
        if r.status_code >= 400:
            # Never include the URL (it contains the token) in the error.
            raise PublishError(f"telegram rejected message ({r.status_code}): {r.text[:300]}")
