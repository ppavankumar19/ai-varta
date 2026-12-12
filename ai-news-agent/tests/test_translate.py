"""Translation for /language (Batch E)."""
import asyncio
import json

from ainews.bot import HELP, on_button, parse_callback
from ainews.translate import TRANSLATE_SYSTEM, translate_articles

from test_bot import _context, _update
from test_fixes import _big_pipeline


class FakeLLM:
    use_llm = True

    def __init__(self, reply=None):
        self.calls, self.reply = [], reply

    def summarize_ex(self, a):
        return "An English summary.", False

    def complete(self, system, messages, max_tokens=1024, kind="summary"):
        self.calls.append((system, messages, kind))
        if self.reply is not None:
            return self.reply
        items = json.loads(messages[0]["content"].split("<items>\n")[1].split("\n</items>")[0])
        return "```json\n" + json.dumps([{"id": i["id"], "title": "हिंदी " + i["title"], "summary": "सार"}
                                          for i in items], ensure_ascii=False) + "\n```"


def _stories(n=4):
    p = _big_pipeline(n)
    p.run_ingest()
    return p, p.db.candidates(0)


def test_translates_once_then_uses_cache():
    p, arts = _stories()
    llm = FakeLLM()
    out = translate_articles(arts, "hi", p.db, llm)
    assert all(a.title.startswith("हिंदी ") and a.summary == "सार" for a in out)
    assert [a.url for a in out] == [a.url for a in arts] and not arts[0].title.startswith("हिंदी")  # originals kept
    system, _, kind = llm.calls[0]
    assert "Hindi" in system and kind == "translate" and len(llm.calls) == 1
    translate_articles(arts, "hi", p.db, llm)
    assert len(llm.calls) == 1                                    # second time: from the cache


def test_bad_answers_fall_back_to_english():
    p, arts = _stories()
    for reply in ("not json", json.dumps([{"id": 99999, "title": "x"}]), json.dumps([{"id": arts[0].id}])):
        out = translate_articles(arts, "te", p.db, FakeLLM(reply))
        assert [a.title for a in out] == [a.title for a in arts]


def test_english_and_unknown_languages_skip_the_llm():
    p, arts = _stories()
    llm = FakeLLM()
    assert translate_articles(arts, "en", p.db, llm) is arts and translate_articles(arts, "xx", p.db, llm) is arts
    assert llm.calls == []


def test_latest_in_hindi_has_note_and_our_links():
    p = _big_pipeline(4)
    p.run_ingest()
    p.summarizer = FakeLLM()
    p.db.set_lang(42, "hi")
    d = p.prepare_digest(lang="hi", lookback_hours=24 * 365)
    text = "\n".join(d.messages)
    assert d.translated and "हिंदी" in text and "Translated by AI" in text and 'href="https://site' in text
    assert "Translated" not in "\n".join(p.prepare_digest(lookback_hours=24 * 365).messages)


def test_language_button_saves_choice():
    p = _big_pipeline(2)
    context = _context(p)
    assert parse_callback("g:te") == ("lang", "te")
    upd = _update("g:te")
    asyncio.run(on_button(upd, context))
    assert p.db.get_lang(42) == "te"
    upd = _update("g:en")
    asyncio.run(on_button(upd, context))
    assert p.db.get_lang(42) == "en" and "/language" in HELP and "untrusted" in TRANSLATE_SYSTEM


def test_mixed_script_translation_is_rejected_and_not_cached():
    from ainews.translate import right_script
    good_te = "OpenAI కొత్త AI మోడల్ GPT-6.3 Astra ను ప్రకటించింది"
    mixed_te = "மிகக் কঠিনమైన பணிகளைக் OpenAI ప్రకటించింది"          # Tamil + Bengali + Telugu (live failure)
    assert right_script(good_te, "te") and not right_script(mixed_te, "te")
    assert right_script("OpenAI ने नया मॉडल पेश किया", "hi") and not right_script("OpenAI launches", "hi")
    p, arts = _stories(2)
    reply = json.dumps([{"id": arts[0].id, "title": good_te, "summary": "సారాంశం"},
                        {"id": arts[1].id, "title": mixed_te, "summary": ""}], ensure_ascii=False)
    out = translate_articles(arts, "te", p.db, FakeLLM(reply))
    assert out[0].title == good_te and out[1].title == arts[1].title       # bad one stays English
    assert set(p.db.get_translations([a.id for a in arts], "te")) == {arts[0].id}
