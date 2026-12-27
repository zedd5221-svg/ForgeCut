"""The check for problems, the edit list, the transcript and the saved versions, without a window."""

from pathlib import Path

import numpy as np
import pytest

from forgecut.analysis.result import Analysis, Face, Line, Span, Transcript
from forgecut.analysis.result import Word as Said
from forgecut.captions.look import look_for
from forgecut.captions.shown import shown_captions
from forgecut.captions.transcript import parts_to_bring_back, parts_to_remove, spoken_words
from forgecut.check.problems import find_problems, fix_problem
from forgecut.plan.describe import edit_rows, reviewable, when
from forgecut.plan.edits import bring_back, remove_parts, turn
from forgecut.plan.schema import Caption, CaptionSettings, Clip, ClipSettings, Cut, EditPlan, Format, MadeBy, Word
from forgecut.plan.timing import Arrangement
from forgecut.project.model import MediaItem, Project
from forgecut.project.store import open_project, save_project
from forgecut.project.versions import MOST_AUTO, Version, added
from forgecut.render.sound import RATE

pytestmark = pytest.mark.usefixtures("app")  # Qt measures the text

WIDE, TALL = Format(width=1920, height=1080, fps=30), Format(width=1080, height=1920, fps=30)
TEXT = "one two three four five six seven eight nine ten"  # a word every second, 0.6 s long


def item(**more):
    facts = dict(id="m", path=Path("C:/videos/talk.mp4"), kind="video", size=1, modified=0, duration=20, width=1920, height=1080, fps=30, has_audio=True)
    return MediaItem(**(facts | more))


def said(text=TEXT, sure=1.0):
    return tuple(Said(text=f" {w}", start=n, end=n + 0.6, sure=sure) for n, w in enumerate(text.split()))


def heard(**more):
    transcript = Transcript(language="en", asked="auto", model="base", lines=(Line(words=said()),))
    return Analysis(**({"transcript": transcript, "motion": (1.0,) * 80, "black": ()} | more))


def caption(owner, *numbers, shift=0.0, sure=1.0, tall=False, **more):
    words = [Word(text=TEXT.split()[n], start=n + shift, end=n + 0.6 + shift, sure=sure) for n in numbers]
    look = look_for("simple", tall) | more
    return Caption(id=f"t{numbers[0]}", clip_id=owner, start=words[0].start, end=words[-1].end, made_by=MadeBy.AUTO, settings=CaptionSettings(words=tuple(words), **look))


def plan(*captions, video=None, **more):
    return EditPlan(video=video or (Clip(id="a", media_id="m", start=0, end=4.8), Cut(id="x", media_id="m", start=4.8, end=5.9, made_by=MadeBy.AUTO), Clip(id="b", media_id="m", start=5.9, end=10)), layers=captions, **more)


def look(the_plan, found=None, shape=WIDE, media=None, **more):
    return find_problems(the_plan, {"m": media or item()}, {"m": found or heard()}, shape, **more)


def kinds(problems):
    return [p.kind for p in problems]


def test_a_good_edit_has_no_problems():
    assert look(plan(caption("a", 0, 1, 2), caption("b", 6, 7))) == []


def test_a_cut_inside_a_word_is_moved_to_its_edge():
    video = (Clip(id="a", media_id="m", start=0, end=4.4), Cut(id="x", media_id="m", start=4.4, end=6.2), Clip(id="b", media_id="m", start=6.2, end=10))
    cut = plan(video=video)
    problems = look(cut)
    assert kinds(problems) == ["word", "word"] and '"five"' in problems[0].detail and '"seven"' in problems[1].detail
    for problem in problems:
        cut = fix_problem(cut, problem, {"m": item()}, WIDE)
    a, b = Arrangement(cut).clips
    assert a.edit.end == pytest.approx(4.6) and b.edit.start == pytest.approx(6.0)  # both words were heard for more than a half
    assert look(cut) == []


def test_a_split_without_a_cut_is_not_a_problem():
    video = (Clip(id="a", media_id="m", start=0, end=4.3), Clip(id="b", media_id="m", start=4.3, end=10))
    assert look(plan(video=video)) == []


def test_a_subtitle_that_is_late_goes_back():
    late = plan(caption("b", 6, 7, shift=0.8))
    problem, = look(late)
    assert problem.kind == "sync" and "0.8 seconds too late" in problem.detail
    fixed = fix_problem(late, problem, {"m": item()}, WIDE)
    assert fixed.layers[0].start == pytest.approx(6.0, abs=0.02) and look(fixed) == []
    assert look(plan(caption("b", 6, 7, shift=0.2))) == []  # nobody sees that


def test_two_subtitles_at_once():
    one = caption("a", 0, 1).model_copy(update={"end": 2.9})
    double = plan(one, caption("a", 2, 3))
    problem, = look(double)
    assert problem.kind == "overlap" and problem.at == pytest.approx(2.0)
    fixed = fix_problem(double, problem, {"m": item()}, WIDE)
    assert look(fixed) == [] and [w.text for w in fixed.layers[0].settings.words] == ["one", "two"]


def test_text_that_is_too_wide_or_under_the_buttons_of_an_app():
    big = plan(caption("a", 0, 1, 2, 3, size=0.5, y=0.5))
    problem, = look(big)
    assert problem.kind == "area" and "too big" in problem.detail
    assert look(fix_problem(big, problem, {"m": item()}, WIDE)) == []
    low = plan(caption("a", 0, 1, tall=True, y=0.95), caption("b", 6, 7, tall=True, y=0.95))
    problem, = look(low, shape=TALL)
    assert problem.kind == "area" and problem.detail.startswith("2 subtitles") and len(problem.ids) == 2
    assert look(fix_problem(low, problem, {"m": item()}, TALL), shape=TALL) == []
    assert look(low, shape=WIDE) == []


def test_text_over_a_face():
    faces = ((Face(x=0.35, y=0.7, w=0.3, h=0.28, sure=0.9),),) * 50
    covered = plan(caption("a", 0, 1), caption("b", 6, 7))
    problem, = look(covered, heard(faces=faces))
    assert problem.kind == "face" and problem.ids == ("t0", "t6")
    assert look(fix_problem(covered, problem, {"m": item()}, WIDE), heard(faces=faces)) == []


def test_words_the_model_was_not_sure_about():
    problem, = look(plan(caption("a", 2, 3, sure=0.3)))
    assert problem.kind == "unsure" and '"three", "four"' in problem.detail and problem.at == pytest.approx(2)
    assert look(plan(caption("a", 2, 3, sure=0.3).model_copy(update={"locked": True}))) == []  # the user has looked at it


def test_black_and_frozen_pictures_are_cut_out():
    motion = [1.0] * 80
    motion[28:36] = [0.0] * 8  # 7 to 9 s
    found = heard(black=(Span(start=1.2, end=1.7), Span(start=5, end=5.5)), motion=tuple(motion))
    dark = plan(video=(Clip(id="a", media_id="m", start=0, end=10), Clip(id="b", media_id="m", start=0, end=0.9)))
    problems = look(dark, found)
    assert kinds(problems) == ["black", "black", "frozen"] and problems[2].at == pytest.approx(7)
    gone = plan(video=(Clip(id="a", media_id="m", start=0, end=4.8), Cut(id="x", media_id="m", start=4.8, end=5.9), Clip(id="b", media_id="m", start=5.9, end=6.8)))
    assert kinds(look(gone, found)) == ["black"]  # the other ones don't play
    fixed = fix_problem(dark, problems[0], {"m": item()}, WIDE)
    assert Arrangement(fixed).length == pytest.approx(10.4) and "black" not in kinds(look(fixed, found))[:1]


def test_clips_that_are_only_a_flash():
    video = (Clip(id="a", media_id="m", start=0, end=0.8), Cut(media_id="m", start=0.8, end=1.7), Clip(id="tiny", media_id="m", start=1.7, end=1.9), Cut(media_id="m", start=1.9, end=2.9), Clip(id="b", media_id="m", start=2.9, end=10))
    short = plan(video=video)
    problem, = look(short)
    assert problem.kind == "short" and problem.ids == ("tiny",)
    assert [c.id for c in Arrangement(fix_problem(short, problem, {"m": item()}, WIDE)).clips] == ["a", "b"]


def test_a_jump_in_the_volume():
    t = np.arange(20 * RATE) / RATE
    tone = np.sin(2 * np.pi * 200 * t) * np.where(t < 5, 0.02, 0.4)
    sounds = {"m": np.repeat((tone * 32767).astype(np.int16)[:, None], 2, 1)}
    loud = plan()
    problem, = look(loud, sounds=sounds)
    assert problem.kind == "loud" and "louder" in problem.detail and problem.at == pytest.approx(4.8)
    assert look(fix_problem(loud, problem, {"m": item()}, WIDE), sounds=sounds) == []


def test_missing_files_come_first():
    problems = look(plan(caption("a", 0, sure=0.1)), missing={"m", "not used"})
    assert kinds(problems) == ["missing", "unsure"] and "talk.mp4" in problems[0].detail


def test_the_check_can_be_stopped():
    assert look(plan(caption("a", 0, sure=0.1)), stopped=lambda: True) == []


# The edit list and the review


def test_every_edit_is_one_row_in_the_order_of_the_video():
    video = (Clip(id="a", media_id="m", start=0, end=4.8, settings=ClipSettings(speed=2, volume=0.5)), Cut(id="x", media_id="m", start=4.8, end=5.9, made_by=MadeBy.AUTO, reason="Silence"), Clip(id="b", media_id="m", start=5.9, end=10), Clip(id="off", media_id="m", start=0, end=1, enabled=False))
    rows = edit_rows(plan(caption("b", 6, 7), caption("x", 5), video=video), {"m": "talk"})
    assert [(r.id, r.kind, round(r.at, 1)) for r in rows] == [("a", "clip", 0), ("x", "cut", 2.4), ("t6", "caption", 2.5), ("off", "clip", 6.5)]
    assert rows[0].text == "Speed 2x, volume 50%" and rows[1].reason == "Silence" and not rows[3].on
    assert when(plan(caption("b", 6, 7), video=video), "t6") == pytest.approx(2.5) and when(plan(), "nothing") is None


def test_the_review_shows_every_place_once():
    auto = dict(media_id="m", made_by=MadeBy.AUTO)
    video = (Cut(id="1", start=0, end=1, **auto), Clip(media_id="m", start=1, end=2), Cut(id="2", start=2, end=2.5, **auto), Cut(id="3", start=2.5, end=3, **auto),
             Clip(media_id="m", start=3, end=4), Cut(id="kept", start=4, end=5, locked=True, **auto), Clip(media_id="m", start=5, end=6), Cut(id="mine", media_id="m", start=6, end=7))  # fmt: skip
    edit = plan(caption(None, 0), video=video)
    assert reviewable(edit) == [("1",), ("2", "3")]
    assert reviewable(edit, again=True) == [("1",), ("2", "3"), ("kept",)]


# The transcript


def texts(words, on=True):
    return " ".join(w.text for w in words if w.on == on)


def test_cutting_the_text_cuts_the_video_and_back():
    edit = plan(caption("a", 0, 1, 2, 3))
    words = spoken_words(edit, lambda _: said())
    assert texts(words) == "one two three four seven eight nine ten" or texts(words) == "one two three four five seven eight nine ten"
    number = next(n for n, w in enumerate(words) if w.text == "two")
    shorter = remove_parts(edit, parts_to_remove(edit, words, [number, number + 1]), "Removed")
    after = spoken_words(shorter, lambda _: said())
    assert "two" not in texts(after).split() and "three" not in texts(after).split() and texts(after).startswith("one four")
    assert [w.text for w in after] == [w.text for w in words]  # they stay in the text, crossed out
    assert " ".join(w.text for l in shown_captions(Arrangement(shorter)) for w in l.words) == "one four"
    gone = [n for n, w in enumerate(after) if w.text in ("two", "three")]
    back = bring_back(shorter, parts_to_bring_back(shorter, after, gone))
    assert texts(spoken_words(back, lambda _: said())) == texts(words)
    assert Arrangement(back).length == pytest.approx(Arrangement(edit).length, abs=0.15)


def test_words_of_a_part_that_is_turned_off_are_crossed_out():
    edit = turn(plan(), ["b"], False)
    assert set(texts(spoken_words(edit, lambda _: said()), on=False).split()) >= {"seven", "eight", "nine", "ten"}


# Versions


def test_versions_are_saved_in_the_project(tmp_path):
    first, second = Version("First try", plan()), Version("Before Auto Edit", plan(caption("a", 0, 1)), auto=True)
    project = Project(media=[item()], plan=plan(), versions=[second, first], extra={"ignored": ["black m 1.0"]})
    save_project(project, tmp_path / "it's mine.forgecut")
    again = open_project(tmp_path / "it's mine.forgecut")
    assert [(v.name, v.auto, v.plan, v.when, v.id) for v in again.versions] == [(v.name, v.auto, v.plan, v.when, v.id) for v in (second, first)]
    assert again.extra == {"ignored": ["black m 1.0"]}


def test_only_automatic_versions_are_thrown_away():
    versions = []
    for n in range(MOST_AUTO + 5):
        versions = added(versions, Version(f"auto {n}", plan(video=(Clip(media_id="m", start=0, end=n + 1),)), auto=True))
        if n < 3:
            versions = added(versions, Version(f"mine {n}", plan()))
    assert sum(v.auto for v in versions) == MOST_AUTO and sum(not v.auto for v in versions) == 3
    assert len(added(versions, Version("again", versions[0].plan, auto=True))) == len(versions)


def test_too_little_memory_is_not_a_damaged_file(monkeypatch):
    from forgecut.core import pc
    from forgecut.core.ffmpeg import FFmpegError

    assert pc._memory_left() > 0
    monkeypatch.setattr(pc, "_memory_left", lambda: 5 * pc.GB)
    assert pc.short_of_memory(MemoryError()) and pc.short_of_memory(FFmpegError("Error: Cannot allocate memory")) and pc.short_of_memory(OSError(22, "The paging file is too small"))
    assert not pc.short_of_memory(FFmpegError("moov atom not found")) and not pc.short_of_memory()
    monkeypatch.setattr(pc, "_memory_left", lambda: pc.GB // 4)
    assert pc.short_of_memory(FFmpegError("Conversion failed!"))
