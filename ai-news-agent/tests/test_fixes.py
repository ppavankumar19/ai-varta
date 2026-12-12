"""Regression tests for the fixes on the cleanup branch."""
from datetime import datetime, timezone

import httpx
import pytest

from ainews.config import SourceConfig, load_settings
from ainews.db import Database
from ainews.digest import MSG_LIMIT, split_messages, split_parts
from ainews.fetchers.htmllist import HtmlFetcher, parse_date
from ainews.fetchers.rss import RssFetcher
from ainews.pipeline import Pipeline, publish_daily
from ainews.publishers.telegram import TelegramPublisher
from ainews.tagging import tag_article

NEWS = SourceConfig(id="t", name="T", type="rss", url="http://x/feed", region="us", kind="news")


# ---------------------------------------------------------------- partial delivery
def _now_rss():
    return datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")


HEADLINES = [
    "OpenAI unveils reasoning model for scientists",
    "EU regulators open probe into chatbot data practices",
    "NVIDIA reports record data centre revenue",
    "Mistral raises funding to expand in Asia",
    "India launches national compute programme for startups",
    "DeepSeek publishes open weights coding assistant",
    "UK AI Security Institute releases evaluation toolkit",
    "Alibaba Qwen team ships multilingual speech system",
    "Anthropic adds memory feature to Claude apps",
    "Researchers find benchmark contamination in popular datasets",
    "Samsung partners with chip designers on HBM supply",
    "Meta expands Llama licence for academic users",
]


def _many_item_feed(n: int) -> str:
    # Clearly distinct stories (no fuzzy merges) with long descriptions -> several messages.
    items = "".join(
        f"<item><title>{HEADLINES[i]}</title>"
        f"<link>https://site{i}.com/story</link><pubDate>{_now_rss()}</pubDate>"
        f"<description>{('The artificial intelligence announcement was described in detail today. ' * 6)}"
        f"</description></item>"
        for i in range(n)
    )
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>{items}</channel></rss>'


class FakeHttp:
    def __init__(self, body: str, status: int = 200, headers=None):
        self.body, self.status, self.headers = body, status, headers or {}
        self.client = httpx.Client()

    def get(self, url, headers=None):
        return httpx.Response(self.status, content=self.body.encode(), headers=self.headers,
                              request=httpx.Request("GET", url))


class FlakyPublisher:
    """Accepts the first `ok_first` messages, then fails until `heal()` is called."""
    name = "flaky"

    def __init__(self, ok_first: int):
        self.ok_first, self.sent, self.broken = ok_first, [], False

    def heal(self):
        self.ok_first = 10**9

    def send(self, messages, chat_id=None):
        for m in messages:
            if len(self.sent) >= self.ok_first:
                raise RuntimeError("telegram down")
            self.sent.append(m)


def _big_pipeline(n=12):
    src = SourceConfig(id=f"s{n}", name="Feed", type="rss", url="http://x/feed", region="us", kind="news")
    settings = load_settings()
    import dataclasses
    settings = dataclasses.replace(settings, per_source_cap=50, digest_size=n)
    return Pipeline(settings, Database(":memory:"), [src], FakeHttp(_many_item_feed(n)))


def test_partial_failure_retry_does_not_repeat_delivered_stories(monkeypatch):
    import functools
    import ainews.digest as digest_mod
    # Small message limit so 12 stories span several Telegram messages.
    monkeypatch.setattr(digest_mod, "split_parts", functools.partial(split_parts, limit=1200))
    p = _big_pipeline(12)
    assert p.run_ingest().new == 12
    assert len(p.prepare_digest(unposted_only=True).messages) >= 2, "test needs a multi-message digest"

    pub = FlakyPublisher(ok_first=1)
    n1, ok1 = publish_daily(p, [pub])
    assert not ok1 and 0 < n1 < 12                    # first message went out, the rest failed

    pub.heal()
    n2, ok2 = publish_daily(p, [pub])                 # the 15-min retry
    assert ok2 and n1 + n2 == 12                      # every story delivered exactly once

    delivered = [h for m in pub.sent for h in HEADLINES if h in m]
    assert sorted(delivered) == sorted(HEADLINES)     # each story exactly once


def test_one_failing_publisher_does_not_block_the_other():
    p = _big_pipeline(5)
    p.run_ingest()
    good, bad = FlakyPublisher(ok_first=10**9), FlakyPublisher(ok_first=0)
    n, ok = publish_daily(p, [bad, good])
    assert ok and n == 5 and good.sent and not bad.sent


def test_telegram_publisher_spaces_messages(monkeypatch):
    pub = TelegramPublisher("123:abc", "@chan")
    sends, sleeps = [], []
    monkeypatch.setattr(pub, "_send_one", lambda chat, text: sends.append(text))
    monkeypatch.setattr("ainews.publishers.telegram.time.sleep", lambda s: sleeps.append(s))
    pub.send(["a"])
    pub.send(["b"])                                   # separate call, still spaced
    assert sends == ["a", "b"] and len(sleeps) == 1 and sleeps[0] > 1.0


# ---------------------------------------------------------------- message splitting
def test_split_parts_tracks_ids():
    parts = split_parts([("head", []), ("x" * 2000, [1]), ("y" * 2000, [2]), ("foot", [])])
    assert [ids for _, ids in parts] == [[1], [2]]
    assert all(len(t) <= MSG_LIMIT for t, _ in parts)


def test_oversize_block_is_cut_without_broken_html():
    block = "<b>Title</b>\n" + "word &amp; " * 1000 + '<a href="https://e.com">Read</a>'
    (msg,) = split_messages([block])
    assert len(msg) <= MSG_LIMIT
    assert "<" not in msg and ">" not in msg          # no half-open tags
    tail = msg[-12:]
    assert "&" not in tail or "&amp;" in tail         # no half-cut entity at the end


# ---------------------------------------------------------------- RSS cache validators
def test_etag_not_saved_when_feed_unparseable():
    db = Database(":memory:")
    src = SourceConfig(id="r", name="R", type="rss", url="http://x/feed")
    with pytest.raises(ValueError):
        RssFetcher(src).fetch(FakeHttp("<<<not a feed", headers={"etag": '"v1"'}), db)
    assert db.get_source_state("r") == (None, None)


def test_etag_saved_after_good_feed():
    db = Database(":memory:")
    src = SourceConfig(id="r", name="R", type="rss", url="http://x/feed")
    RssFetcher(src).fetch(FakeHttp(_many_item_feed(1), headers={"etag": '"v1"'}), db)
    assert db.get_source_state("r")[0] == '"v1"'


# ---------------------------------------------------------------- tagging false positives
@pytest.mark.parametrize("title,company", [
    ("A meta-analysis of LLM benchmarks", None),
    ("Meta releases Llama 5", "Meta"),
    ("Ascending GPU prices squeeze startups", None),
    ("Huawei Ascend 910C chips ship to Chinese labs", "Huawei"),
])
def test_company_false_positives(title, company):
    companies = tag_article(title, "", NEWS).companies
    assert (company in companies) if company else companies == []


def test_policy_words():
    assert "policy" in tag_article("EU AI Act enters into force", "", NEWS).topics
    assert "policy" in tag_article("Senate passes AI bill", "", NEWS).topics
    assert "policy" not in tag_article("Bill Gates says AI will change schools", "", NEWS).topics
    assert "policy" not in tag_article("Stocks act strangely as AI hype grows", "", NEWS).topics
    assert (tag_article("Bill Gates talks AI", "", NEWS).score
            < tag_article("Senate passes AI bill", "", NEWS).score)


# ---------------------------------------------------------------- undated / HTML items
LISTING = """<html><body>
<div class="card"><time datetime="{recent}">x</time><a href="/news/fresh-launch">Fresh launch of a new frontier model</a></div>
<div class="card"><a href="/news/old-one">An older announcement from the archive page</a></div>
</body></html>"""


class HtmlHttp(FakeHttp):
    def get(self, url, headers=None):
        if url.endswith("robots.txt"):
            return httpx.Response(404, request=httpx.Request("GET", url))
        return super().get(url, headers)


def _html_src():
    return SourceConfig(id="h", name="H", type="html", url="https://lab.example/news", kind="company",
                        link_selector="a[href^='/news/']", url_contains="/news/")


def test_html_fetcher_reads_time_tag():
    recent = datetime.now(timezone.utc).isoformat()
    items = HtmlFetcher(_html_src()).fetch(HtmlHttp(LISTING.format(recent=recent)), Database(":memory:"))
    dated = {i.url.rsplit("/", 1)[1]: i.published for i in items}
    assert dated["fresh-launch"] is not None and dated["old-one"] is None


def test_first_fetch_undated_items_are_baselined_not_posted():
    recent = datetime.now(timezone.utc).isoformat()
    http = HtmlHttp(LISTING.format(recent=recent))
    p = Pipeline(load_settings(), Database(":memory:"), [_html_src()], http)
    rep = p.run_ingest()
    assert rep.new == 1                                   # only the dated, fresh story counts
    digest = "\n".join(p.prepare_digest(lookback_hours=72).messages)
    assert "Fresh launch" in digest and "older announcement" not in digest

    # Later fetch: a genuinely new undated link now counts as new (stamped now).
    http.body = http.body.replace("</body>", '<a href="/news/brand-new">Brand new undated story on the page</a></body>')
    assert p.run_ingest().new == 1
    assert "Brand new undated" in "\n".join(p.prepare_digest(lookback_hours=72).messages)


# ---------------------------------------------------------------- card-style listing pages
CARDS = """<html><body>
<article><header><a href="/news/category">Announcements</a><time>Oct 18, 2026</time></header>
  <a href="/news/fund" aria-hidden="true"><img alt="x"></a>
  <a href="/news/fund"><h3>Investing in the public benefit</h3><p>We are committing shares to a new fund.</p></a>
</article>
<article><header><a href="/news/category">Announcements</a></header>
  <a href="/news/undated"><h3>A story card that shows no date at all</h3></a>
</article>
</body></html>"""


def test_html_cards_heading_title_readable_date_and_card_boundary():
    items = HtmlFetcher(_html_src()).fetch(HtmlHttp(CARDS), Database(":memory:"))
    by_url = {i.url.rsplit("/", 1)[1]: i for i in items}
    assert set(by_url) == {"fund", "undated"}                 # category link (short text) is not a story
    fund = by_url["fund"]
    assert fund.title == "Investing in the public benefit"  # heading only, teaser kept apart
    assert fund.text == "We are committing shares to a new fund."
    assert fund.published == datetime(2026, 10, 18, tzinfo=timezone.utc)  # category link didn't stop the search
    assert by_url["undated"].published is None              # didn't borrow the other card's date


@pytest.mark.parametrize("raw,expected", [
    ("2026-10-18T09:30:00Z", datetime(2026, 10, 18, 9, 30, tzinfo=timezone.utc)),
    ("Oct 18, 2026", datetime(2026, 10, 18, tzinfo=timezone.utc)),
    ("October 18, 2026", datetime(2026, 10, 18, tzinfo=timezone.utc)),
    ("18 Oct 2026", datetime(2026, 10, 18, tzinfo=timezone.utc)),
    ("Sept 3, 2026", datetime(2026, 9, 3, tzinfo=timezone.utc)),
    ("yesterday", None),
    ("", None),
])
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


# ---------------------------------------------------------------- duplicate counted once
def test_same_duplicate_copy_is_counted_once_across_polls():
    now = _now_rss()
    feed = ('<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
            f'<item><title>Joint statement on transition to post-quantum cryptography</title>'
            f'<link>https://a.com/pq</link><pubDate>{now}</pubDate><description>AI labs agree.</description></item>'
            f'<item><title>Joint statement on the transition to post-quantum cryptography</title>'
            f'<link>https://b.com/pq</link><pubDate>{now}</pubDate><description>AI labs agree.</description></item>'
            '</channel></rss>')
    src = SourceConfig(id="d", name="D", type="rss", url="http://x/feed", region="us", kind="news")
    p = Pipeline(load_settings(), Database(":memory:"), [src], FakeHttp(feed))
    reports = [p.run_ingest() for _ in range(3)]           # hourly polls, feed unchanged
    assert [(r.new, r.dups) for r in reports] == [(1, 1), (0, 0), (0, 0)]
    (art,) = p.db.candidates(0)
    assert art.dup_count == 1                               # not 3


# ---------------------------------------------------------------- llama.cpp / text_from
@pytest.mark.parametrize("text,is_meta", [
    ("Meta releases Llama 5 with longer context", True),
    ("Startup fine-tunes a Llama model for legal work", True),
    ("Run MedGemma 2 with Ollama, llama.cpp and MLX", False),
    ("A new llama-cpp release speeds up local inference", False),
])
def test_llama_cpp_is_not_meta(text, is_meta):
    assert ("Meta" in tag_article(text, "", NEWS).companies) is is_meta


TWO_FIELDS = ('<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
              '<channel><title>t</title><item><title>The latest AI news we announced this month</title>'
              '<link>https://g.com/a</link><description>iframe showing a hero asset moving through cards</description>'
              '<content:encoded><![CDATA[<img src="x.webp">Here are the latest AI updates from this month.]]></content:encoded>'
              '</item></channel></rss>')


@pytest.mark.parametrize("text_from,expected", [
    ("summary", "iframe showing a hero asset moving through cards"),   # default unchanged
    ("content", "Here are the latest AI updates from this month."),    # opt-in per source
])
def test_rss_text_from(text_from, expected):
    src = SourceConfig(id="g", name="G", type="rss", url="http://x/feed", text_from=text_from)
    (item,) = RssFetcher(src).fetch(FakeHttp(TWO_FIELDS), Database(":memory:"))
    assert item.text == expected


def test_text_from_is_validated(tmp_path):
    from ainews.config import load_sources
    f = tmp_path / "s.yaml"
    f.write_text('sources:\n  - {id: a, name: A, type: rss, url: "http://x", text_from: body}\n')
    with pytest.raises(ValueError, match="text_from"):
        load_sources(f)

