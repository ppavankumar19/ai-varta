"""/subscribe personal daily digests (Batch D)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from telegram.error import Forbidden

from ainews.bot import HELP, cmd_subscribe, cmd_unsubscribe, send_subscriptions

from test_bot import _context, _update
from test_chat import _sent
from test_fixes import _big_pipeline


def _setup(n=6):
    p = _big_pipeline(n)
    p.run_ingest()
    context = _context(p)
    return context, p


def _private(user_id=7):
    upd = _update(None, chat_id=user_id, user_id=user_id)
    upd.effective_chat.type = "private"
    return upd


def test_subscribe_uses_saved_prefs_and_args_override():
    context, p = _setup()
    p.db.set_prefs(7, "in", None)
    upd = _private()
    asyncio.run(cmd_subscribe(upd, context))
    assert [tuple(r) for r in p.db.subscriptions()] == [(7, "in", None)] and "India" in _sent(upd)[0]
    context.args = ["OpenAI"]
    asyncio.run(cmd_subscribe(upd, context))
    assert [tuple(r) for r in p.db.subscriptions()] == [(7, "in", "OpenAI")]   # update, not a duplicate
    asyncio.run(cmd_unsubscribe(upd, context))
    assert p.db.subscriptions() == [] and "Unsubscribed" in _sent(upd)[-1]
    asyncio.run(cmd_unsubscribe(upd, context))
    assert "weren't subscribed" in _sent(upd)[-1]
    assert "/subscribe" in HELP


def test_subscribe_refused_in_groups():
    context, p = _setup()
    upd = _update(None, chat_id=-100)
    upd.effective_chat.type = "group"
    asyncio.run(cmd_subscribe(upd, context))
    assert p.db.subscriptions() == [] and "private chat" in _sent(upd)[0]


def _job_context(context, send):
    return SimpleNamespace(application=context.application, bot=SimpleNamespace(send_message=send))


def test_daily_send_goes_to_each_subscriber_and_drops_blocked_users(monkeypatch):
    import ainews.bot as bot
    monkeypatch.setattr(bot, "SUBSCRIBER_PAUSE_S", 0)
    context, p = _setup()
    p.db.subscribe(1, None, None)
    p.db.subscribe(2, None, None)
    p.db.subscribe(3, "jp", None)          # nothing from Japan: no empty message

    async def send(chat_id, text, **kw):
        if chat_id == 2:
            raise Forbidden("bot was blocked by the user")
    sender = AsyncMock(side_effect=send)
    n = asyncio.run(send_subscriptions(_job_context(context, sender)))
    assert n == 1
    chats = {c.args[0] for c in sender.await_args_list}
    assert 1 in chats and 3 not in chats
    assert [r["chat_id"] for r in p.db.subscriptions()] == [1, 3]       # blocked user removed


def test_banned_subscriber_gets_nothing(monkeypatch):
    import ainews.bot as bot
    monkeypatch.setattr(bot, "SUBSCRIBER_PAUSE_S", 0)
    context, p = _setup()
    p.db.subscribe(5, None, None)
    p.db.ban(5, 99)
    sender = AsyncMock()
    assert asyncio.run(send_subscriptions(_job_context(context, sender))) == 0 and not sender.await_args_list
