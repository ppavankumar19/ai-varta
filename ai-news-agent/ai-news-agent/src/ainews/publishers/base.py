from __future__ import annotations

from abc import ABC, abstractmethod


class PublishError(Exception):
    """Non-retryable publishing failure."""


class Publisher(ABC):
    name = "base"

    @abstractmethod
    def send(self, messages: list[str], chat_id: str | int | None = None) -> None:
        """Deliver messages in order. Raise on failure (after its own retries)."""
