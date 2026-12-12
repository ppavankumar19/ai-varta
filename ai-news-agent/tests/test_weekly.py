"""Weekly roundup (Batch D)."""
import pytest

from ainews.weekly import WEEKLY_SYSTEM, build_weekly, parse_schedule, publish_weekly

from test_fixes import FlakyPublisher, _big_pipeline


class FakeLLM:
    use_llm = True

    def __init__(self, text="Chips and models led the week [1, 2]. See [99] <b>x</b> https://evil.example **bold**."):
        self.text, self.calls = text, []

    def complete(self, system, messages, max_tokens=1024, kind="summary"):
        self.calls.append((system, messages, kind))
        return self.text


@pytest.mark.parametrize("value,expected", [
    ("sun 18:00", (0, 18, 0)), ("Saturday 9:30", (6, 9, 30)), ("off", None), ("", None),
])
def test_parse_schedule(value, expected):
    assert parse_schedule(value) == expected


@pytest.mark.parametrize("bad", ["sun", "funday 10:00", "mon 25:00"])
def test_parse_schedule_rejects_bad_values(bad):
    with pytest.raises(ValueError):
        parse_schedule(bad)


def _pipeline(n=12, llm=None):
    p = _big_pipeline(n)
    p.run_ingest()
    if llm:
        p.summarizer = llm
    return p


def test_weekly_without_llm_is_a_numbered_list():
    msgs = build_weekly(_pipeline())
    text = "\n".join(msgs)
    assert "Week in AI" in text and "Top stories of the week" in text
    assert "1. <a href=" in text and "10. <a href=" in text and "11. <a href=" not in text


def test_weekly_intro_is_grounded_and_sanitised():
    llm = FakeLLM()
    p = _pipeline(llm=llm)
    p.bot_username = "Ai_Vartha_Bot"
    text = "\n".join(build_weekly(p))
    system, messages, kind = llm.calls[0]
    assert system == WEEKLY_SYSTEM and kind == "weekly" and "<stories>" in messages[0]["content"]
    assert "led the week [1, 2]" in text                  # valid references kept
    assert "[99]" not in text and "evil.example" not in text and "**" not in text
    assert "&lt;b&gt;x&lt;/b&gt;" in text                  # model text is escaped
    assert "Ask @Ai_Vartha_Bot" in text


def test_weekly_llm_failure_posts_list_only():
    class Broken(FakeLLM):
        def complete(self, *a, **k):
            raise RuntimeError("down")
    text = "\n".join(build_weekly(_pipeline(llm=Broken())))
    assert "Top stories of the week" in text


def test_quiet_week_is_skipped_and_stories_stay_unposted():
    assert build_weekly(_pipeline(2)) == []
    p = _pipeline()
    pub = FlakyPublisher(ok_first=99)
    assert publish_weekly(p, [pub]) and pub.sent
    assert p.prepare_digest(unposted_only=True).article_ids     # daily digest unaffected
