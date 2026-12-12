"""LLM chat assistant with a fake LLM (no network): grounding context, links, memory, limits, bot routing."""
import asyncio
import dataclasses
from types import SimpleNamespace

import pytest

from ainews.bot import on_text
from ainews.chat import CHAT_SYSTEM, HISTORY_TURNS, MAX_STORIES, ChatAssistant, ChatLimitReached, render_reply
from ainews.models import Article

from test_bot import _context, _update
from test_fixes import _big_pipeline


def _art(i, title="Story", url=None, source="Src", companies=(), region="us"):
    return Article(id=i, url=url or f"https://e.com/{i}", title=title, source_id="s", source_name=source,
                   kind="news", region=region, companies=list(companies), score=1)


class FakeLLM:
    use_llm = True

    def __init__(self, reply="Answer [ID].", fail=False):
        self.reply, self.fail, self.calls = reply, fail, []

    def complete(self, system, messages, max_tokens=1024, kind="summary"):
        self.calls.append((system, messages))
        if self.fail:
            raise RuntimeError("LLM down")
        if "[ID]" in self.reply:  # cite the first story the model was shown
            first_id = messages[-1]["content"].split("\n[", 1)[1].split("]", 1)[0]
            return self.reply.replace("[ID]", f"[{first_id}]")
        return self.reply


# ---------------------------------------------------------------- rendering
def test_render_lists_cited_stories_as_headline_links():
    stories = {7: _art(7, "GPT launch", "https://openai.com/a?x=1&y=2", "OpenAI"), 9: _art(9, "Nvidia chip")}
    out = render_reply("OpenAI shipped a model [7]. Nvidia too [9, 7]. Fake [12345].", stories)
    text, _, more = out.partition("\n\n📰 <b>Read more</b>\n")
    assert text == "OpenAI shipped a model. Nvidia too. Fake."      # no [n] markers, no stray gaps
    assert "[" not in out and "12345" not in out
    assert more.splitlines() == [
        '• <a href="https://openai.com/a?x=1&amp;y=2">GPT launch</a> · <i>OpenAI</i>',   # cited order, once each
        '• <a href="https://e.com/9">Nvidia chip</a> · <i>Src</i>',
    ]


def test_render_turns_markdown_bullets_into_bullets_and_no_list_without_citations():
    out = render_reply("Two things:\n- one [1]\n* two", {})
    assert out == "Two things:\n• one\n• two" and "Read more" not in out


def test_render_escapes_html_strips_markdown_and_model_urls():
    out = render_reply("**Big** <script>x</script> see https://evil.example/phish and www.bad.io now", {})
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert "**" not in out and "evil.example" not in out and "bad.io" not in out


# ---------------------------------------------------------------- context, memory
def _assistant(llm=None, n=3, **settings):
    p = _big_pipeline(n)
    p.run_ingest()
    s = dataclasses.replace(p.settings, **settings) if settings else p.settings
    return ChatAssistant(s, p.db, llm or FakeLLM()), p


def test_answer_sends_rules_stories_and_question():
    llm = FakeLLM()
    chat, _ = _assistant(llm)
    out = chat.answer(42, "what's new with nvidia?", company="NVIDIA")
    system, messages = llm.calls[0]
    assert system == CHAT_SYSTEM and "Never add news" in system
    prompt = messages[-1]["content"]
    assert prompt.startswith("<stories>") and "</stories>" in prompt and prompt.endswith("what's new with nvidia?")
    first_story = prompt.split("\n[", 1)[1]
    assert first_story.split("|")[0].endswith("NVIDIA reports record data centre revenue ")   # matching story first
    assert '<a href="https://site2.com/story">' in out and "Read more" in out


def test_follow_up_sees_history_and_history_is_capped():
    llm = FakeLLM()
    chat, _ = _assistant(llm)
    for i in range(HISTORY_TURNS + 2):
        chat.answer(42, f"question {i}")
    messages = llm.calls[-1][1]
    assert len(messages) == HISTORY_TURNS * 2 + 1                 # 3 earlier turns + the new question
    assert messages[0]["content"] == f"question {1}"              # oldest turns forgotten
    assert all("<stories>" not in m["content"] for m in messages[:-1])   # stories only in the latest turn
    chat.answer(99, "other chat")
    assert len(llm.calls[-1][1]) == 1                             # memory is per chat


def test_context_is_capped():
    chat, _ = _assistant(n=12)
    assert len(chat._stories(1, None, None)) <= MAX_STORIES


# ---------------------------------------------------------------- limits
def test_daily_limits_per_user_and_total_reset_next_day():
    now = [1_800_000_000.0]
    chat, _ = _assistant(chat_daily_limit_user=2, chat_daily_limit_total=3)
    chat.clock = lambda: now[0]
    chat.take_quota(1)
    chat.take_quota(1)
    with pytest.raises(ChatLimitReached) as e1:
        chat.take_quota(1)
    with pytest.raises(ChatLimitReached) as e2:
        chat.take_quota(1)
    assert e1.value.first_time and not e2.value.first_time      # told once
    chat.take_quota(2)                                            # 3rd answer of the day overall
    with pytest.raises(ChatLimitReached):
        chat.take_quota(3)                                        # total cap
    now[0] += 86400
    chat.take_quota(1)                                            # new day


# ---------------------------------------------------------------- bot routing
def _text_update(text, user_id=7):
    upd = _update(None, user_id=user_id)
    upd.effective_message.text = text
    upd.effective_user.first_name = "Ravi"
    return upd


def _ctx_with(llm, n=3):
    p = _big_pipeline(n)
    p.run_ingest()
    context = _context(p)
    app = context.application.bot_data["ctx"]
    app.chat = ChatAssistant(p.settings, p.db, llm)
    return context, app


def _sent(upd):
    return [c.args[0] for c in upd.effective_message.reply_text.await_args_list]


def test_question_gets_llm_answer():
    llm = FakeLLM("Nvidia had a record quarter [ID].")
    context, _ = _ctx_with(llm)
    upd = _text_update("how is nvidia doing?")
    asyncio.run(on_text(upd, context))
    (reply,) = _sent(upd)
    assert reply.startswith("Nvidia had a record quarter.") and "Read more" in reply and "[" not in reply


def test_plain_greeting_and_help_skip_the_llm():
    llm = FakeLLM()
    context, _ = _ctx_with(llm)
    for text in ("hi", "Thanks!", "what can u do"):
        asyncio.run(on_text(_text_update(text), context))
    assert llm.calls == []


def test_llm_failure_falls_back_to_keyword_reply_despite_cooldown():
    context, _ = _ctx_with(FakeLLM(fail=True))
    upd = _text_update("any nvidia news?")
    asyncio.run(on_text(upd, context))
    assert "NVIDIA reports record" in "".join(_sent(upd))         # the /latest-style list


def test_limit_reached_notice_once_then_keyword_replies():
    llm = FakeLLM()
    context, app = _ctx_with(llm)
    app.settings = dataclasses.replace(app.settings, chat_daily_limit_user=0)
    app.chat.s = app.settings
    first, second = _text_update("nvidia?", user_id=1), _text_update("nvidia?", user_id=1)
    asyncio.run(on_text(first, context))
    app.cooldown.clear()
    asyncio.run(on_text(second, context))
    assert "limit" in _sent(first)[0] and not any("limit" in t for t in _sent(second))
    assert llm.calls == []


def test_no_llm_configured_keeps_keyword_bot():
    context, app = _ctx_with(SimpleNamespace(use_llm=False))
    upd = _text_update("asdfgh")
    asyncio.run(on_text(upd, context))
    assert "didn't catch" in _sent(upd)[0]


def test_slow_llm_answer_hits_deadline_and_falls_back(monkeypatch):
    import time as _time
    import ainews.bot as bot

    class SlowLLM(FakeLLM):
        def complete(self, *a, **k):
            _time.sleep(0.5)
            return "too late [1]"
    monkeypatch.setattr(bot, "CHAT_DEADLINE_S", 0.1)
    context, _ = _ctx_with(SlowLLM())
    upd = _text_update("what is new with openai today?")
    asyncio.run(on_text(upd, context))
    sent = _sent(upd)
    assert sent and "too late" not in sent[-1]           # keyword reply, not the late AI answer


def test_rules_forbid_citing_in_refusals():
    assert "Never cite when you decline" in CHAT_SYSTEM and "Never confirm a claim" in CHAT_SYSTEM
