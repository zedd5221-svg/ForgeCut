"""The AI without a window: the services, the form of an answer, and turning answers into edits. No internet."""

import json
import logging
from dataclasses import replace
from pathlib import Path

import pytest

from forgecut.ai import keys
from forgecut.ai.apply import Rules, apply_edit
from forgecut.ai.choice import Choice, load_choice, save_choice
from forgecut.ai.prompt import SYSTEM
from forgecut.ai.provider import AIError, AIModel, Message
from forgecut.ai.providers import all_providers
from forgecut.ai.providers.custom import tidy_url
from forgecut.ai.schema import AIEdit, WrongAnswer, answer_schema, read_answer
from forgecut.ai.session import Question, ask
from forgecut.ai.team import TEAM, ask_team
from forgecut.ai.usage import LIMIT, Usage
from forgecut.ai.view import make_view, summary
from forgecut.auto.reframe import shape_now
from forgecut.captions.layout import fits
from forgecut.captions.look import look_for
from forgecut.captions.shown import shown_captions
from forgecut.captions.transcript import spoken_words
from forgecut.core.log import _Safe
from forgecut.core.settings import Settings
from forgecut.plan.changes import changes
from forgecut.plan.edits import lock, remove_parts, set_clips
from forgecut.plan.effects import bars_of, color_of
from forgecut.plan.schema import WHOLE, Agent, Caption, CaptionSettings, Clip, Color, ColorSettings, EditPlan, Kept, MadeBy, Track, Tracks, Word
from forgecut.plan.timing import Arrangement

from .fake_ai import KEY
from .test_check import heard, item
from .test_check import said as spoken

pytestmark = pytest.mark.usefixtures("app")

SAYING = "Hello there. This is boring stuff. Um the best part. Thank you all."  # 13 words, one every second


def words(_media_id=None):
    return spoken(SAYING)


def base(**more):
    """All of the talk with a subtitle for every sentence, and one part that was removed."""
    said, layers, first = words(), [], 0
    for n, word in enumerate(said):
        if word.text.endswith("."):
            part = said[first : n + 1]
            layers.append(Caption(id=f"t{len(layers) + 1}", clip_id="a", start=part[0].start, end=part[-1].end, made_by=MadeBy.AUTO,
                                  settings=CaptionSettings(words=tuple(Word(text=w.text.strip(), start=w.start, end=w.end) for w in part), **look_for("simple", False))))  # fmt: skip
            first = n + 1
    return EditPlan(video=(Clip(id="a", media_id="m", start=0, end=15, made_by=MadeBy.AUTO),), layers=tuple(layers), **more)


MEDIA = {"m": item(duration=15)}


def view(plan, chosen=()):
    return make_view(plan, MEDIA, words, {"m": heard()}, chosen)


def apply(plan, *edits, chosen=(), **rules):
    answer = AIEdit.model_validate({"say": "ok", "edits": list(edits)})
    return apply_edit(view(plan, chosen), answer, Rules(MEDIA, {"m": heard()}, fits, **rules))


def text(plan):
    return " ".join(w.text for w in spoken_words(plan, words) if w.on)


def subtitles(plan):
    return [line.text for line in shown_captions(Arrangement(plan))]


def cut(first, last=None, words="", **more):
    return {"op": "cut", "first": first, "last": last or first, "words": words, "kind": "boring", "reason": "Slow"} | more


# What the AI sees


def test_the_view_has_numbered_lines_and_no_private_things():
    seen = view(base())
    assert [seen.said(line) for line in seen.lines] == ["Hello there.", "This is boring stuff.", "Um the best part.", "Thank you all."]
    assert "2 (2.0-5.6) This is boring stuff." in seen.text and "1: 0.0-15.0, file 1" in seen.text and "SUBTITLES: on. Style simple" in seen.text
    assert "talk" not in seen.text and "videos" not in seen.text  # not the name of the file or its folder
    assert summary(seen, 3) == "4 lines of speech, 1 clip with the times, 3 small pictures"
    less = view(apply(base(), cut(2)).plan)
    assert "2 (x) This is boring stuff." in less.text and len(less.clips) == 2


def test_the_selection_is_marked():
    seen = view(base(), {"t3"})
    assert seen.chosen_lines == {3} and seen.limited and "3 (6.0-9.6) [selected] Um the best part." in seen.text


def test_the_schema_is_plain_enough_for_every_service():
    whole = json.dumps(answer_schema())
    assert not any(f'"{word}"' in whole for word in ("$ref", "$defs", "oneOf", "const", "default", "title", "discriminator", "minimum"))

    def check(part):
        if isinstance(part, dict):
            if part.get("type") == "object":
                assert part["additionalProperties"] is False and part["required"] == list(part["properties"])
            for value in part.values():
                check(value)
        elif isinstance(part, list):
            for value in part:
                check(value)

    check(answer_schema())


# Its answers


def test_answers_are_read_strictly():
    good = read_answer('Sure!\n```json\n{"say": "Done", "edits": [{"op": "subtitles", "show": "on"}]}\n```')
    assert good.say == "Done" and good.edits[0].show == "on"
    for bad, why in (
        ("I can't do that", "no JSON"), ('{"say": "x", "edits": [', "no JSON"), ('{"say": "x" "edits": []}', "not valid JSON"),
        ('{"say": "x", "edits": [{"op": "run", "code": "import os"}]}', "op"), ('{"say": "x", "edits": [{"op": "cut", "first": 1}]}', "last"),
        ('{"say": "x", "edits": [], "shell": "del"}', "shell"),
    ):  # fmt: skip
        with pytest.raises(WrongAnswer, match=why):
            read_answer(bad)


def test_cut_lines_and_words():
    done = apply(base(), cut(2, reason="Not needed"), cut(3, words="um"))
    assert not done.errors and text(done.plan) == "Hello there. the best part. Thank you all."
    new = [e for e in done.plan.video if e.type == "cut"]
    assert all(c.made_by == MadeBy.AI and c.agent == Agent.CUTTER and not c.locked and c.settings.kind == "boring" for c in new) and new[0].reason == "Not needed"
    assert subtitles(done.plan)[0] == "Hello there." and "boring" not in " ".join(subtitles(done.plan))


def test_mistakes_of_the_ai_are_told():
    done = apply(base(), cut(9), cut(1, words="good bye"), cut(3, 1), {"op": "clip", "clips": [4], "setting": "speed", "value": 2}, {"op": "clip", "clips": [], "setting": "speed", "value": 90},
                 {"op": "look", "lines": [], "setting": "color", "value": "red"}, {"op": "bring_back", "first": 1, "last": 1, "words": ""}, cut(4))  # fmt: skip
    assert len(done.errors) == 7 and "no line 9" in done.errors[0] and 'It says: "Hello there."' in done.errors[1]
    assert text(done.plan) == "Hello there. This is boring stuff. Um the best part."  # the good one is done
    everything = apply(base(), cut(1, 4))
    assert "whole video" in everything.errors[0] and everything.plan == base()


def test_bring_lines_back():
    plan = apply(base(), cut(2, 3)).plan
    done = apply(plan, {"op": "bring_back", "first": 3, "last": 3, "words": ""})
    assert not done.errors and text(done.plan) == "Hello there. Um the best part. Thank you all."


def test_move_the_best_line_to_the_start():
    done = apply(base(), {"op": "move", "first": 3, "last": 3, "before": 1, "reason": "Strong start"}, cut(3, words="um"))
    assert not done.errors and text(done.plan) == "the best part. Hello there. This is boring stuff. Thank you all."
    assert Arrangement(done.plan).clips[0].edit.reason == "Strong start"
    assert " ".join(subtitles(done.plan)).startswith("the best part. Hello there.")
    end = apply(base(), {"op": "move", "first": 1, "last": 2, "before": 0, "reason": ""})
    assert text(end.plan) == "Um the best part. Thank you all. Hello there. This is boring stuff."
    assert apply(base(), {"op": "move", "first": 1, "last": 3, "before": 2, "reason": ""}).errors


def test_settings_of_clips():
    plan = apply(base(), cut(2)).plan
    done = apply(plan, {"op": "clip", "clips": [2], "setting": "speed", "value": 1.25}, {"op": "clip", "clips": [], "setting": "volume", "value": 0.5})
    clips = Arrangement(done.plan).clips
    assert [c.settings.speed for c in clips] == [1, 1.25] and [c.settings.volume for c in clips] == [0.5, 0.5] and clips[0].edit.made_by == MadeBy.AI


def test_subtitles_text_and_look():
    done = apply(base(), {"op": "fix_text", "line": 2, "old": "boring stuff", "new": "Boracay stuff"}, {"op": "look", "lines": [], "setting": "size", "value": "0.07"},
                 {"op": "look", "lines": [4], "setting": "highlight", "value": "#ff0000"})  # fmt: skip
    assert not done.errors and "This is Boracay stuff" in " ".join(subtitles(done.plan)) and {l.settings.size for l in done.plan.layers} == {0.07}
    fixed = next(l for l in done.plan.layers if "Boracay" in " ".join(w.text for w in l.settings.words))
    assert fixed.made_by == MadeBy.AI and not fixed.locked and done.plan.layers[-1].settings.highlight == "#FF0000"
    everywhere = apply(base(), {"op": "fix_text", "line": 0, "old": "Um", "new": "And"})
    assert "And the best part." in " ".join(subtitles(everywhere.plan))
    assert "do not have the words" in apply(base(), {"op": "fix_text", "line": 1, "old": "stuff", "new": "x"}).errors[0]
    off = apply(base(), {"op": "subtitles", "show": "off"})
    assert not off.plan.layers
    on = apply(off.plan, {"op": "subtitles", "show": "on"}, {"op": "look", "lines": [], "setting": "style", "value": "bold_reel"})
    assert subtitles(on.plan) and all(l.made_by == MadeBy.AI and l.settings.style == "bold_reel" for l in on.plan.layers)


def test_locked_things_are_left_alone():
    locked = lock(base(), ["t2"], True)
    done = apply(locked, cut(2), cut(3, words="um"), {"op": "look", "lines": [], "setting": "y", "value": "0.2"})
    assert "boring" in text(done.plan) and "Um" not in text(done.plan) and "left alone" in done.skipped[0]
    assert [l.settings.y for l in done.plan.layers if l.id == "t2"] == [0.89]
    assert "boring" not in text(apply(locked, cut(2), allow_locked=True).plan)
    clip = lock(base(), ["a"], True)
    assert apply(clip, cut(2)).plan == clip and apply(clip, {"op": "clip", "clips": [1], "setting": "speed", "value": 2}).plan == clip
    by_hand = set_clips(base(), ["a"], {"speed": 1.1})
    assert Arrangement(apply(by_hand, {"op": "clip", "clips": [], "setting": "speed", "value": 2}).plan).clips[0].settings.speed == 1.1
    back = base(kept=(Kept(media_id="m", start=2, end=5.6),))
    assert "boring" in text(apply(back, cut(2)).plan)  # the user brought this back before
    mine = remove_parts(base(), [("a", 2, 5.9)], "Mine")
    assert "boring" not in text(apply(mine, {"op": "bring_back", "first": 2, "last": 2, "words": ""}).plan)
    track = base(tracks=Tracks(video=Track(locked=True)))
    done = apply(track, cut(2), allow_locked=True)
    assert done.plan == track and "Video track is locked" in done.skipped[0]


def test_only_the_selection_changes():
    done = apply(base(), cut(2, 3), {"op": "look", "lines": [], "setting": "y", "value": "0.3"}, {"op": "subtitles", "show": "off"}, chosen={"t2"})
    assert text(done.plan) == "Hello there. Um the best part. Thank you all." and any("outside of what you selected" in s for s in done.skipped)
    assert {l.settings.y for l in done.plan.layers if l.id != "t2"} == {0.89}
    done = apply(base(), {"op": "look", "lines": [], "setting": "y", "value": "0.3"}, chosen={"t2"})
    assert [l.settings.y for l in done.plan.layers] == [0.89, 0.3, 0.89, 0.89]


def test_changes_are_told_in_words():
    before = base()
    after = apply(before, cut(2, reason="Not needed"), {"op": "move", "first": 4, "last": 4, "before": 1, "reason": ""}, {"op": "clip", "clips": [1], "setting": "speed", "value": 1.5},
                  {"op": "fix_text", "line": 3, "old": "best", "new": "greatest"}).plan  # fmt: skip
    told = [c.text for c in changes(before, after, {})]
    assert any(t.startswith("Slow part, ") and t.endswith(": Not needed") for t in told) and sum(t.startswith("Moved from") for t in told) == 1
    assert "“Um the best part.” is now “Um the greatest part.”" in told and any("Speed 1.5x" in t for t in told)
    ids = {e.id for e in (*after.video, *after.layers)}
    assert all(set(c.ids) <= ids and c.ids for c in changes(before, after, {})) and changes(after, after, {}) == []
    assert [c.text for c in changes(before, before.changed(layers=()), {})] == ["Deleted the subtitles"]


# The services


SERVICES = ("claude", "openai", "gemini", "openrouter", "custom")


def service(ai, name, key=KEY):
    kind = type("Test", (all_providers()[name],), {})
    kind.base_url = f"{ai.url}/{name}" + ("" if name == "claude" else "/v1")
    return kind(key, kind.base_url)


def test_every_service_is_found_by_itself():
    assert tuple(all_providers()) == SERVICES


@pytest.mark.parametrize("name", SERVICES)
def test_a_question_and_its_answer(ai, name, monkeypatch):
    monkeypatch.setenv("USERNAME", "somebody-private")
    provider = service(ai, name)
    models = provider.models()
    assert models and not any("embedding" in m.id for m in models if name != "custom" and name != "openrouter")
    ai.answers = ['{"say": "Héllo ✓", "edits": []}']
    sizes = []
    reply = provider.ask(models[0], "Be good", [Message("user", "Hi", (b"\xff\xd8jpeg",)), Message("assistant", "{}"), Message("user", "Again")], answer_schema(), sizes.append)
    assert read_answer(reply.text).say == "Héllo ✓" and (reply.tokens_in, reply.tokens_out) == (900, 100) and sizes[-1] == len(reply.text)
    sent = json.dumps(ai.asked[-1])
    assert "Be good" in sent and "/9hqcGVn" in sent and '"bring_back"' in sent and KEY not in sent
    assert not any(word in str(ai.seen_headers).lower() for word in ("somebody-private", str(Path.home()).lower(), "@"))  # nothing about the user


@pytest.mark.parametrize("name", SERVICES)
def test_a_service_without_a_promised_form_gets_it_in_words(ai, name):
    ai.strict, ai.answers = False, ['{"say": "ok", "edits": []}']
    reply = service(ai, name).ask(AIModel("model-a"), "Be good", [Message("user", "Hi")], answer_schema())
    assert read_answer(reply.text).say == "ok" and len(ai.asked) == 2 and "JSON schema" in json.dumps(ai.asked[1])


@pytest.mark.parametrize("name", SERVICES)
def test_problems_are_told_in_plain_words(ai, name):
    provider = service(ai, name)
    for status, body, kind, words_ in (
        (401, {"error": {"message": "bad key"}}, "key", "does not accept this API key"),
        (429, {"error": {"message": "You exceeded your quota", "code": "credit_balance_exhausted", "type": "insufficient_quota"}}, "credits", "no credits left"),
        (402, {"error": {"message": "Insufficient credits", "code": 402}}, "credits", "no credits left"),
        (400, {"error": {"message": "Your credit balance is too low", "type": "invalid_request_error"}}, "credits", "no credits left"),
        (429, {"error": {"message": "Rate limit reached"}}, "rate", "Too many requests"),
        (404, {"error": {"message": "model not found"}}, "model", "does not have this model"),
        (400, {"error": {"message": "Something odd"}}, "other", "Something odd"),
    ):  # fmt: skip
        ai.answers = [(status, body)]
        with pytest.raises(AIError, match=words_) as e:
            provider.ask(AIModel("model-a"), "s", [Message("user", "Hi")], answer_schema())
        assert e.value.kind == kind
    with pytest.raises(AIError) as e:
        service(ai, name, "wrong-key-1").models()
    assert e.value.kind == "key"
    ai.close()
    with pytest.raises(AIError) as e:
        provider.ask(AIModel("model-a"), "s", [Message("user", "Hi")], answer_schema())
    assert e.value.kind == "internet"


def test_errors_inside_an_answer(ai):
    ai.answers = [(200, b'data: {"error": {"code": 502, "message": "Provider down"}}\n\n')]
    with pytest.raises(AIError) as e:
        service(ai, "openrouter").ask(AIModel("model-a"), "s", [Message("user", "Hi")], answer_schema())
    assert e.value.kind == "busy"
    for finish, kind in (("length", "cut"), ("content_filter", "refused")):
        ai.answers = [(200, f'data: {{"choices": [{{"delta": {{"content": "x"}}, "finish_reason": "{finish}"}}]}}\n\n'.encode())]
        with pytest.raises(AIError) as e:
            service(ai, "openai").ask(AIModel("model-a"), "s", [Message("user", "Hi")], answer_schema())
        assert e.value.kind == kind


def test_the_address_of_an_own_service():
    assert tidy_url("localhost:11434") == "http://localhost:11434/v1" and tidy_url("http://192.168.1.5:1234/v1/") == "http://192.168.1.5:1234/v1"
    assert tidy_url("https://api.example.com/openai/v1/chat/completions") == "https://api.example.com/openai/v1"
    for bad in ("file:///C:/x", "ftp://x.com", "https://", "https://me:pw@example.com"):
        with pytest.raises(AIError):
            tidy_url(bad)
    with pytest.raises(AIError, match="http"):  # the key would travel unprotected
        all_providers()["custom"]("a-secret-key", "http://api.example.com/v1")


# Keys, limits and retries


def test_keys_stay_in_the_password_store_and_out_of_the_log(tmp_path):
    settings = Settings(tmp_path / "s.db")
    save_choice(settings, "claude", AIModel("claude-test-1", "Claude Test 1", True))
    assert load_choice(settings) is None  # no key yet
    keys.save_key("claude", f" {KEY} ")
    choice = load_choice(settings)
    assert choice.model.id == "claude-test-1" and choice.open().key == KEY
    assert KEY.encode() not in (tmp_path / "s.db").read_bytes()
    record = logging.LogRecord("x", 40, "f", 1, f"sent {KEY} and sk-ant-abcdefghijklmnop", (), None)
    assert _Safe("%(message)s").format(record) == "sent [key] and [key]"
    keys.save_key("claude", "")
    assert keys.load_key("claude") == "" and load_choice(settings) is None


def question(plan=None):
    return Question(view(plan or base()), Rules(MEDIA, {"m": heard()}, fits), "Make it shorter")


def chosen(ai, name="openai"):
    provider = service(ai, name)
    choice = Choice(type(provider), AIModel("model-a"), provider.url)
    keys.save_key(name, KEY)
    return choice


def test_wrong_answers_go_back_twice_at_most(ai, tmp_path):
    usage = Usage(Settings(tmp_path / "s.db"))
    ai.answers = ["no json here", {"say": "x", "edits": [cut(77)]}, {"say": "Shorter now", "edits": [cut(2)]}]
    done = ask(chosen(ai), question(), usage)
    assert done.answer.say == "Shorter now" and "boring" not in text(done.applied.plan) and len(ai.asked) == 3
    assert "no JSON" in ai.asked[1]["messages"][-1]["content"] and "no line 77" in ai.asked[2]["messages"][-1]["content"]
    assert done.tokens == usage.used == 3000
    ai.answers = ["still nothing"]
    with pytest.raises(AIError) as e:
        ask(chosen(ai), question(), usage)
    assert e.value.kind == "answer" and len(ai.asked) == 6
    ai.answers = [{"say": "Done", "edits": [cut(2), cut(77)]}]  # the good edits are used, and the user hears about the other one
    done = ask(chosen(ai), question(), usage)
    assert "boring" not in text(done.applied.plan) and done.applied.skipped == ("One edit of the AI could not be done.",)


def test_the_monthly_limit(ai, tmp_path):
    usage = Usage(Settings(tmp_path / "s.db"))
    assert usage.limit == LIMIT and usage.warning == ""
    usage.set_limit(10_000)
    usage.add(7000, 1500)
    assert "85%" in usage.warning
    guess = usage.estimate("openai", SYSTEM, [question().message()])
    assert 1000 < guess < 8000
    ai.answers = [{"say": "x", "edits": []}]
    with pytest.raises(AIError, match="only 1,500 are left") as e:
        ask(chosen(ai), question(), usage)
    assert e.value.kind == "limit" and not ai.asked  # nothing was sent
    usage.add(1500, 0)
    assert "reached your AI limit" in usage.warning
    usage.set_limit(0)
    assert usage.warning == "" and ask(chosen(ai), question(), usage).answer.say == "x"


def test_the_guess_gets_better(tmp_path):
    usage, message = Usage(Settings(tmp_path / "s.db")), [question().message()]
    first = usage.estimate("claude", SYSTEM, message)
    for _ in range(6):
        usage.learn("claude", SYSTEM, message, round(first * 1.3))
    assert usage.estimate("claude", SYSTEM, message) == pytest.approx(first * 1.3, rel=0.02) and usage.estimate("gemini", SYSTEM, message) == first


def test_a_team_asks_once_for_every_agent(ai, tmp_path):
    """Each agent does only its own part, and sees what the one before did."""
    usage = Usage(Settings(tmp_path / "s.db"))
    look = {"op": "look", "lines": [], "setting": "color", "value": "#FF0000"}
    ai.answers = [{"say": "Shorter now.", "edits": [cut(1), look]}, *[{"say": "", "edits": []}] * 3, {"say": "And red.", "edits": [look, cut(1)]}]
    asked = replace(question(), again=view)
    outcome = ask_team(chosen(ai), asked, usage)
    assert len(ai.asked) == len(TEAM) == 5 and outcome.answer.say == "Shorter now. And red."
    asked = [json.dumps(body) for body in ai.asked]
    assert all(f"you are the {name}" in body for name, body in zip(("Cutter", "Effects agent", "Color agent", "Sound agent", "Subtitle agent"), asked))
    before, after = text(base()), text(outcome.applied.plan)
    assert len(after) < len(before) and [e.op for e in outcome.answer.edits] == ["cut", "look"]  # nobody did the work of another
    assert {l.settings.color for l in outcome.applied.plan.layers} == {"#FF0000"}
    assert usage.used == outcome.tokens == 5000


def test_a_team_keeps_what_is_ready_when_one_fails(ai, tmp_path):
    ai.answers = [{"say": "Shorter now.", "edits": [cut(1)]}, (401, "bad key")]
    outcome = ask_team(chosen(ai), replace(question(), again=view), Usage(Settings(tmp_path / "s.db")))
    assert outcome.applied.plan != base() and "Effects agent could not" in outcome.applied.skipped[-1]
    ai.answers = [(401, "bad key")]
    with pytest.raises(AIError):
        ask_team(chosen(ai), replace(question(), again=view), Usage(Settings(tmp_path / "s.db")))


# Zooms, sounds and the shape

SONG = item(id="song", kind="audio", duration=60, width=0, height=0)
POP = item(id="pop", kind="audio", duration=0.4, width=0, height=0)


def zoom(line=0, words="", start=0.0, style="punch", strength=1.2):
    return {"op": "zoom", "line": line, "words": words, "start": start, "style": style, "strength": strength, "reason": "important"}


def effects(kind, setting, value=0, numbers=()):
    return {"op": "effects", "kind": kind, "numbers": list(numbers), "setting": setting, "value": value}


def of(plan, kind):
    return [l for l in plan.layers if l.type == kind]


def test_zoom_on_words_and_moments():
    done = apply(base(), zoom(3, "best part"), zoom(start=1.0, style="push"), zoom(3, "best"))
    first, second = of(done.plan, "zoom")
    assert not done.errors and done.skipped == ("One thing was left alone, because there is a zoom there already.",)
    said = {w.text.strip(): w for w in words()}
    assert first.start <= said["best"].start and first.end >= said["part."].end and first.settings.strength == 1.2
    assert (first.made_by, first.agent, first.locked, first.reason) == (MadeBy.AI, Agent.EFFECTS, False, "important")
    assert second.start == pytest.approx(0.9) and second.settings.style == "push"
    assert apply(base(), zoom(9)).errors and apply(base(), zoom(1, "nothing like it")).errors and apply(base(), zoom(start=99)).errors and apply(base(), zoom(1, strength=9)).errors
    gone = apply(base(), cut(2), zoom(2))
    assert "does not play any more" in gone.errors[0] and not of(gone.plan, "zoom")
    moved = apply(base(), cut(1), zoom(3, "best"))  # the zoom stays with its word
    layer, order = of(moved.plan, "zoom")[0], Arrangement(moved.plan)
    assert layer.start == pytest.approx(first.start) and order.clip(layer.clip_id).edit.start > 0


def test_the_ai_changes_the_effects_that_are_there():
    plan = apply(base(), zoom(1), zoom(3), {"op": "clean_sound", "noise": 0.5, "even": 0.5}).plan
    seen = view(plan)
    assert len(seen.effects) == 3 and "1: cleanup, 0.0-15.0, noise 0.5" in seen.text and "2: zoom" in seen.text
    weaker = apply(plan, effects("zoom", "strength", 1.1, [2]))
    assert sorted(l.settings.strength for l in of(weaker.plan, "zoom")) == [1.1, 1.2]
    assert not of(apply(plan, effects("zoom", "delete")).plan, "zoom") and not any(l.enabled for l in of(apply(plan, effects("zoom", "off")).plan, "zoom"))
    assert apply(plan, effects("music", "delete")).errors and apply(plan, effects("zoom", "volume", 1)).errors and apply(plan, effects("zoom", "delete", numbers=[9])).errors
    mine = plan.changed(layers=tuple(l.model_copy(update={"locked": True}) if l.id == seen.effects[1] else l for l in plan.layers))
    left = apply(mine, effects("zoom", "delete"))
    assert [l.id for l in of(left.plan, "zoom")] == [seen.effects[1]] and "you locked it" in left.skipped[0]
    assert not of(apply(mine, effects("zoom", "delete"), allow_locked=True).plan, "zoom")
    chosen_one = apply(plan, effects("zoom", "delete"), chosen=[seen.effects[2]])
    assert [l.id for l in of(chosen_one.plan, "zoom")] == [seen.effects[1]] and "outside of what you selected" in chosen_one.skipped[0]


def test_music_and_sound_effects_come_from_the_user():
    music, sound = {"op": "music", "volume": 0.4}, {"op": "sound_effect", "line": 3, "words": "best", "start": 0, "kind": "pop", "reason": "x"}
    nothing = apply(base(), music, sound)
    assert len(nothing.errors) == 2 and "music folder can be chosen" in nothing.errors[1] and nothing.plan == base()
    lengths = []
    own = {"song": lambda length: lengths.append(length) or SONG, "effect": lambda kind: POP}
    done = apply(base(), music, sound, cut(1), **own)
    assert not done.errors and {s.id for s in done.sounds} == {"song", "pop"} and lengths == [pytest.approx(Arrangement(done.plan).length)]
    song, pop = of(done.plan, "music")[0], of(done.plan, "sound")[0]
    assert song.settings.volume == 0.4 and song.made_by == pop.made_by == MadeBy.AI and song.agent == Agent.SOUND and not song.locked
    again = apply(done.plan, {"op": "music", "volume": 0.2}, **own)
    assert len(of(again.plan, "music")) == 1  # instead of the other one
    text = view(done.plan).text
    assert "song" not in text.lower() and "THE USER'S OWN FILES: no music" in text  # no names of files are sent


def test_a_reel_and_back():
    done = apply(base(), {"op": "shape", "to": "reel"})
    assert (done.plan.format.width, done.plan.format.height) == (1080, 1920) and len(of(done.plan, "reframe")) == 1
    assert of(done.plan, "reframe")[0].made_by == MadeBy.AI and all(l.made_by == MadeBy.AUTO and not l.locked and l.settings.size == look_for("simple", True)["size"] for l in of(done.plan, "caption"))
    assert "vertical 1080x1920" in view(done.plan).text
    back = apply(done.plan, {"op": "shape", "to": "original"}).plan
    assert back.format is None and not of(back, "reframe") and {l.settings.size for l in of(back, "caption")} == {look_for("simple", False)["size"]}


def test_the_shapes_of_a_film():
    wide = apply(base(), {"op": "shape", "to": "wide"}).plan
    assert wide.format.width * 9 == wide.format.height * 16 and bars_of(wide).settings.ratio == 2.39 and bars_of(wide).made_by == MadeBy.AI
    seen = view(wide)
    assert "bars, 0.0-15.0, 2.39:1" in seen.text and not of(apply(wide, effects("bars", "delete")).plan, "bars")
    assert not of(apply(wide, {"op": "shape", "to": "cinema"}).plan, "bars") and shape_now(apply(wide, {"op": "shape", "to": "original"}).plan) == "original"


def passage(clip, kind="crossfade", seconds=0.6):
    return {"op": "transition", "clip": clip, "kind": kind, "seconds": seconds, "reason": "Another place"}


def colors(setting, value, *clips):
    return {"op": "colors", "clips": list(clips), "setting": setting, "value": str(value)}


def test_transitions_between_clips():
    parts = apply(base(), cut(2)).plan  # two clips
    done = apply(parts, passage(2, "whip", 0.4), passage(0, "fade_black", 1), passage(1, "fade_black", 99), passage(7))
    assert len(done.errors) == 2 and "between 0.1 and 5" in done.errors[0] and "no clip 7" in done.errors[1]
    middle, end = sorted(of(done.plan, "transition"), key=lambda t: t.settings.at, reverse=True)
    assert (middle.settings.kind, middle.settings.at, end.settings.kind, end.settings.at) == ("whip", "start", "fade_black", "end")
    assert middle.end - middle.start == pytest.approx(0.4) and (middle.made_by, middle.agent, middle.locked, middle.reason) == (MadeBy.AI, Agent.EFFECTS, False, "Another place")
    seen = view(done.plan)
    assert "transition" in seen.text and "whip, into clip 2" in seen.text and "fade_black, at the end of the video" in seen.text
    number = seen.effects.index(middle.id) + 1
    longer = apply(done.plan, effects("transition", "seconds", 1.2, [number]))
    assert {round(t.end - t.start, 2) for t in of(longer.plan, "transition")} == {1.2, 1.0}
    again = apply(done.plan, passage(2, "crossfade"))  # instead of the other one
    assert len(of(again.plan, "transition")) == 2 and "crossfade" in {t.settings.kind for t in of(again.plan, "transition")}
    mine = done.plan.changed(layers=tuple(l.model_copy(update={"locked": True}) if l.id == middle.id else l for l in done.plan.layers))
    left = apply(mine, passage(2), effects("transition", "delete"))
    assert of(left.plan, "transition") == [next(l for l in mine.layers if l.id == middle.id)] and "you locked" in left.skipped[0]
    assert apply(parts, cut(3, 4), passage(2)).errors  # that clip is gone
    first = view(parts).clips[0].id
    only = apply(parts, passage(2), passage(1), chosen=[first])
    assert [t.clip_id for t in of(only.plan, "transition")] == [first] and "outside of what you selected" in only.skipped[0]


def test_colors_of_the_video_and_of_clips():
    parts = apply(base(), cut(2)).plan
    done = apply(parts, colors("look", "warm_film"), colors("intensity", 0.5), colors("brightness", -0.2, 2))
    whole, one = color_of(done.plan), color_of(done.plan, view(parts).clips[1].id)
    assert (whole.settings.look, whole.settings.intensity, whole.agent, whole.locked) == ("warm_film", 0.5, Agent.COLOR, False) and one.settings.brightness == -0.2
    text = view(done.plan).text
    assert "look warm_film, intensity 0.50" in text and "look none, brightness -0.20, only clip 2" in text
    wrong = apply(parts, colors("look", "custom"), colors("look", "neon"), colors("grain", -1), colors("contrast", "a lot"), colors("contrast", 0.1, 5))
    assert len(wrong.errors) == 5 and wrong.plan == parts
    own = parts.changed(layers=(*parts.layers, Color(start=0, end=WHOLE, settings=ColorSettings(look="custom", lut="Holiday secret.cube"), locked=True, made_by=MadeBy.MANUAL)))
    assert "own look of the user" in view(own).text and "secret" not in view(own).text  # no names of files
    assert apply(own, colors("contrast", 0.1)).plan == own and apply(own, colors("contrast", 0.1), allow_locked=True).plan != own
    second = view(parts).clips[1].id
    only = apply(parts, colors("saturation", -0.5), chosen=[second])
    assert color_of(only.plan) is None and color_of(only.plan, second).settings.saturation == -0.5
    assert not of(apply(done.plan, effects("color", "delete")).plan, "color")


def test_locked_tracks_keep_their_effects():
    lock_all = Tracks(**{name: Track(locked=True) for name in ("effects", "music", "sounds", "voice", "transitions", "look")})
    plan = base(tracks=lock_all)
    done = apply(plan, zoom(1), {"op": "music", "volume": 1}, {"op": "clean_sound", "noise": 1, "even": 1}, {"op": "shape", "to": "reel"}, effects("zoom", "delete"),
                 {"op": "sound_effect", "line": 1, "words": "", "start": 0, "kind": "pop", "reason": ""}, passage(0), colors("contrast", 0.2), song=lambda _: SONG, effect=lambda _: POP)  # fmt: skip
    assert done.plan == plan and not done.errors and len(done.skipped) == 7


# Paper graphics


def graphic(kind="behind", texts=("Title",), **more):
    return {"op": "graphic", "line": 0, "words": "", "start": 0.0, "seconds": 4.0, "kind": kind, "texts": list(texts), "reason": "looks nice"} | more


def test_the_ai_puts_paper_in_the_video():
    done = apply(base(), graphic(line=3, words="best", texts=["Best part"]), graphic("list", ["One", "Two"], start=0.5, seconds=3), graphic("frame", [], start=1))
    papers = of(done.plan, "graphic")
    assert not done.errors and [l.settings.kind for l in papers] == ["behind", "list"] and done.skipped == ("One thing was left alone, because there is a graphic there already.",)
    said = {w.text.strip(): w for w in words()}
    assert papers[0].start == pytest.approx(said["best"].start) and (papers[0].made_by, papers[0].agent, papers[0].locked) == (MadeBy.AI, Agent.EFFECTS, False)
    assert papers[1].end - papers[1].start == pytest.approx(3) and not papers[1].settings.subtitles
    seen = view(done.plan)
    assert "graphic, 0.5-3.5, list, “One”, “Two”" in seen.text and "3 texts on titles, graphics" in summary(seen)
    assert not of(apply(done.plan, effects("graphic", "delete")).plan, "graphic")
    for wrong in (graphic("list", ["One"]), graphic(texts=["A", "B"]), graphic(seconds=90), graphic(texts=["x" * 61]), graphic(line=99)):
        assert apply(base(), wrong).errors
    locked = apply(base(tracks=Tracks(graphics=Track(locked=True))), graphic(), effects("graphic", "off"))
    assert not of(locked.plan, "graphic") and "Graphics track is locked" in " ".join(locked.skipped)


# The camera


def camera(move="push_in", **more):
    return {"op": "camera", "move": move, "line": 0, "words": "", "start": 0.0, "seconds": 3.0, "strength": 0.5, "reason": "it gets closer"} | more


def test_the_ai_moves_the_camera():
    done = apply(base(), camera(line=3, words="best"), camera("orbit", start=0.2, seconds=1.5), camera("whip", start=0.5, seconds=1))
    cameras = sorted(of(done.plan, "camera"), key=lambda l: -l.start)
    said = {w.text.strip(): w for w in words()}
    assert not done.errors and len(cameras) == 2 and "a camera there already" in " ".join(done.skipped)
    assert cameras[0].start == pytest.approx(said["best"].start) and (cameras[0].made_by, cameras[0].agent, cameras[0].locked) == (MadeBy.AI, Agent.EFFECTS, False)
    assert cameras[1].settings.move == "orbit" and cameras[1].settings.curves and "camera" in view(done.plan).text
    whole = apply(base(), camera("drone", seconds=0), camera("orbit", seconds=0))
    assert len(of(whole.plan, "camera")) == 1 and whole.skipped
    assert not of(apply(done.plan, effects("camera", "delete")).plan, "camera")
    for wrong in (camera(seconds=-1), camera(seconds=700), camera(strength=2), camera(line=99)):
        assert apply(base(), wrong).errors, wrong
    with pytest.raises(ValueError):
        apply(base(), camera("sideways"))
    locked = apply(base(tracks=Tracks(room=Track(locked=True))), camera())
    assert not of(locked.plan, "camera") and "Camera track is locked" in " ".join(locked.skipped)


# Overlays


def overlay(shows="Coffee", **more):
    return {"op": "overlay", "line": 0, "words": "", "start": 0.0, "seconds": 2.0, "shows": shows, "look": "same", "reason": "it is said here"} | more


def test_the_ai_shows_what_is_said():
    asked = []
    photo = item(id="photo", kind="image", path=Path("C:/me/secret holiday.png"))
    own = {"picture": lambda shows: asked.append(shows) or (photo if shows == "Beach" else None)}
    done = apply(base(), overlay(line=3, words="best"), overlay("Beach", start=0.5, seconds=3, look="card"), overlay("Dog", start=1), **own)
    coffee, beach = sorted(of(done.plan, "overlay"), key=lambda l: -l.start)
    assert not done.errors and len(done.skipped) == 1 and asked[:2] == ["Coffee", "Beach"] and done.sounds == (photo,)
    said = {w.text.strip(): w for w in words()}
    assert coffee.start == pytest.approx(said["best"].start) and coffee.settings.stand_in and coffee.settings.icon and (coffee.made_by, coffee.agent, coffee.locked) == (MadeBy.AI, Agent.EFFECTS, False)
    assert beach.settings.media_id == "photo" and beach.settings.look == "card" and beach.end - beach.start == pytest.approx(3)
    seen = view(done.plan)
    assert "“Coffee”, a stand-in" in seen.text and "a file of the user" in seen.text and "secret" not in seen.text and "holiday" not in seen.text and "graphics and overlays" in summary(seen)
    assert not of(apply(done.plan, effects("overlay", "delete")).plan, "overlay")
    for wrong in (overlay(""), overlay("x" * 61), overlay(seconds=90), overlay(line=99)):
        assert apply(base(), wrong, **own).errors, wrong
    with pytest.raises(ValueError):
        apply(base(), overlay(look="secret"))
    locked = apply(base(tracks=Tracks(overlays=Track(locked=True))), overlay(), effects("overlay", "off"))
    assert not of(locked.plan, "overlay") and "Overlays track is locked" in " ".join(locked.skipped)
    alone = apply(base(), overlay("Rocket"))
    assert of(alone.plan, "overlay")[0].settings.stand_in  # without files of the user there is always a stand-in
