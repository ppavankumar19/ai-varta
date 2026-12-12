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


# ---------------------------------------------------------------- digest layout (2026-12-12)
from ainews.digest import build_digest_parts, section_of  # noqa: E402
from ainews.models import Article  # noqa: E402


def _art(i, kind="news", topics=(), score=1.0, hours_old=2):
    now = datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc).timestamp()
    return Article(id=i, url=f"https://e.com/{i}", title=f"Story {i}", source_id=f"s{i}", source_name=f"Src{i}",
                   kind=kind, region="us", score=score, topics=list(topics), published_ts=now - hours_old * 3600)


def test_section_of():
    assert section_of(_art(1, "policy")) == "policy"
    assert section_of(_art(1, "research")) == "research"
    assert section_of(_art(1, "company")) == "launches"
    assert section_of(_art(1, "news", ["models"])) == "launches"      # news outlet reporting a release
    assert section_of(_art(1, "news", ["policy"])) == "industry"      # topic tags too noisy for policy
    assert section_of(_art(1, "news")) == "industry"


def test_digest_puts_top_stories_first_then_sections_in_order():
    # Best-first input: the policy story ranks 1st, so it must lead "Top stories", not wait for its section.
    arts = [_art(1, "policy"), _art(2, "company"), _art(3, "news"), _art(4, "research"), _art(5, "news"),
            _art(6, "policy"), _art(7, "company")]
    text = "\n".join(t for t, _ in build_digest_parts(arts, now=datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc)))
    order = ["Top stories", "Launches &amp; models", "Policy &amp; regulation", "Research", "Industry &amp; business"]
    positions = [text.index(h) for h in order]
    assert positions == sorted(positions)
    assert text.index(">Story 1<") < text.index("Launches")              # top-ranked policy story leads
    assert "&AMP;" not in text and "2h ago" in text and "🟢" not in text


def test_small_digest_has_no_top_block_and_ids_are_kept():
    arts = [_art(1, "company"), _art(2, "policy")]
    parts = build_digest_parts(arts, now=datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc))
    assert "Top stories" not in parts[0][0]
    assert sorted(i for _, ids in parts for i in ids) == [1, 2]


def test_channel_digest_footer_points_to_bot_private_reply_does_not():
    arts = [_art(1, "company"), _art(2, "policy")]
    now = datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc)
    channel = build_digest_parts(arts, now=now, bot_username="Ai_Vartha_Bot")[-1][0]
    private = build_digest_parts(arts, now=now)[-1][0]
    assert "Ask @Ai_Vartha_Bot" in channel and "/latest" not in channel
    assert "tap a headline" in private and "Ask @" not in private


def test_publish_daily_uses_channel_footer():
    p = _big_pipeline(2)
    p.bot_username = "Ai_Vartha_Bot"
    p.run_ingest()
    pub = FlakyPublisher(ok_first=99)
    publish_daily(p, [pub])
    assert "Ask @Ai_Vartha_Bot" in pub.sent[-1]
    assert "Ask @" not in p.prepare_digest().messages[-1]      # /latest-style reply unchanged


# ---------------------------------------------------------------- topic hashtags need real evidence (Batch C)
@pytest.mark.parametrize("title,text,has_policy", [
    # one passing word deep in the text is not enough
    ("TCS Unveils Agentic AI Tool for US Health Insurers", "Insurers face government scrutiny on costs.", False),
    # headline evidence, including regulator names and consultations
    ("MHRA seeks views on software and AI medical devices", "", True),
    ("TRAI's draft telecom AI guidelines explained", "", True),
    # repeated in the text
    ("New rules for chatbots", "The regulator said compliance is required. Regulation starts in May.", True),
])
def test_topic_needs_headline_or_two_mentions(title, text, has_policy):
    assert ("policy" in tag_article(title, text, NEWS).topics) is has_policy


def test_summary_prompt_bans_hype():
    from ainews.summarizer import LLM_SYSTEM
    assert "No hype" in LLM_SYSTEM and "<article>" in LLM_SYSTEM


@pytest.mark.parametrize("title,region", [
    ("Samsung unveils an on-device AI chip", "kr"),
    ("SoftBank invests in a new AI data centre", "jp"),
    ("Dubai launches an AI licence for startups", "me"),
    ("DeepSeek releases a reasoning model", "cn"),
    ("Infosys signs an AI deal", "in"),
])
def test_home_market_names_tag_the_region(title, region):
    assert region in tag_article(title, "", NEWS).regions


def test_new_regional_sources_load():
    from pathlib import Path
    from ainews.config import load_sources
    ids = {s.id: s for s in load_sources(Path(__file__).parent.parent / "config" / "sources.yaml")}
    assert {"scmp-tech", "japan-today-tech", "nikkei-asia", "businesskorea", "wamda", "yourstory"} <= set(ids)
    assert ids["japan-today-tech"].region == "global"          # wire-heavy: region comes from keywords


def test_no_all_caps_headings_or_bold_headlines_for_android():
    arts = [_art(i, k) for i, k in enumerate(["policy", "company", "news", "research", "news", "policy", "company"], 1)]
    text = "\n".join(t for t, _ in build_digest_parts(arts, now=datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc)))
    assert "TOP STORIES" not in text and "LAUNCHES" not in text
    assert "<b>1." not in text and '1. <a href="https://e.com/' in text      # headline = plain link
