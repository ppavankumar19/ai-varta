"""Inline buttons: callback data validation and the button handler (fake Telegram objects, no network)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from ainews.bot import (
    AppContext, company_picker, latest_keyboard, on_button, parse_callback, pref_company_keyboard,
    pref_region_keyboard, region_picker,
)
from ainews.tagging import COMPANIES, REGION_CODES

from test_fixes import _big_pipeline


def _all_data(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


ALL_KEYBOARDS = [
    latest_keyboard(None, None), latest_keyboard("in", "Hugging Face"),
    region_picker("cn", "OpenAI"), company_picker(None, "Hugging Face"),
    pref_region_keyboard(), pref_company_keyboard(),
]


def test_every_button_fits_telegram_limit_and_parses():
    for kb in ALL_KEYBOARDS:
        for data in _all_data(kb):
            assert len(data.encode()) <= 64, data
            parse_callback(data)                    # must not raise


def test_pickers_offer_every_region_and_company():
    assert {d.split(":")[1] for d in _all_data(region_picker(None, None))} >= REGION_CODES
    assert {d.split(":")[2] for d in _all_data(company_picker(None, None))} >= set(COMPANIES)
    assert {d.split(":")[2] for d in _all_data(pref_region_keyboard())} >= REGION_CODES
    assert {d.split(":")[2] for d in _all_data(pref_company_keyboard())} >= set(COMPANIES)


@pytest.mark.parametrize("data,expected", [
    ("l:cn:OpenAI", ("latest", "cn", "OpenAI")),
    ("l:*:*", ("latest", None, None)),
    ("l:*:hugging face", ("latest", None, "Hugging Face")),   # canonical name
    ("m:r:us:*", ("menu", "r", "us", None)),
    ("p:r:*", ("pref", "r", None)),
    ("p:c:NVIDIA", ("pref", "c", "NVIDIA")),
])
def test_parse_callback_valid(data, expected):
    assert parse_callback(data) == expected


@pytest.mark.parametrize("data", [None, "", "l:mars:*", "l:cn:Acme", "m:x:us:*", "p:r", "z:1:2", "l:cn:OpenAI:extra"])
def test_parse_callback_rejects_bad_or_forged_data(data):
    with pytest.raises(ValueError):
        parse_callback(data)


# ---------------------------------------------------------------- handler
def _update(data, chat_id=42, user_id=7):
    query = SimpleNamespace(data=data, answer=AsyncMock(), edit_message_reply_markup=AsyncMock(),
                            edit_message_text=AsyncMock())
    message = SimpleNamespace(reply_text=AsyncMock())
    return SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(id=chat_id),
                           effective_user=SimpleNamespace(id=user_id), effective_message=message)


def _context(pipeline):
    ctx = AppContext(settings=pipeline.settings, db=pipeline.db, pipeline=pipeline, publishers=[])
    return SimpleNamespace(application=SimpleNamespace(bot_data={"ctx": ctx}), args=[])


def test_pref_button_saves_default_and_keeps_the_other_filter():
    p = _big_pipeline(3)
    p.db.set_prefs(42, None, "OpenAI")
    upd = _update("p:r:in")
    asyncio.run(on_button(upd, _context(p)))
    assert p.db.get_prefs(42) == ("in", "OpenAI")
    upd.callback_query.answer.assert_awaited()
    assert "India" in upd.callback_query.edit_message_text.await_args.args[0]


def test_menu_button_swaps_keyboard_in_place():
    p = _big_pipeline(3)
    upd = _update("m:r:*:OpenAI")
    asyncio.run(on_button(upd, _context(p)))
    markup = upd.callback_query.edit_message_reply_markup.await_args.kwargs["reply_markup"]
    assert "l:cn:OpenAI" in _all_data(markup)            # picking CN keeps the company filter
    upd.effective_message.reply_text.assert_not_awaited()


def test_latest_button_sends_stories_with_keyboard_on_last_message():
    p = _big_pipeline(3)
    p.run_ingest()
    upd = _update("l:*:*")
    asyncio.run(on_button(upd, _context(p)))
    calls = upd.effective_message.reply_text.await_args_list
    assert calls and "NVIDIA reports record" in "".join(c.args[0] for c in calls)
    assert calls[-1].kwargs["reply_markup"] is not None
    assert p.db.get_prefs(42) == (None, None)            # one-off filter, nothing saved


def test_forged_button_is_answered_and_ignored():
    p = _big_pipeline(3)
    upd = _update("p:r:mars")
    asyncio.run(on_button(upd, _context(p)))
    upd.callback_query.answer.assert_awaited()
    upd.callback_query.edit_message_text.assert_not_awaited()
    assert p.db.get_prefs(42) == (None, None)


def test_latest_button_is_rate_limited():
    p = _big_pipeline(3)
    c = _context(p)
    first, second = _update("l:*:*"), _update("l:*:*")
    asyncio.run(on_button(first, c))
    asyncio.run(on_button(second, c))
    second.effective_message.reply_text.assert_not_awaited()
    assert "moment" in second.callback_query.answer.await_args.args[0]


# ---------------------------------------------------------------- greeting
from ainews.bot import BOT_DESCRIPTION, BOT_SHORT_DESCRIPTION, cmd_help, cmd_start, greeting, start_keyboard  # noqa: E402


def test_bot_descriptions_fit_telegram_limits():
    assert len(BOT_DESCRIPTION) <= 512 and len(BOT_SHORT_DESCRIPTION) <= 120


def test_greeting_uses_first_name_and_escapes_it():
    import dataclasses
    s = dataclasses.replace(_big_pipeline(1).settings, telegram_channel="@ai_vartha_news",
                            digest_time="08:00", timezone="Asia/Kolkata")
    text = greeting("<b>Ravi</b>", s)
    assert "Hi &lt;b&gt;Ravi&lt;/b&gt;" in text
    assert "@ai_vartha_news at 08:00 (Asia/Kolkata)" in text
    assert "Hi there" in greeting(None, s) and "Hi there" in greeting("  ", s)
    private = dataclasses.replace(s, telegram_channel="-1001234567890")
    assert "-100" not in greeting("Ravi", private)        # numeric ids are not useful to users


def test_start_greets_with_buttons_and_help_is_unchanged():
    p = _big_pipeline(1)
    upd = _update(None)
    upd.effective_user.first_name = "Ravi"
    asyncio.run(cmd_start(upd, _context(p)))
    call = upd.effective_message.reply_text.await_args
    assert "Hi Ravi" in call.args[0] and call.kwargs["reply_markup"] is not None
    for data in _all_data(start_keyboard()):
        parse_callback(data)

    upd2 = _update(None)
    asyncio.run(cmd_help(upd2, _context(p)))
    assert "/latest" in upd2.effective_message.reply_text.await_args.args[0]


# ---------------------------------------------------------------- plain-text messages
from ainews.bot import on_text, understand_text  # noqa: E402


@pytest.mark.parametrize("text,expected", [
    ("hi", ("greet",)), ("Hii", ("greet",)), ("good morning", ("greet",)), ("namaste", ("greet",)),
    ("openai news", ("latest", None, "OpenAI")),
    ("chatgpt update", ("latest", None, "OpenAI")),          # alias
    ("Hugging Face models", ("latest", None, "Hugging Face")),
    ("nvidia in china", ("latest", "cn", "NVIDIA")),          # "in" is not India
    ("what is happening in india", ("latest", "in", None)),
    ("tell us the latest", ("latest", None, None)),           # "us" is not the USA
    ("US policy news", ("latest", "us", None)),
    ("hi, any google news?", ("latest", None, "Google")),     # a filter beats the greeting
    ("news", ("latest", None, None)),
    ("thanks", ("thanks",)), ("help", ("help",)), ("what can you do", ("help",)),
    ("what can u do", ("help",)), ("wat can u do?", ("help",)), ("u there?", ("greet",)), ("what do u do", ("help",)),
    ("who are you", ("help",)), ("who r u", ("help",)), ("what is this bot", ("help",)),
    ("how does it work", ("help",)), ("what can this bot do", ("help",)),
    ("hlo", ("greet",)), ("hy", ("greet",)), ("thank u", ("thanks",)), ("thnx", ("thanks",)),
    ("asdfgh", ("unknown",)), ("", ("unknown",)),
])
def test_understand_text(text, expected):
    assert understand_text(text) == expected


def _text_update(text, first_name="Ravi"):
    upd = _update(None)
    upd.effective_message.text = text
    upd.effective_user.first_name = first_name
    return upd


def test_hi_gets_the_greeting():
    p = _big_pipeline(1)
    upd = _text_update("hi")
    asyncio.run(on_text(upd, _context(p)))
    call = upd.effective_message.reply_text.await_args
    assert "Hi Ravi" in call.args[0] and call.kwargs["reply_markup"] is not None


def test_company_message_sends_filtered_stories_and_uses_saved_region():
    p = _big_pipeline(3)
    p.run_ingest()
    p.db.set_prefs(42, "us", None)
    upd = _text_update("any nvidia news?")
    asyncio.run(on_text(upd, _context(p)))
    texts = "".join(c.args[0] for c in upd.effective_message.reply_text.await_args_list)
    assert "NVIDIA reports record" in texts and "OpenAI unveils" not in texts
    assert p.db.get_prefs(42) == ("us", None)                # reading never changes saved defaults


def test_unknown_message_offers_buttons():
    p = _big_pipeline(1)
    upd = _text_update("is it raining")
    asyncio.run(on_text(upd, _context(p)))
    call = upd.effective_message.reply_text.await_args
    assert "didn't catch" in call.args[0] and call.kwargs["reply_markup"] is not None



# ---------------------------------------------------------------- simpler interface (wording)
from ainews.bot import cmd_company, cmd_region, help_text, region_picker  # noqa: E402


def test_region_buttons_show_names_not_codes():
    labels = [b.text for row in region_picker(None, None).inline_keyboard for b in row]
    assert "🇮🇳 India" in labels and "🇺🇸 USA" in labels and not any(l.endswith(" IN") for l in labels)


def test_unknown_region_or_company_shows_picker_instead_of_dead_end():
    p = _big_pipeline(1)
    for cmd, arg in ((cmd_region, "mars"), (cmd_company, "Acme")):
        upd = _update(None)
        ctx = _context(p)
        ctx.args = [arg]
        asyncio.run(cmd(upd, ctx))
        call = upd.effective_message.reply_text.await_args
        assert "Pick one" in call.args[0] and call.kwargs["reply_markup"] is not None
    assert p.db.get_prefs(42) == (None, None)


def test_admin_commands_only_in_admins_help():
    import dataclasses
    p = _big_pipeline(1)
    ctx = _context(p)
    app = ctx.application.bot_data["ctx"]
    app.settings = dataclasses.replace(app.settings, admin_ids=frozenset({1}))
    assert "/publish" not in help_text(app, _update(None, user_id=7))
    assert "/publish" in help_text(app, _update(None, user_id=1))


# ---------------------------------------------------------------- offline handling
from datetime import datetime as _dt, timedelta, timezone as _tz  # noqa: E402

from telegram import Chat, Message, Update as TgUpdate, User  # noqa: E402

from ainews.bot import LATE_NOTE, note_if_late  # noqa: E402


def _tg_update(age_s, chat_type="private", chat_id=5, uid=1):
    msg = Message(uid, _dt.now(_tz.utc) - timedelta(seconds=age_s), Chat(chat_id, chat_type),
                  from_user=User(chat_id, "x", False), text="hi")
    return TgUpdate(uid, message=msg)


def test_late_message_gets_one_apology_per_chat(monkeypatch):
    sent = AsyncMock()
    monkeypatch.setattr(Message, "reply_text", sent)
    ctx = SimpleNamespace(application=SimpleNamespace(bot_data={}))
    asyncio.run(note_if_late(_tg_update(10), ctx))                     # fresh: nothing
    assert sent.await_count == 0
    asyncio.run(note_if_late(_tg_update(600, uid=2), ctx))             # sent while offline
    asyncio.run(note_if_late(_tg_update(500, uid=3), ctx))             # same chat: no second apology
    asyncio.run(note_if_late(_tg_update(600, "group", chat_id=-9, uid=4), ctx))   # groups: never
    assert sent.await_count == 1 and sent.await_args.args[0] == LATE_NOTE


def test_description_mentions_offline_and_fits():
    assert "offline" in BOT_DESCRIPTION and len(BOT_DESCRIPTION) <= 512


# ---------------------------------------------------------------- More ▸ paging (Batch D)
import dataclasses  # noqa: E402


def test_pages_never_repeat_and_numbering_continues():
    p = _big_pipeline(12)
    p.run_ingest()
    one = p.prepare_digest(limit=5, lookback_hours=72 * 365)
    two = p.prepare_digest(limit=5, lookback_hours=72 * 365, page=1)
    three = p.prepare_digest(limit=5, lookback_hours=72 * 365, page=2)
    assert [len(d.article_ids) for d in (one, two, three)] == [5, 5, 2]
    assert not set(one.article_ids) & set(two.article_ids) and not set(two.article_ids) & set(three.article_ids)
    assert one.has_more and two.has_more and not three.has_more
    text2 = "\n".join(two.messages)
    assert "More stories</b> (6–10)" in text2 and "TOP STORIES" not in text2 and "6." in text2


def test_more_button_data_is_validated():
    assert parse_callback("n:1:*:*") == ("more", 1, None, None)
    assert parse_callback("n:2:in:OpenAI") == ("more", 2, "in", "OpenAI")
    for bad in ("n:0:*:*", "n:5:*:*", "n:x:*:*", "n:1:zz:*"):
        with pytest.raises(ValueError):
            parse_callback(bad)
    kb = latest_keyboard(None, None, 1)
    assert kb.inline_keyboard[0][0].callback_data == "n:1:*:*"
    assert len(latest_keyboard(None, None).inline_keyboard) == 2     # no More button when nothing is left


def test_no_keyboard_row_has_more_than_two_buttons():
    # 3 per row cut labels off on phones ("🏢 By comp…").
    from ainews.bot import pref_company_keyboard, pref_region_keyboard, start_keyboard
    for kb in (start_keyboard(), latest_keyboard("in", "OpenAI", 1), region_picker(None, None),
               company_picker(None, None), pref_region_keyboard(), pref_company_keyboard()):
        assert all(len(row) <= 2 for row in kb.inline_keyboard)


def test_more_button_sends_next_page():
    p = _big_pipeline(12)
    p.run_ingest()
    p.settings = dataclasses.replace(p.settings, lookback_hours=72 * 365)
    context = _context(p)
    upd = _update("n:1:*:*")
    asyncio.run(on_button(upd, context))
    sent = [c.args[0] for c in upd.effective_message.reply_text.await_args_list]
    assert sent, "next page was sent"


def test_about_line_mentions_offline_and_fits():
    from ainews.bot import BOT_SHORT_DESCRIPTION
    assert "offline" in BOT_SHORT_DESCRIPTION and len(BOT_SHORT_DESCRIPTION) <= 120


def test_old_button_tap_after_restart_still_gets_stories():
    from telegram.error import BadRequest as _BadRequest
    p = _big_pipeline(4)
    p.run_ingest()
    p.settings = dataclasses.replace(p.settings, lookback_hours=24 * 365)
    context = _context(p)
    upd = _update("l:*:*")
    upd.callback_query.answer = AsyncMock(side_effect=_BadRequest(
        "Query is too old and response timeout expired or query id is invalid"))
    asyncio.run(on_button(upd, context))                     # no exception
    assert upd.effective_message.reply_text.await_args_list    # the stories were still sent


def test_menu_lists_language():
    import inspect
    from ainews.bot import _post_init
    assert 'BotCommand("language"' in inspect.getsource(_post_init)


def test_empty_saved_filter_widens_and_says_so():
    p = _big_pipeline(4)
    p.run_ingest()
    p.settings = dataclasses.replace(p.settings, lookback_hours=24 * 365)
    context = _context(p)
    upd = _update("l:in:xAI")                                     # India + xAI: nothing stored
    asyncio.run(on_button(upd, context))
    sent = [c.args[0] for c in upd.effective_message.reply_text.await_args_list]
    assert "No news for" in sent[0] and "xAI" in sent[0] and "instead" in sent[0]
    assert any("AI Varta" in m for m in sent[1:])                 # and then real stories


def test_restart_does_not_refetch_too_soon():
    from ainews.bot import first_ingest_delay
    from ainews.db import Database
    db = Database(":memory:")
    assert first_ingest_delay(db, 3600, now=1000.0) == 5.0         # never fetched: start now
    db._conn.execute("INSERT INTO fetch_log(source_id, ts, ok) VALUES('a', 1000.0, 1)")
    assert first_ingest_delay(db, 3600, now=1600.0) == 3000.0      # 10 min ago: wait 50 min
    assert first_ingest_delay(db, 3600, now=9000.0) == 5.0         # long ago: start now
