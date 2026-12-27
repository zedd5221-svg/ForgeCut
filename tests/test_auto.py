"""Auto Cut and Auto Subtitles: from words and silences to an edit plan."""

import pytest

from forgecut.analysis.result import Analysis, Line, Sound, Span, Transcript, Word
from forgecut.auto.best import Piece, fit_length
from forgecut.auto.cutter import find_removals
from forgecut.auto.edit import Options, auto_edit, report
from forgecut.auto.speech import find_fillers, find_mistakes, find_repeats
from forgecut.captions.shown import shown_captions, srt
from forgecut.plan.schema import Caption, CaptionSettings, Clip, Cut, EditPlan, Format
from forgecut.plan.schema import Word as PlanWord
from forgecut.plan.timing import Arrangement
from forgecut.project.model import MediaItem


def say(text, at=0.0, long=0.3, gap=0.05, sure=0.9):
    """Words after each other. A number in the text is a silence of that many seconds."""
    words = []
    for part in text.split():
        try:
            at += float(part)
        except ValueError:
            words.append(Word(text=" " + part, start=round(at, 3), end=round(at + long, 3), sure=sure))
            at += long + gap
    return words


def analysis(*texts, duration=None, noisy=False, motion=None, cuts=()):
    """One line for each text, with the silences between the words measured like the real thing does."""
    lines, at = [], 0.0
    for text in texts:
        words = say(text, at)
        lines.append(Line(words=tuple(words)))
        at = words[-1].end + 0.05
    words = [w for line in lines for w in line.words]
    duration = duration or at
    edges = [0, *(t for w in words for t in (w.start, w.end)), duration]
    quiet = [Span(start=a, end=b) for a, b in zip(edges[::2], edges[1::2]) if b - a >= 0.4]
    text = Transcript(language="en", asked="auto", model="base", lines=tuple(lines))
    return Analysis(sound=Sound(silences=() if noisy else tuple(quiet), loudness=-20, peak=-3), cuts=cuts, transcript=text, motion=motion)


def item(name="m", duration=10.0, **more):
    return MediaItem(id=name, path=f"{name}.mp4", kind="video", duration=duration, size=1, modified=1, width=1920, height=1080, fps=30, audio_codec="aac", **more)


def simple_fits(texts, _settings, width, _height):
    return len(" ".join(texts)) <= (60 if width > 1080 else 36)


def edit(found, options=Options(), duration=None, plan=None, **more):
    """`found` is one analysis, or a dict of them by media id."""
    found = found if isinstance(found, dict) else {"m": found}
    media = {name: item(name, duration or max(f.transcript.lines[-1].end if f.transcript else 0, 1)) for name, f in found.items()}
    plan = plan or EditPlan(video=tuple(Clip(media_id=m, start=0, end=i.duration) for m, i in media.items()))
    return auto_edit(plan, media, found, options, simple_fits, **more), media


def texts(plan):
    return [line.text for line in shown_captions(Arrangement(plan))]


# Words to remove


def slips(finder, text, *args):
    words = say(text)
    return [" ".join(w.text.strip() for w in words[s.first : s.last + 1]) for s in finder(words, *args)]


@pytest.mark.parametrize("text, found", [
    ("So, um, today we cook.", ["um,"]),
    ("Uh... hello, UHM hi hmm", ["Uh...", "UHM", "hmm"]),
    ("Kasi, ano, pupunta kami", ["ano,"]),
    ("So 0.5 ano 0.5 tara na", ["ano"]),
    ("Ano ang gusto mo?", []), ("Hindi ko alam kung ano, basta", []), ("Ano ba, tara", []), ("Alam mo, ano?", []), ("umbrella and hummus", []),
])  # fmt: skip
def test_filler_words(text, found):
    assert slips(find_fillers, text, False, True) == found


def test_phrases_are_only_fillers_between_commas_or_pauses():
    assert slips(find_fillers, "It is, you know, a big one", True, True) == ["you know,"]
    assert slips(find_fillers, "It is, like, big", True, True) == ["like,"]
    assert slips(find_fillers, "I like you know who", True, True) == []
    assert slips(find_fillers, "It is, you know, a big one", False, True) == []


def test_a_filler_glued_to_other_words_is_left_alone_unless_asked():
    words = say("so um we", gap=0.0)
    assert find_fillers(words, False, False) == [] and len(find_fillers(words, False, True)) == 1


@pytest.mark.parametrize("text, found", [
    ("Today we are going, today we are going to the beach.", ["Today we are going,"]),
    ("Today we are go- today we are going to the beach.", ["Today we are go-"]),
    ("We need the the hat.", ["the"]), ("I was I was there", ["I was"]),
    ("You need water for this. You need water for this. Then a hat.", ["You need water for this."]),
    ("I love my dog. I love my cat.", []), ("It is very very hot", []), ("Araw araw kaming naglalaro", []), ("Thank you, thank you so much", []),
    ("The first thing is water. The second thing is a hat.", []), ("No, no, no.", []),
    ("It goes on and on and on", []), ("Step by step by step", []),
])  # fmt: skip
def test_repeated_takes(text, found):
    assert slips(find_repeats, text) == found


def test_a_mistake_takes_the_failed_try_with_it():
    lines = analysis("Next we add the salt and pepper.", "Sorry, let me say that again.", "Next we add only the salt.").transcript.lines
    slip = find_mistakes(lines)[0]
    assert (slip.first, slip.last, slip.kind) == (0, 12, "mistake")
    assert find_mistakes(analysis("Do not start over when you make a small mistake here please, it is really fine.").transcript.lines) == []


# Auto Cut


@pytest.mark.parametrize("strength, room", [("light", 0.2), ("normal", 0.12), ("aggressive", 0.08)])
def test_silences_go_but_room_around_speech_stays(strength, room):
    found = analysis("One two 1.5 three four")
    cut = find_removals(found, 0, 2.95, strength)
    words = found.transcript.words
    assert len(cut) == 1 and cut[0].kind == "silence"
    assert (cut[0].start, cut[0].end) == (pytest.approx(words[1].end + room), pytest.approx(words[2].start - room))
    assert cut[0].reason == f"Removed {cut[0].length:.1f} s of silence"


def test_strength_decides_how_short_a_silence_may_be():
    found = analysis("a 1.2 b 0.7 c 0.45 d")
    assert [len(find_removals(found, 0, 4, s)) for s in ("light", "normal", "aggressive")] == [1, 2, 3]


@pytest.mark.parametrize("strength", ["light", "normal", "aggressive"])
def test_no_cut_is_ever_inside_a_word(strength):
    found = analysis("Um 0.8 so um the the first 1.4 thing thing 0.5 you know, 0.5 is is 2 uh, water. 0.9", "Water is, ano, good. 3 Good", duration=25)
    kept_words = 0
    cuts = find_removals(found, 0, 25, strength)
    for word in found.transcript.words:
        inside = [c for c in cuts if c.start < word.end - 0.001 and c.end > word.start + 0.001]
        assert all(c.start <= word.start + 0.001 and c.end >= word.end - 0.001 for c in inside), (word, inside)
        kept_words += not inside
    assert kept_words >= 11 and all(a.end < b.start for a, b in zip(cuts, cuts[1:]))


def test_a_word_in_a_quiet_part_is_kept():
    found = analysis("Hello 0.5 there 0.5 you")
    quiet = found.model_copy(update={"sound": Sound(silences=(Span(start=0.35, end=2.2),), loudness=-20, peak=-3)})
    word = found.transcript.words[1]
    assert not any(c.start < word.end and c.end > word.start for c in find_removals(quiet, 0, 3, "normal"))


def test_filler_and_the_silence_around_it_are_one_cut_with_the_word_as_reason():
    cuts = find_removals(analysis("So 0.9 um 0.9 today"), 0, 4, "normal")
    assert len(cuts) == 1 and cuts[0].kind == "filler" and "um" in cuts[0].reason


def test_a_picture_that_stands_still_goes_when_nobody_speaks():
    still = Analysis(cuts=(), motion=(5.0,) * 20 + (0.0,) * 24 + (5.0,) * 20)
    cuts = find_removals(still, 0, 16, "normal")
    assert [(c.start, c.end) for c in cuts] == [(5.5, 10.5)] and "Nothing moves" in cuts[0].reason
    assert find_removals(Analysis(cuts=(), motion=(0.0,) * 64), 0, 16, "normal") == []  # a slide show or a still picture


# A target length


def test_the_best_part_is_whole_sentences_and_fits():
    lines = ["So we, 0.4 waited 1 there a bit.", "How do you make the best rice?", "First wash it three times.", "Then add the water.", "And that was, 1.5 yes 2 the day."]
    plan, _ = edit(analysis(*lines * 1), Options(target=15, cut=True), duration=40)
    assert report(plan, {"m": item(duration=40)}).after <= 15 * 1.03
    found = analysis(*lines)
    kept = fit_length([Piece("m", 0, found.transcript.lines[-1].end)], {"m": found}, 5.5)[0]
    assert len(kept) == 1
    inside = [line.text for line in found.transcript.lines if line.start >= kept[0][0] and line.end <= kept[0][1]]
    assert inside[0].startswith("How do you make")


def test_a_short_video_is_not_made_shorter():
    assert fit_length([Piece("m", 0, 14)], {}, 15) == [[(0, 14)]]


def test_one_endless_sentence_stops_at_a_word():
    found = analysis(" ".join(["word"] * 200))
    kept = fit_length([Piece("m", 0, 70)], {"m": found}, 15)[0]
    assert len(kept) == 1 and 13 < kept[0][1] - kept[0][0] <= 15
    assert not any(w.start < kept[0][1] < w.end for w in found.transcript.words)


def test_without_speech_every_scene_gives_its_liveliest_part():
    motion = (1.0,) * 20 + (9.0,) * 12 + (1.0,) * 8 + (4.0,) * 40 + (2.0,) * 40
    found = {"m": Analysis(cuts=(10.0, 20.0), motion=motion)}
    kept = fit_length([Piece("m", 0, 30)], found, 9)[0]
    assert len(kept) == 3 and sum(b - a for a, b in kept) == pytest.approx(9, abs=0.3)
    assert 5 <= kept[0][0] and kept[0][1] <= 8.01


def test_cuts_without_speech_follow_the_music():
    beats = tuple(n * 0.5 for n in range(60))
    found = {"m": Analysis(cuts=(10.2, 20.1), motion=(3.0,) * 120, beats=beats)}
    kept = fit_length([Piece("m", 0, 30)], found, 9)[0]
    assert all(any(abs(edge - b) < 0.001 for b in beats) for part in kept for edge in part)


# The whole edit


def test_the_plan_covers_the_whole_file_and_says_who_and_why():
    plan, media = edit(analysis("Hello there. 2 Um, 0.3 welcome back. 1"), duration=5)
    assert plan.video[0].start == 0 and plan.video[-1].end == 5
    assert all(a.end == pytest.approx(b.start) for a, b in zip(plan.video, plan.video[1:]))
    cuts = [e for e in plan.video if e.type == "cut"]
    assert cuts and all(c.made_by == "auto" and c.agent == "cutter" and c.reason for c in cuts)
    told = report(plan, media)
    assert told.before == 5 and told.cuts == len(cuts) and told.after == pytest.approx(5 - sum(c.end - c.start for c in cuts))


def test_subtitles_match_the_sound_after_the_cuts():
    found = analysis("Hello there, 1.5 my friend. 2", "Welcome um back.")
    plan, _ = edit(found, duration=8)
    order = Arrangement(plan)
    lines = shown_captions(order)
    assert [line.text for line in lines] == ["Hello there, my friend.", "Welcome back."]
    spoken = {w.text.strip(): w for w in found.transcript.words}
    for line in lines:
        for word in line.words:
            source = spoken[word.text]
            assert word.start == pytest.approx(order.find("m", source.start)) and word.end - word.start == pytest.approx(source.end - source.start)
    assert all(a.end <= b.start for a, b in zip(lines, lines[1:]))
    assert max(line.end for line in lines) <= order.length + 0.001


def test_a_line_does_not_flicker_where_something_was_cut_from_the_middle():
    plan, _ = edit(analysis("I 0.2 um 0.2 think so."))
    lines = shown_captions(Arrangement(plan))
    assert [line.text for line in lines] == ["I think so."] and len(lines[0].ids) == 2


def test_removed_words_come_back_with_their_subtitle():
    plan, _ = edit(analysis("I 0.2 um 0.2 think so."))
    video = tuple(e.model_copy(update={"enabled": e.type == "clip"}) for e in plan.video)
    assert texts(plan.model_copy(update={"video": video})) == ["I um think so."]


def test_long_text_is_divided_and_nothing_is_lost():
    text = "this is a long sentence without any end that goes on and on, and it keeps going because nobody ever stopped to breathe while talking"
    plan, _ = edit(analysis(text))
    lines = texts(plan)
    assert " ".join(lines) == text and len(lines) > 1 and all(len(line) <= 60 for line in lines) and lines[0].endswith("on and on,")


def test_bold_reel_shows_a_few_words_at_a_time():
    plan, _ = edit(analysis("one two three four five six seven."), Options(style="bold_reel"))
    assert texts(plan) == ["one two three", "four five six", "seven."]


def test_the_dictionary_fixes_words_and_split_words_are_joined():
    found = analysis("Ang forge, cat pag")
    words = found.transcript.words
    words[3] = words[3].model_copy(update={"text": " pag"})
    more = Word(text="-uusapan", start=words[3].end, end=words[3].end + 0.3, sure=0.5)
    found = found.model_copy(update={"transcript": found.transcript.model_copy(update={"lines": (Line(words=(*words, more)),)})})
    plan, _ = edit(found, dictionary={"forge cat": "ForgeCut", "ANG": "Ang bagong", "nothing": "x"})
    assert texts(plan) == ["Ang bagong ForgeCut pag-uusapan"]
    kept = [w for line in shown_captions(Arrangement(plan)) for w in line.words]
    assert kept[0].start == pytest.approx(0) and all(a.end <= b.start + 1e-6 for a, b in zip(kept, kept[1:]))


def test_each_step_can_be_switched_off():
    found = analysis("Hello 2 there friend.")
    only_cut, _ = edit(found, Options(subtitles=False))
    assert not only_cut.layers and any(e.type == "cut" for e in only_cut.video)
    only_text, _ = edit(found, Options(cut=False))
    assert [e.type for e in only_text.video] == ["clip"] and texts(only_text) == ["Hello", "there friend."]


def test_running_again_gives_the_same_edits_and_no_double_subtitles():
    found = analysis("So um hello there. 2 This is, uh, nice. 1.5 Bye now.")
    once, _ = edit(found)
    twice, _ = edit(found, plan=once)
    short = lambda plan: [(e.type, round(e.start, 3), round(e.end, 3)) for e in plan.video]  # noqa: E731
    assert short(once) == short(twice) and texts(once) == texts(twice)


def test_running_again_keeps_what_the_user_locked():
    found = analysis("Hello 2 there my 2 friend.")
    end = found.transcript.lines[-1].end
    mine = Clip(id="mine", media_id="m", start=0, end=2.0, locked=True)
    words = (PlanWord(text="MY TEXT", start=0.1, end=0.5),)
    note = Caption(id="note", clip_id="mine", start=0, end=1, locked=True, settings=CaptionSettings(words=words))
    plan = EditPlan(video=(mine, Clip(media_id="m", start=2.0, end=end)), layers=(note,))
    kept, _ = edit(found, plan=plan)
    assert kept.video[0] == mine and note in kept.layers and any(e.type == "cut" for e in kept.video)
    over, _ = edit(found, Options(keep_manual=False), plan=plan)
    assert "mine" not in {e.id for e in over.video} and "MY TEXT" not in texts(over)


def test_two_files_stay_in_order_and_do_not_share_a_line():
    plan, media = edit({"a": analysis("Hello from a"), "b": analysis("and b too.")})
    assert list(dict.fromkeys(e.media_id for e in plan.video)) == ["a", "b"] and texts(plan) == ["Hello from a", "and b too."]


def test_a_vertical_video_gets_its_own_text_size():
    plan = EditPlan(format=Format(width=1080, height=1920, fps=30), video=(Clip(media_id="m", start=0, end=5),))
    tall, wide = (next(l.settings for l in edit(analysis("Hello"), **more)[0].layers if l.type == "caption") for more in ({"plan": plan}, {}))
    assert tall.size < wide.size and tall.y < wide.y


def test_a_silent_file_and_a_file_without_results_do_not_break_it():
    plan = EditPlan(video=(Clip(media_id="m", start=0, end=5),))
    assert auto_edit(plan, {"m": item(duration=5)}, {}, Options(target=15), simple_fits).video[0].end == 5


def test_srt_has_the_finished_times():
    plan, _ = edit(analysis("Hello there. 3 Bye."))
    first, second = srt(shown_captions(Arrangement(plan))).split("\n\n")
    assert first.startswith("1\n00:00:00,000 --> 00:00:00,770") and first.endswith("Hello there.")
    assert second.startswith("2\n00:00:0") and "Bye." in second


def test_cut_kinds_are_known_to_the_plan():
    plan, _ = edit(analysis("Um 0.4 the the hat. 2", "Sorry, let me start again.", "Okay 0.5 now."), Options(strength="aggressive", target=15))
    assert all(isinstance(e, (Clip, Cut)) for e in plan.video)
