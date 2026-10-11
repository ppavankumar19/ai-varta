import time
from datetime import datetime, timezone

import httpx

from ainews.config import SourceConfig, load_settings, load_sources, ROOT
from ainews.db import Database
from ainews.dedupe import find_near_duplicate
from ainews.digest import MSG_LIMIT, split_messages, format_item
from ainews.models import Article
from ainews.normalize import canonical_url, clean_text, title_norm, url_hash
from ainews.pipeline import Pipeline, publish_daily
from ainews.summarizer import extractive_summary
from ainews.tagging import looks_like_ai, tag_article

SRC = SourceConfig(id="t", name="Test", type="rss", url="http://x/feed", region="us", kind="company", weight=1.0)


def test_canonical_url_strips_tracking():
    a = canonical_url("http://www.Example.com/post/?utm_source=x&id=3#frag")
    b = canonical_url("https://example.com/post?id=3")
    assert a == b and url_hash(a) == url_hash(b)


def test_near_duplicate_detected_and_distinct_kept():
    recent = {1: title_norm("OpenAI launches GPT-6 with new reasoning mode")}
    assert find_near_duplicate(title_norm("OpenAI launches new GPT-6 with reasoning mode"), recent) == 1
    assert find_near_duplicate(title_norm("EU finalises guidance for general purpose AI models"), recent) is None


def test_tagging_company_region_score():
    t = tag_article("OpenAI launches new model in India", "The company announced a $2 billion plan.", SRC)
    assert "OpenAI" in t.companies
    assert "in" in t.regions and "us" in t.regions
    clickbait = tag_article("Best AI tools: how to pick", "", SRC)
    assert t.score > clickbait.score


def test_ai_filter():
    assert looks_like_ai("New LLM beats benchmark")
    assert not looks_like_ai("Best pizza in town, said the mayor")


def test_extractive_summary_limits():
    text = "First sentence is long enough to count here. Second sentence also long enough to keep. Third one." * 3
    s = extractive_summary(text, "Title")
    assert 0 < len(s) <= 262


def test_split_messages_respects_limit():
    blocks = ["x" * 1500 for _ in range(10)]
    msgs = split_messages(blocks)
    assert all(len(m) <= MSG_LIMIT for m in msgs) and len(msgs) > 1


def test_format_item_escapes_html():
    a = Article(id=1, url="https://e.com/a?x=1&y=2", title="<script>alert(1)</script> & co", source_id="s",
                source_name="S<>", kind="news", region="us", score=1)
    out = format_item(a)
    assert "<script>" not in out and "&amp;y=2" in out


def test_sources_yaml_valid():
    sources = load_sources(ROOT / "config" / "sources.yaml")
    assert len([s for s in sources if s.enabled]) >= 10
    assert len({s.id for s in sources}) == len(sources)


FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>OpenAI launches GPT-6 with new reasoning mode</title><link>https://a.com/1?utm_source=rss</link>
<pubDate>{now}</pubDate><description>&lt;p&gt;OpenAI today released a new model with better reasoning. It is available now to all users.&lt;/p&gt;</description></item>
<item><title>OpenAI launches new GPT-6 with reasoning mode</title><link>https://b.com/other</link>
<pubDate>{now}</pubDate><description>Same story, other outlet. Reported by many people today.</description></item>
<item><title>Local bakery wins award for best sourdough bread</title><link>https://a.com/3</link>
<pubDate>{now}</pubDate><description>Not about artificial anything.</description></item>
<item><title>Ancient AI story from last year, long stale</title><link>https://a.com/old</link>
<pubDate>Mon, 01 Jan 2024 00:00:00 GMT</pubDate><description>old</description></item>
</channel></rss>"""


class FakeHttp:
    def __init__(self, body: str):
        self.body = body
        self.client = httpx.Client()

    def get(self, url, headers=None):
        return httpx.Response(200, content=self.body.encode(), request=httpx.Request("GET", url))


class Capture:
    name = "capture"
    def __init__(self): self.sent = []
    def send(self, messages, chat_id=None): self.sent.extend(messages)


def _pipeline(ai_filter=True):
    now = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    src = SourceConfig(id="f", name="Feed", type="rss", url="http://x/feed", region="us",
                       kind="company", weight=1.2, ai_filter=ai_filter)
    return Pipeline(load_settings(), Database(":memory:"), [src], FakeHttp(FEED.format(now=now)))


def test_end_to_end_ingest_dedupe_digest_publish():
    p = _pipeline()
    rep = p.run_ingest()
    assert rep.new == 1 and rep.dups == 1          # stale + non-AI dropped, near-duplicate merged
    assert p.run_ingest().new == 0                  # idempotent
    cap = Capture()
    n, ok = publish_daily(p, [cap])
    assert (n, ok) == (1, True) and "GPT-6" in cap.sent[0] and "OpenAI" in cap.sent[0]
    assert publish_daily(p, [cap]) == (0, True)    # already posted -> nothing re-posted


def test_failure_logging_and_alert():
    class Boom(FakeHttp):
        def get(self, url, headers=None):
            raise httpx.ConnectError("down")
    p = _pipeline()
    p.http = Boom("")
    alerts = []
    for _ in range(p.settings.alert_after_failures):
        alerts += p.run_ingest().alerts
    assert len(alerts) == 1 and p.db.consecutive_failures("f") == 3


# ---------------- Phase 2 ----------------
import dataclasses, json
from ainews.config import _parse_pairs
from ainews.fetchers.hn import HackerNewsFetcher
from ainews.pipeline import publish_breaking


def test_parse_region_channels():
    assert _parse_pairs("cn=@a, IN = @b ,bad") == {"cn": "@a", "in": "@b"}


def test_hn_fetcher_filters_low_points():
    body = json.dumps({"hits": [
        {"title": "New LLM released", "url": "https://x.com/a", "points": 120, "objectID": "1", "created_at_i": int(time.time())},
        {"title": "Meh post", "url": "https://x.com/b", "points": 3, "objectID": "2", "created_at_i": int(time.time())},
        {"title": "Ask HN: AI?", "url": None, "points": 50, "objectID": "3", "created_at_i": int(time.time())},
    ]})
    src = SourceConfig(id="hn", name="HN", type="hn", url="http://x/api")
    class H:
        def get(self, url, headers=None):
            return httpx.Response(200, content=body.encode(), request=httpx.Request("GET", url))
    items = HackerNewsFetcher(src).fetch(H(), Database(":memory:"))
    assert [i.title for i in items] == ["New LLM released", "Ask HN: AI?"]
    assert items[1].url.endswith("item?id=3")


def test_breaking_alert_threshold_cap_and_no_double_post():
    p = _pipeline()
    p.run_ingest()
    p.settings = dataclasses.replace(p.settings, breaking_threshold=0)
    assert publish_breaking(p, [Capture()]) == 0            # disabled by default
    p.settings = dataclasses.replace(p.settings, breaking_threshold=1.0, breaking_max_per_day=1)
    cap = Capture()
    assert publish_breaking(p, [cap]) == 1 and "Breaking" in cap.sent[0]
    assert publish_breaking(p, [cap]) == 0                   # daily cap / already sent
    assert publish_daily(p, [cap]) == (0, True)              # excluded from digest


def test_regional_digest_does_not_consume_stories():
    p = _pipeline()
    p.run_ingest()
    regional = Capture()
    n, ok = publish_daily(p, [regional], region="us", mark=False)
    assert n == 1 and ok
    main = Capture()
    assert publish_daily(p, [main])[0] == 1                  # still available for the main digest


def test_backup_and_migration(tmp_path):
    db = Database(tmp_path / "a.db")
    db.set_prefs(1, "cn", None)
    for _ in range(3):
        out = db.backup(tmp_path / "b", keep=2)
        time.sleep(1.1)
    assert out.exists() and len(list((tmp_path / "b").glob("*.db"))) == 2
    assert Database(out).get_prefs(1) == ("cn", None)
