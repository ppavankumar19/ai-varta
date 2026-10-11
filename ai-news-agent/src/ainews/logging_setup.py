from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from .config import Settings


def setup_logging(settings: Settings, level: int = logging.INFO) -> None:
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    root.addHandler(stream)
    fileh = RotatingFileHandler(
        settings.log_dir / "ainews.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    fileh.setFormatter(fmt)
    root.addHandler(fileh)
    # SECURITY: httpx logs full request URLs at INFO, and Telegram Bot API URLs contain the
    # bot token. Keep these loggers at WARNING so the token never reaches log files.
    for noisy in ("httpx", "httpcore", "telegram", "apscheduler"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
