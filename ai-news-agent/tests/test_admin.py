"""Batch B: chat limits saved in the database, AI usage in /status, /ban and /unban."""
import asyncio
import dataclasses

import httpx
import pytest
from telegram.ext import ApplicationHandlerStop

from ainews.bot import ADMIN_HELP, block_banned, cmd_ban, cmd_status, cmd_unban, usage_lines
from ainews.chat import ChatAssistant, ChatLimitReached
from ainews.db import Database
from ainews.summarizer import Summarizer

from test_bot import _context, _tg_update, _update
from test_chat import FakeLLM, _assistant, _sent
from test_fixes import _big_pipeline
from test_llm import ART, _settings

ADMIN = 99


def _admin_ctx(n=2):
    p = _big_pipeline(n)
    p.settings = dataclasses.replace(p.settings, admin_ids=frozenset({ADMIN}))
    context = _context(p)
    context.application.bot_data["ctx"].settings = p.settings
    return context, context.application.bot_data["ctx"], p


# ---------------------------------------------------------------- limits survive a restart
def test_chat_limit_is_saved_across_restarts():
    chat, p = _assistant(chat_daily_limit_user=2)
    chat.take_quota(1)
    chat.take_quota(1)
    restarted = ChatAssistant(chat.s, p.db, FakeLLM())       # same database, fresh process state
    with pytest.raises(ChatLimitReached):
        restarted.take_quota(1)
    restarted.take_quota(2)                                    # other users unaffected


def test_old_days_are_cleaned_up():
    db = Database(":memory:")
    assert db.take_chat_answer("2026-12-11", 1, 5, 50)
    assert db.take_chat_answer("2026-12-12", 1, 5, 50)
    assert [tuple(r) for r in db.top_chat_users("2026-12-11")] == []
    assert [tuple(r) for r in db.top_chat_users("2026-12-12")] == [(1, 1)]


# ---------------------------------------------------------------- usage numbers
def test_llm_calls_and_tokens_are_recorded():
    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "Short."}}],
                                         "usage": {"prompt_tokens": 120, "completion_tokens": 30}})
    p = _big_pipeline(1)
    sm = Summarizer(_settings("gemini", keys={"gemini": "k"}), transport=httpx.MockTransport(handler))
    sm.usage_hook = p._record_llm_usage
    assert sm.summarize(ART) == "Short."
    sm.complete("sys", [{"role": "user", "content": "q"}], kind="chat")
    rows = {r["kind"]: tuple(r)[1:] for r in p.db.llm_usage(p.today())}
    assert rows == {"summary": (1, 0, 120, 30), "chat": (1, 0, 120, 30)}


def test_failed_call_is_counted_and_hook_errors_never_break_answers():
    def handler(request):
        return httpx.Response(400, json={"error": {"message": "bad key"}})
    seen = []
    sm = Summarizer(_settings("gemini", keys={"gemini": "k"}), transport=httpx.MockTransport(handler))
    sm.usage_hook = lambda *a: seen.append(a)
    sm.summarize(ART)                                          # falls back to the free summary
    assert seen == [("summary", False, 0, 0)]
    sm.usage_hook = lambda *a: 1 / 0
    sm.summarize(ART)                                          # no exception


def test_status_shows_usage_and_top_users_without_text():
    context, c, p = _admin_ctx()
    p.db.add_llm_usage(p.today(), "chat", True, 1000, 200)
    p.db.take_chat_answer(p.today(), 555, 30, 300)
    upd = _update(None, user_id=ADMIN)
    asyncio.run(cmd_status(upd, context))
    text = _sent(upd)[0]
    assert "AI today" in text and "chat: 1 calls, 0 failed" in text and "<code>555</code> (1)" in text
    assert usage_lines(_admin_ctx()[1])[0].startswith("<b>AI today</b>: no calls")


# ---------------------------------------------------------------- bans
def test_ban_and_unban_by_admin_only():
    context, c, p = _admin_ctx()
    context.args = ["555"]
    stranger = _update(None, user_id=1)
    asyncio.run(cmd_ban(stranger, context))
    assert _sent(stranger) == [] and p.db.banned_ids() == set()    # non-admins are ignored
    admin = _update(None, user_id=ADMIN)
    asyncio.run(cmd_ban(admin, context))
    assert p.db.banned_ids() == {555} and "Banned <code>555</code>" in _sent(admin)[-1]
    context.args = []
    asyncio.run(cmd_ban(admin, context))
    assert "<code>555</code>" in _sent(admin)[-1]                  # /ban alone lists them
    context.args = [str(ADMIN)]
    asyncio.run(cmd_ban(admin, context))
    assert "can't be banned" in _sent(admin)[-1]
    context.args = ["555"]
    asyncio.run(cmd_unban(admin, context))
    assert p.db.banned_ids() == set() and c.banned == set()
    assert "/ban" in ADMIN_HELP and "/unban" in ADMIN_HELP


def test_banned_user_gets_nothing_others_pass():
    context, c, p = _admin_ctx()
    p.db.ban(5, ADMIN)                                             # saved earlier, e.g. before a restart
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(block_banned(_tg_update(1, chat_id=5), context))
    asyncio.run(block_banned(_tg_update(1, chat_id=6), context))  # not banned: continues


def test_bad_ban_argument_shows_usage():
    context, c, p = _admin_ctx()
    context.args = ["abc"]
    admin = _update(None, user_id=ADMIN)
    asyncio.run(cmd_unban(admin, context))
    assert "Use /unban" in _sent(admin)[0]
