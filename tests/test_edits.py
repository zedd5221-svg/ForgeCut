"""Changing the edit by hand: subtitles, clips, and undo."""

import pytest

from forgecut.captions.edits import restyle
from forgecut.captions.look import look_for
from forgecut.captions.shown import shown_captions
from forgecut.plan.schema import Caption, CaptionSettings, Clip, Cut, EditPlan, Format, Word
from forgecut.plan.timing import Arrangement
from forgecut.project.editor import Editor
from forgecut.project.model import Project

WIDE = Format(width=1920, height=1080, fps=30)


def fits(texts, settings, _width, _height):
    """Bigger letters, fewer of them."""
    return len(" ".join(texts)) <= (12 if settings.style == "bold_reel" and len(texts) > 1 else 2 / settings.size)


def words(text, at=0.0, long=0.4):
    return tuple(Word(text=t, start=round(at + n * long, 3), end=round(at + (n + 1) * long, 3)) for n, t in enumerate(text.split()))


def caption(owner, text, at=0.0, **more):
    said = words(text, at)
    look = more.pop("look", look_for("simple", False))
    joined = more.pop("joined", False)
    return Caption(clip_id=owner.id, start=at, end=said[-1].end, settings=CaptionSettings(words=said, joined=joined, **look), **more)


def lines(plan):
    return [line.text for line in shown_captions(Arrangement(plan))]


@pytest.fixture
def talk():
    """Two clips with a cut between them. One sentence runs over the cut."""
    one, cut, two = Clip(id="one", media_id="m", start=0, end=2), Cut(id="cut", media_id="m", start=2, end=4), Clip(id="two", media_id="m", start=4, end=8)
    captions = (
        caption(one, "This is the first", id="a"),
        caption(cut, "um well you know", 2, id="b"),
        caption(two, "long sentence here", 4, joined=True, id="c"),
        caption(two, "And another one", 6, id="d"),
    )
    return EditPlan(video=(one, cut, two), layers=captions)


def test_a_new_look_changes_only_the_look(talk):
    better = restyle(talk, {"font": "Impact", "color": "#FF0000"}, WIDE, fits)
    assert all(l.settings.font == "Impact" and l.settings.color == "#FF0000" for l in better.layers)
    assert lines(better) == lines(talk) == ["This is the first long sentence here", "And another one"]
    assert [l.id for l in better.layers] == ["a", "b", "c", "d"]


def test_only_the_chosen_subtitle_changes(talk):
    better = restyle(talk, {"y": 0.2}, WIDE, fits, {"d"})
    assert [l.settings.y for l in better.layers] == [0.89, 0.89, 0.89, 0.2]


def test_lines_that_became_too_long_are_divided(talk):
    better = restyle(talk, {"size": 0.1}, WIDE, fits)  # 20 letters fit now
    assert lines(better) == ["This is the first", "long sentence here", "And another one"]
    tiny = restyle(talk, {"size": 0.2}, WIDE, fits)
    assert " ".join(lines(tiny)) == " ".join(lines(talk)) and all(len(line) <= 10 for line in lines(tiny))
    shown = shown_captions(Arrangement(tiny))
    assert all(a.end <= b.start + 1e-6 for a, b in zip(shown, shown[1:]))


def test_another_style_groups_the_words_again_and_back(talk):
    big = restyle(talk, look_for("bold_reel", False), WIDE, fits)
    assert all(len(line.split()) <= 3 for line in lines(big)) and " ".join(lines(big)) == " ".join(lines(talk))
    again = restyle(big, look_for("simple", False), WIDE, fits)
    assert lines(again) == lines(talk)
    hidden = [l for l in again.layers if l.clip_id == "cut"]
    assert " ".join(w.text for l in hidden for w in l.settings.words) == "um well you know"


def test_locked_subtitles_keep_their_own_words(talk):
    locked = talk.model_copy(update={"layers": tuple(l.model_copy(update={"locked": l.id == "d"}) for l in talk.layers)})
    big = restyle(locked, look_for("bold_reel", False), WIDE, fits)
    mine = [l for l in big.layers if l.locked]
    assert "d" in [l.id for l in mine] and " ".join(w.text for l in mine for w in l.settings.words) == "And another one"
    assert all(l.settings.style == "bold_reel" for l in big.layers)


def test_a_plan_without_subtitles_stays_as_it_is():
    plan = EditPlan(video=(Clip(media_id="m", start=0, end=1),))
    assert restyle(plan, {"size": 0.1}, WIDE, fits) == plan


# Undo


def test_undo_and_redo_walk_through_every_change(app, talk):
    editor, told = Editor(Project()), []
    editor.changed.connect(lambda: told.append(editor.plan))
    plans = [editor.plan, talk, restyle(talk, {"y": 0.3}, WIDE, fits), restyle(talk, {"y": 0.4}, WIDE, fits)]
    for number, plan in enumerate(plans[1:]):
        assert editor.apply(plan, f"step {number}")
    assert not editor.apply(plans[-1], "nothing new") and editor.project.dirty
    for number in (2, 1, 0):
        assert editor.undo_label == f"step {number}"
        editor.undo()
        assert editor.plan == plans[number]
    editor.undo()
    assert editor.plan == plans[0] and editor.undo_label == ""
    editor.redo()
    editor.redo()
    assert editor.plan == plans[2] and editor.redo_label == "step 2"
    editor.apply(plans[1], "other way")
    assert editor.redo_label == "" and told[-1] == plans[1]


def test_dragging_is_one_step(app, talk):
    editor = Editor(Project())
    editor.apply(talk, "Auto Edit")
    for n in range(20):
        editor.apply(restyle(talk, {"y": 0.3 + n / 100}, WIDE, fits), "subtitle look", "look y")
    editor.apply(restyle(talk, {"x": 0.3}, WIDE, fits), "subtitle look", "look x")
    editor.undo()
    assert editor.plan.layers[0].settings.y == pytest.approx(0.49)
    editor.undo()
    assert editor.plan == talk
    editor.use(Project())
    assert not editor.undo_label and not editor.redo_label
