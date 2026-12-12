"""Settings (from environment / .env) and the source registry (config/sources.yaml)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(os.getenv("AINEWS_HOME") or Path(__file__).resolve().parents[2])
load_dotenv(ROOT / ".env")

VALID_KINDS = {"news", "company", "policy", "research"}
VALID_TYPES = {"rss", "atom", "html", "hn"}
VALID_TEXT_FROM = {"summary", "content"}


def _get(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _path(name: str, default: str) -> Path:
    raw = _get(name, default)
    if raw == ":memory:":
        return Path(raw)
    p = Path(raw)
    return p if p.is_absolute() else ROOT / p


@dataclass(frozen=True)
class Settings:
    db_path: Path
    sources_file: Path
    log_dir: Path
    telegram_token: str
    telegram_channel: str
    admin_ids: frozenset
    timezone: str
    digest_time: str
    weekly_roundup: str     # "sun 18:00" (day + time in TIMEZONE) or "off"
    ingest_interval_min: int
    digest_size: int
    lookback_hours: int
    max_item_age_hours: int
    per_source_cap: int
    dedupe_threshold: int
    alert_after_failures: int
    publishers: tuple
    llm_provider: str      # none | gemini | anthropic | openai | groq | ollama
    llm_api_keys: dict     # provider -> key, from GEMINI_API_KEY / ANTHROPIC_API_KEY / ...
    llm_model: str         # "" = the provider's default (summarizer.PROVIDERS)
    llm_base_url: str      # "" = the provider's default address (e.g. a remote Ollama)
    healthcheck_url: str
    user_agent: str
    http_min_interval: float
    breaking_threshold: float
    breaking_max_per_day: int
    region_channels: dict
    backup_keep: int
    chat_daily_limit_user: int = 30    # LLM chat answers per user per day
    chat_daily_limit_total: int = 300  # LLM chat answers per day, all users


def _parse_pairs(raw: str) -> dict:
    """'cn=@ai_news_cn, in=@ai_news_in' -> {'cn': '@ai_news_cn', 'in': '@ai_news_in'}"""
    out = {}
    for part in raw.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() and v.strip():
                out[k.strip().lower()] = v.strip()
    return out


def load_settings() -> Settings:
    admin_raw = _get("TELEGRAM_ADMIN_IDS").replace(" ", "")
    return Settings(
        db_path=_path("DB_PATH", "data/ainews.db"),
        sources_file=_path("SOURCES_FILE", "config/sources.yaml"),
        log_dir=_path("LOG_DIR", "logs"),
        telegram_token=_get("TELEGRAM_BOT_TOKEN"),
        telegram_channel=_get("TELEGRAM_CHANNEL_ID"),
        admin_ids=frozenset(int(x) for x in admin_raw.split(",") if x),
        timezone=_get("TIMEZONE", "UTC"),
        digest_time=_get("DIGEST_TIME", "08:00"),
        weekly_roundup=_get("WEEKLY_ROUNDUP", "sun 18:00"),
        ingest_interval_min=int(_get("INGEST_INTERVAL_MIN", "60")),
        digest_size=int(_get("DIGEST_SIZE", "12")),
        lookback_hours=int(_get("LOOKBACK_HOURS", "30")),
        max_item_age_hours=int(_get("MAX_ITEM_AGE_HOURS", "72")),
        per_source_cap=int(_get("PER_SOURCE_CAP", "3")),
        dedupe_threshold=int(_get("DEDUPE_THRESHOLD", "82")),
        alert_after_failures=int(_get("ALERT_AFTER_FAILURES", "3")),
        publishers=tuple(p.strip() for p in _get("PUBLISHERS", "console").split(",") if p.strip()),
        llm_provider=_get("LLM_PROVIDER", "none").lower(),
        llm_api_keys={
            "gemini": _get("GEMINI_API_KEY"),
            "anthropic": _get("ANTHROPIC_API_KEY"),
            "openai": _get("OPENAI_API_KEY"),
            "groq": _get("GROQ_API_KEY"),
        },
        llm_model=_get("LLM_MODEL"),
        llm_base_url=_get("LLM_BASE_URL"),
        healthcheck_url=_get("HEALTHCHECK_URL"),
        user_agent=_get(
            "USER_AGENT",
            "ainews-bot/0.1 (+personal news digest; contact: set USER_AGENT in .env)",
        ),
        http_min_interval=float(_get("HTTP_MIN_INTERVAL", "1.0")),
        breaking_threshold=float(_get("BREAKING_THRESHOLD", "0")),
        breaking_max_per_day=int(_get("BREAKING_MAX_PER_DAY", "3")),
        region_channels=_parse_pairs(_get("REGION_CHANNELS")),
        backup_keep=int(_get("BACKUP_KEEP", "7")),
        chat_daily_limit_user=int(_get("CHAT_DAILY_LIMIT_USER", "30")),
        chat_daily_limit_total=int(_get("CHAT_DAILY_LIMIT_TOTAL", "300")),
    )


@dataclass(frozen=True)
class SourceConfig:
    id: str
    name: str
    type: str
    url: str
    region: str = "global"
    country: str = ""
    kind: str = "news"
    weight: float = 1.0
    enabled: bool = True
    ai_filter: bool = False
    max_items: int = 30
    link_selector: str = ""
    url_contains: str = ""
    companies: tuple = ()
    text_from: str = "summary"  # rss/atom: which entry field feeds the summary ("summary" or "content")


def load_sources(path: Path) -> list[SourceConfig]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out: list[SourceConfig] = []
    seen: set[str] = set()
    for i, raw in enumerate(data.get("sources", [])):
        for req in ("id", "name", "type", "url"):
            if req not in raw:
                raise ValueError(f"sources[{i}] missing required field '{req}'")
        if raw["id"] in seen:
            raise ValueError(f"duplicate source id '{raw['id']}'")
        if raw["type"] not in VALID_TYPES:
            raise ValueError(f"{raw['id']}: type must be one of {sorted(VALID_TYPES)}")
        kind = raw.get("kind", "news")
        if kind not in VALID_KINDS:
            raise ValueError(f"{raw['id']}: kind must be one of {sorted(VALID_KINDS)}")
        text_from = raw.get("text_from", "summary")
        if text_from not in VALID_TEXT_FROM:
            raise ValueError(f"{raw['id']}: text_from must be one of {sorted(VALID_TEXT_FROM)}")
        seen.add(raw["id"])
        out.append(
            SourceConfig(
                id=raw["id"],
                name=raw["name"],
                type=raw["type"],
                url=raw["url"],
                region=str(raw.get("region", "global")).lower(),
                country=raw.get("country", ""),
                kind=kind,
                weight=float(raw.get("weight", 1.0)),
                enabled=bool(raw.get("enabled", True)),
                ai_filter=bool(raw.get("ai_filter", False)),
                max_items=int(raw.get("max_items", 30)),
                link_selector=raw.get("link_selector", ""),
                url_contains=raw.get("url_contains", ""),
                companies=tuple(raw.get("companies", []) or []),
                text_from=text_from,
            )
        )
    return out
