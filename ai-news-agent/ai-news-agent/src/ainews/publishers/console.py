from __future__ import annotations

from .base import Publisher


class ConsolePublisher(Publisher):
    name = "console"

    def send(self, messages, chat_id=None) -> None:
        for m in messages:
            print(m)
            print("-" * 60)
