from __future__ import annotations

from ..config import Settings
from .base import PublishError, Publisher
from .console import ConsolePublisher
from .telegram import TelegramPublisher

__all__ = ["Publisher", "PublishError", "build_publishers", "build_region_publishers"]


def build_publishers(settings: Settings) -> list[Publisher]:
    """Register new delivery channels here (email, Slack, Discord, RSS out, ...)."""
    out: list[Publisher] = []
    for name in settings.publishers:
        if name == "telegram":
            out.append(TelegramPublisher(settings.telegram_token, settings.telegram_channel))
        elif name == "console":
            out.append(ConsolePublisher())
        else:
            raise ValueError(f"unknown publisher '{name}'")
    return out


def build_region_publishers(settings: Settings) -> dict[str, Publisher]:
    """REGION_CHANNELS="cn=@ai_news_cn,in=@ai_news_in" -> one Telegram publisher per region channel."""
    return {
        region: TelegramPublisher(settings.telegram_token, channel)
        for region, channel in settings.region_channels.items()
    }
