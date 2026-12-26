"""Changing the edit by hand: subtitles, clips, and undo."""

import os
import random
import time

import pytest

from forgecut.captions.edits import add_line, delete_lines, merge_lines, replace_text, restyle, set_text, set_times, split_line
from forgecut.captions.look import look_for
from forgecut.captions.shown import shown_captions
from forgecut.plan.curves import value_at, with_marks
from forgecut.plan.edits import (
    add_media, bring_back, delete, drop_media, duplicate, gaps, give_back, lock, move, remove_parts, restore, set_clips, split, take_away, trim, turn, used_by_clips,
)
from forgecut.plan.schema import WHOLE, Agent, Caption, CaptionSettings, Clip, ClipSettings, Color, Curve, Cut, EditPlan, Effect, Format, MadeBy, Mark, Overlay, Sound, Transition, Word
from forgecut.plan.effects import transition_at
from forgecut.plan.marks import RAMPS, Target, ramp, with_settings
from forgecut.plan.timing import Arrangement, plays
from forgecut.project import autosave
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


# The subtitles, one line at a time


def shown(plan):
    return shown_captions(Arrangement(plan))


def times(line):
    return [(w.text, round(w.start, 3), round(w.end, 3)) for w in line.words]


def test_fixing_a_word_keeps_every_time(talk):
    before = shown(talk)[0]
    better = set_text(talk, before.ids, "This is the fist long sentences here")
    after = shown(better)[0]
    assert [w[1:] for w in times(after)] == [w[1:] for w in times(before)] and after.text == "This is the fist long sentences here"
    assert all(l.made_by == "manual" and l.locked for l in better.layers if l.id in ("a", "c"))
    assert not next(l for l in better.layers if l.id == "d").locked


def test_more_and_fewer_words_share_the_time(talk):
    line = shown(talk)[0]
    more = shown(set_text(talk, line.ids, "Oh wow This is the very very first long sentence"))[0]
    assert more.text == "Oh wow This is the very very first long sentence"
    assert all(a.end <= b.start + 1e-6 for a, b in zip(more.words, more.words[1:]))
    kept = {w.text: w for w in more.words}
    for word in line.words:
        if word.text in ("is", "first", "long", "sentence"):
            assert kept[word.text].end <= word.end + 1e-6 and kept[word.text].start >= word.start - 1e-6
    short = shown(set_text(talk, line.ids, "first"))[0]
    assert times(short)[0] == ("first", 1.2, 1.6) and short.ids == ("a",)
    assert set_text(talk, line.ids, "  ") == talk == set_text(talk, line.ids, line.text)


def test_a_line_can_move_and_change_its_length(talk):
    last = shown(talk)[-1]  # 4.0 to 5.2 in the finished video
    assert (round(last.start, 2), round(last.end, 2)) == (4, 5.2)
    later = shown(set_times(talk, last.ids, 4.5, 5.7))[-1]
    assert [w[1] for w in times(later)] == [4.5, 4.9, 5.3]
    longer = shown(set_times(talk, last.ids, 4, 5.9))[-1]
    assert longer.end == pytest.approx(5.9) and times(longer) == times(last)
    squeezed = shown(set_times(talk, last.ids, 4, 4.6))[-1]
    assert squeezed.end == pytest.approx(4.6) and [w.text for w in squeezed.words] == ["And", "another", "one"]
    assert all(w.end - w.start > 0.1 for w in squeezed.words)
    over = shown(set_times(talk, last.ids, 1, 2.2))[-1]  # it can't go over the line before it
    assert over.start == pytest.approx(3.2) and over.end == pytest.approx(4.4)
    far = shown(set_times(talk, last.ids, 5.5, 6.7))[-1]
    assert far.end == pytest.approx(6)


def test_moving_a_line_over_a_cut_gives_its_words_to_the_other_clip(talk):
    plan = delete_lines(talk, ["d"])
    line = shown(plan)[0]  # 0 to 3.2, the cut is at 2
    moved = set_times(plan, line.ids, line.start + 1, line.end + 1)
    after = shown(moved)[0]
    assert after.text == line.text and after.start == pytest.approx(1) and after.end == pytest.approx(4.2)
    assert [round(b.start - a.start, 3) for a, b in zip(line.words, after.words)] == pytest.approx([1] * 7, abs=0.41)
    hidden = next(l for l in moved.layers if l.clip_id == "cut")
    assert hidden.id == "b"


def test_split_and_merge_are_each_others_opposite(talk):
    line = shown(talk)[0]
    for word in range(1, 7):
        parts = split_line(talk, line.ids, word)
        assert lines(parts) == [" ".join(line.text.split()[:word]), " ".join(line.text.split()[word:]), "And another one"]
        again = merge_lines(parts, shown(parts)[0].ids, WIDE, fits)
        assert lines(again) == lines(talk) and times(shown(again)[0]) == times(line)
    assert split_line(talk, line.ids, 0) == talk == split_line(talk, line.ids, 7)


def test_lines_that_can_not_be_one(talk):
    assert merge_lines(talk, shown(talk)[-1].ids, WIDE, fits) is None  # there is no next one
    assert merge_lines(restyle(talk, {"size": 0.055}, WIDE, fits), ["a"], WIDE, fits) is None  # too long
    other = talk.changed(video=(*talk.video, Clip(id="z", media_id="other", start=0, end=2)), layers=(*talk.layers, caption(Clip(id="z", media_id="other", start=0, end=2), "New")))
    assert merge_lines(other, ["d"], WIDE, fits) is None  # another file


def test_adding_and_deleting_lines(talk):
    plan, new = add_line(talk, 5.3, "New text", look_for("simple", False))
    assert lines(plan)[-1] == "New text" and shown(plan)[-1].ids == (new,) and shown(plan)[-1].end == pytest.approx(6)
    plan, _ = add_line(talk, 4.5, "After it", look_for("simple", False))  # inside a line: right after it
    assert shown(plan)[-1].start == pytest.approx(5.2)
    plan, _ = add_line(talk, 3.2, "Between two", look_for("simple", False))
    assert lines(plan)[1] == "Between two" and shown(plan)[1].end == pytest.approx(4)
    plan, _ = add_line(plan, 3.5, "Next free place", look_for("simple", False))
    assert shown(plan)[-1].text == "Next free place" and shown(plan)[-1].start == pytest.approx(5.2)
    assert add_line(plan, 3.5, "No room", look_for("simple", False)) is None
    assert lines(delete_lines(talk, ["a", "c"])) == ["And another one"]
    assert add_line(EditPlan(), 0, "Nothing plays", look_for("simple", False)) is None


def test_find_and_replace_everywhere(talk):
    plan, count = replace_text(talk, "an", "x")
    assert count == 0 and plan == talk  # only whole words
    plan, count = replace_text(talk, "SENTENCE here", "phrase over there")
    assert count == 1 and lines(plan)[0] == "This is the first long phrase over there"
    plan, count = replace_text(talk, "you", "we")  # also in the removed part
    assert count == 1 and "um well we know" in [" ".join(w.text for w in l.settings.words) for l in plan.layers]
    assert replace_text(talk, "this", "That", exact=True)[1] == 0
    plan, count = replace_text(talk, "first long", "")  # words of two clips
    assert count == 1 and lines(plan)[0] == "This is the sentence here"


# The video


def video(plan):
    return [(e.type[1] if e.enabled else e.type, round(e.start, 2), round(e.end, 2)) for e in plan.video]


def test_split_keeps_everything_playing_the_same(talk):
    assert lines(split(talk, "two", 5)) == lines(talk)  # inside a word
    half = split(talk, "two", 5.2)
    assert video(half) == [("l", 0, 2), ("u", 2, 4), ("l", 4, 5.2), ("l", 5.2, 8)]
    assert [times(x) for x in shown(half)] == [times(x) for x in shown(talk)]
    assert split(talk, "two", 4.01) == talk == split(talk, "two", 7.99)


def test_trimming_makes_a_removed_part_and_takes_it_back(talk):
    short = trim(talk, "two", 4, 6.5, 8)
    assert video(short)[-2:] == [("l", 4, 6.5), ("u", 6.5, 8)] and short.video[-1].locked
    assert lines(short)[-1] == "And"
    shorter = trim(short, "two", 4, 5, 8)
    assert video(shorter)[-1] == ("u", 5, 8)  # one part, not two
    back = trim(shorter, "two", 4, 8, 8)
    assert video(back) == video(talk) and lines(back) == lines(talk)


def test_an_edge_brings_back_what_was_cut(talk):
    wide = trim(talk, "one", 0, 3, 8)
    assert video(wide) == [("l", 0, 3), ("u", 3, 4), ("l", 4, 8)]
    assert "um well" in " | ".join(lines(wide)) and wide.kept[0].start == 2 and wide.kept[0].end == 3
    all_of_it = trim(talk, "one", 0, 99, 8)  # it stops at the clip that plays the rest
    assert video(all_of_it) == [("l", 0, 4), ("l", 4, 8)]
    from_right = trim(talk, "two", 1, 8, 8)
    assert video(from_right) == [("l", 0, 2), ("l", 2, 8)]
    assert trim(talk, "one", 1.99, 2, 8).video[1].end - trim(talk, "one", 1.99, 2, 8).video[1].start == pytest.approx(0.1)


def test_delete_and_restore(talk):
    less = delete(talk, ["two"])
    assert video(less) == [("l", 0, 2), ("u", 2, 4), ("u", 4, 8)] and lines(less) == ["This is the first"]
    assert [g.ids for g in gaps(less)] == [("cut", "two")] and gaps(less)[0].length == 6
    assert less.video[-1].locked
    everything = restore(less, ["cut", "two"])
    assert lines(everything) == ["This is the first um well you know long sentence here", "And another one"] or len(lines(everything)) == 3
    assert Arrangement(everything).length == 8 and all(not e.enabled and e.locked for e in everything.video[1:])
    again = delete(everything, ["cut"])
    assert video(again)[1] == ("u", 2, 4)
    assert delete(talk, ["d"]).video == talk.video and lines(delete(talk, ["d"])) == ["This is the first long sentence here"]


def test_only_a_part_comes_back(talk):
    first = give_back(talk, ["cut"], 0.5, from_start=True)
    assert video(first) == [("l", 0, 2.5), ("u", 2.5, 4), ("l", 4, 8)]
    last = give_back(talk, ["cut"], 0.5, from_start=False)
    assert video(last) == [("l", 0, 2), ("u", 2, 3.5), ("l", 3.5, 8)]
    two = delete(talk, ["two"])
    both = give_back(two, ["cut", "two"], 3, from_start=True)
    assert video(both) == [("l", 0, 5), ("u", 5, 8)]
    assert video(give_back(talk, ["cut"], 1.99, from_start=True)) == [("l", 0, 4), ("l", 4, 8)]  # no crumbs


def test_a_deleted_clip_comes_back_as_it_was(talk):
    fast = set_clips(talk, ["two"], {"speed": 2, "volume": 0.5})
    assert fast.video[2].settings.speed == 2 and fast.video[2].made_by == MadeBy.MANUAL and not fast.video[2].locked
    gone = delete(fast, ["two"])
    assert gone.video[2].type == "cut" and Arrangement(gone).length == 2
    back = Arrangement(restore(gone, ["two"]))
    assert back.length == Arrangement(fast).length == 4 and back.clips[1].settings == fast.video[2].settings
    part = give_back(gone, ["cut", "two"], 1, False)
    assert part.video[-1].type == "clip" and part.video[-1].settings.speed == 2 and part.video[-1].start == 7
    trimmed = trim(fast, "two", 4, 6, 8)
    assert trimmed.video[3].settings.clip == fast.video[2].settings


def test_turning_edits_off_and_on(talk):
    off = turn(talk, ["two", "a"], False)
    assert Arrangement(off).length == 2 and lines(off) == [] and gaps(off)[0].ids == ("cut", "two")
    assert off.video[2].locked and off.layers[0].locked and not off.layers[3].locked
    assert turn(off, ["two", "a"], True) == lock(talk, ["two", "a"], True)
    assert not lock(off, ["two"], False).video[2].locked
    shown_again = turn(talk, ["cut"], False)  # a cut that is off plays
    assert Arrangement(shown_again).length == 8 and lines(shown_again)[:2] == ["This is the first", "um well you know long sentence here"]
    assert restore(off, ["two"]).video[2].enabled


def test_removing_words_and_bringing_them_back(talk):
    less = remove_parts(talk, [("two", 4.4, 4.8), ("two", 4.8, 5.2), ("one", 0.0, 0.4)], "Words you removed")
    assert video(less) == [("u", 0, 0.4), ("l", 0.4, 2), ("u", 2, 4), ("l", 4, 4.4), ("u", 4.4, 5.2), ("l", 5.2, 8)]
    assert lines(less) == ["is the first long", "And another one"] and all(e.locked for e in less.video if e.type == "cut" and e.id != "cut")
    cut = less.video[4]
    some = bring_back(less, [(cut.id, 4.4, 4.8)])
    assert video(some)[3:] == [("l", 4, 4.8), ("u", 4.8, 5.2), ("l", 5.2, 8)] and lines(some)[0] == "is the first long sentence"
    everything = bring_back(some, [(e.id, e.start, e.end) for e in some.video if e.type == "cut"])
    assert video(everything) == [("l", 0, 8)] and Arrangement(everything).length == 8
    assert " ".join(lines(everything)) == "This is the first um well you know long sentence here And another one"
    by_ai = remove_parts(talk, [("two", 6, 8)], "Boring", made_by=MadeBy.AI, agent=Agent.CUTTER, locked=False, kind="boring")
    assert (by_ai.video[-1].made_by, by_ai.video[-1].settings.kind, by_ai.video[-1].locked) == (MadeBy.AI, "boring", False)
    parts = split(talk, "two", 6)  # the user split here, so it stays split
    gone = remove_parts(parts, [("two", 4.5, 5)], "x")
    again = bring_back(gone, [(gone.video[3].id, 4.5, 5)])
    assert video(again)[2:] == [("l", 4, 6), ("l", 6, 8)]


def test_order_copies_and_other_files(talk):
    turned = move(talk, ["two"], 0)
    assert [e.id for e in turned.video] == ["two", "one", "cut"]
    assert lines(turned) == ["long sentence here", "And another one", "This is the first"]
    assert [e.id for e in move(talk, ["one"], 1).video] == ["cut", "two", "one"]
    double, new = duplicate(talk, ["two"])
    assert lines(double)[-2:] == ["long sentence here", "And another one"] and len(lines(double)) == 4
    changed = trim(double, new[0], 4, 6, 8)
    assert len(lines(changed)) == 3 and lines(changed)[1] == "And another one"  # the first one keeps its words
    assert delete(double, new) == talk.changed(layers=delete(double, new).layers) and lines(delete(double, new)) == lines(talk)
    more, clip_id = add_media(talk, "other", 3, 1)
    assert [e.id for e in more.video] == ["one", "cut", clip_id, "two"] and used_by_clips(more) == {"m", "other"}
    assert drop_media(more, "m").video == (more.video[2],) and not drop_media(more, "m").layers


def covered(plan, step=None, media="m"):
    """Every moment of the file is either in a clip or in a removed part."""
    spans = sorted((e.start, e.end) for e in plan.video if e.media_id == media)
    at = 0
    for a, b in spans:
        assert a <= at + 0.001, (step, f"nothing holds {at:.3f} to {a:.3f}")
        at = max(at, b)
    return at


def in_sync(plan, step=None):
    order = Arrangement(plan)
    owners = {e.id: e for e in plan.video}
    for layer in (l for l in plan.layers if l.clip_id):
        owner = owners[layer.clip_id]
        for word in layer.settings.words if layer.type == "caption" else ():
            middle = (word.start + word.end) / 2
            assert owner.start - 1e-6 <= middle <= owner.end + 1e-6, (step, word, owner, layer.start, layer.end)
    lines = shown_captions(order)
    for a, b in zip(lines, lines[1:]):
        assert a.end <= b.start + 1e-6, (step, times(a), a.start, a.end, times(b), b.start, b.end)
    for line in lines:
        for word in line.words:
            at = (word.start + word.end) / 2
            assert -1e-6 <= at <= order.length + 1e-6


def test_a_part_and_its_copy_come_together_with_one_of_everything():
    first = Clip(id="a", media_id="m", start=0, end=4)
    copy, taken = Clip(id="b", media_id="m", start=0, end=10), Cut(id="c", media_id="m", start=4, end=10)
    sound = lambda i, owner, file="pop": Sound(id=i, clip_id=owner, start=6, end=6.5, settings={"media_id": file})  # noqa: E731
    layers = (Overlay(id="o1", clip_id="c", start=6, end=8), Overlay(id="o2", clip_id="c", start=6, end=8), sound("s1", "c"), Overlay(id="o3", clip_id="b", start=6, end=8), sound("s2", "b"))
    plan = EditPlan(video=(first, taken, copy), layers=layers)
    assert {l.id for l in restore(plan, ["c"]).layers} == {l.id for l in layers}  # both parts are played, with everything
    away = delete(plan, ["b"])
    longer = trim(away, "a", 0, 10, 30)
    owner = next(e.id for e in longer.video if plays(e))
    here = [l.id for l in longer.layers if l.clip_id == owner]
    assert here in (["o1", "o2", "s1"], ["o3", "s2"]) and Arrangement(longer).length == pytest.approx(10)


def well_dressed(plan, step=None):
    """Every clip keeps its colors from its first to its last moment. Transitions are at the edges, one at most.
    An overlay or an effect starts in the clip that it belongs to, for as long as it was, and there is one for every clip that has this moment."""
    edges = set()
    colors = {}
    for layer in plan.layers:
        if layer.type == "color":
            colors.setdefault(layer.clip_id, []).append((layer.start, layer.end))
    for edit in plan.video:
        if edit.media_id == "m":
            at = edit.start
            for start, end in sorted(colors.get(edit.id, ())):
                assert start <= at + 0.001, (step, edit, colors.get(edit.id))
                at = max(at, end)
            assert at >= edit.end - 0.001, (step, edit, colors.get(edit.id))
    owners = {e.id: e for e in plan.video}
    for layer in plan.layers:
        if layer.type == "transition":
            owner, side = owners[layer.clip_id], layer.settings.at
            assert abs(layer.start - (owner.start if side == "start" else owner.end)) < 1e-6, (step, layer, owner)
            assert (owner.id, side) not in edges, step
            edges.add((owner.id, side))
        elif layer.type == "effect" and layer.clip_id is None:
            assert (layer.start, layer.end) == (0, WHOLE), step
        elif layer.type == "effect":
            owner, moment = owners[layer.clip_id], layer.settings.seed
            assert layer.start == moment and layer.end - layer.start == pytest.approx(3) and owner.start - 0.001 <= moment <= owner.end + 0.001, (step, layer, owner)
            assert (owner.id, "fx", moment) not in edges, step
            edges.add((owner.id, "fx", moment))
        elif layer.type == "overlay":
            owner, moment = owners[layer.clip_id], float(layer.settings.shows[1:])
            assert layer.start == moment and layer.end - layer.start == pytest.approx(2) and owner.start - 0.001 <= moment <= owner.end + 0.001, (step, layer, owner)
            assert (owner.id, moment) not in edges, step
            edges.add((owner.id, moment))


EVEN = (0.0, 0.0, 1.0, 1.0)  # a straight line between two marks
LOUDER = Curve(name="volume", marks=(Mark(at=0, value=0, bend=EVEN), Mark(at=30, value=1.5, bend=EVEN)))  # so the volume says which second of the file it is
STRONGER = Curve(name="strength", marks=(Mark(at=0, value=0.1), Mark(at=2.5, value=0.9)))


def marks_in_place(plan, step=None):
    """The marks of a clip stay on their moment of the file, and those of an effect on theirs since its start."""
    for edit in plan.video:
        for curve in getattr(edit.settings, "curves", ()):
            if curve.name == "volume":
                middle = (edit.start + edit.end) / 2
                assert value_at(curve, middle) == pytest.approx(middle * 0.05, abs=2e-3), (step, edit)
                assert all(m.value == pytest.approx(m.at * 0.05, abs=2e-3) for m in curve.marks), (step, curve)
            assert all(a.at < b.at for a, b in zip(curve.marks, curve.marks[1:])), (step, curve)
    for layer in plan.layers:
        if layer.type == "effect" and layer.clip_id:
            assert layer.settings.curves == (STRONGER,), (step, layer)
    order = Arrangement(plan)
    for before, after in zip(order.clips, order.clips[1:]):
        assert after.at == pytest.approx(before.until, abs=1e-6), step
    for clip in order.clips:
        for share in (0.0, 0.3, 0.8, 1.0):
            out = clip.at + share * clip.length
            assert clip.to_out(clip.to_source(out)) == pytest.approx(out, abs=2e-3), (step, clip)


def test_thousands_of_random_edits_lose_nothing(app):
    """Whatever the user does: no moment of the video is lost, every word stays with its picture, and undo works."""
    for seed in range(60):
        dice = random.Random(seed)
        clip = Clip(id="c0", media_id="m", start=0, end=30, settings=ClipSettings(curves=(LOUDER,)))
        spoken = [caption(clip, " ".join(f"w{n}_{k}" for k in range(5)), n * 2.0, id=f"s{n}") for n in range(15)]
        dressed = (Color(clip_id="c0", start=0, end=30, settings={"look": "moody"}), Transition(clip_id="c0", start=0, end=0.5), Transition(clip_id="c0", start=30, end=31, settings={"at": "end"}))
        dressed += tuple(Overlay(id=f"o{n}", clip_id="c0", start=n, end=n + 2, settings={"shows": f"o{n}"}) for n in (3, 11, 24))
        dressed += (*(Effect(id=f"e{n}", clip_id="c0", start=n, end=n + 3, settings={"kind": "glitch", "seed": n, "curves": (STRONGER,)}) for n in (5, 6, 20)), Effect(id="all", start=0, end=WHOLE, settings={"kind": "vhs"}))
        editor = Editor(Project(plan=EditPlan(video=(clip,), layers=(*spoken, *dressed))))
        seen = [editor.plan]
        for _ in range(50):
            plan = before = editor.plan
            playing = [e for e in plan.video if plays(e)]
            cuts = gaps(plan)
            one = dice.choice(playing) if playing else None
            what = dice.choice(["split", "split", "trim", "trim", "delete", "restore", "part", "move", "copy", "text", "times", "turn", "remove", "back", "set", "pass", "ramp"])
            if what == "split" and one:
                plan = split(plan, one.id, dice.uniform(one.start, one.end))
            elif what == "trim" and one:
                plan = trim(plan, one.id, max(0, one.start + dice.uniform(-2, 2)) if dice.random() < 0.5 else one.start, one.end + dice.uniform(-2, 2), 30)
            elif what == "delete" and one and len(playing) > 1:
                plan = delete(plan, [one.id])
            elif what == "restore" and cuts:
                plan = restore(plan, dice.choice(cuts).ids)
            elif what == "part" and cuts:
                gap = dice.choice(cuts)
                plan = give_back(plan, gap.ids, dice.uniform(0, gap.length), dice.random() < 0.5)
            elif what == "move" and one:
                plan = move(plan, [one.id], dice.randrange(len(playing)))
            elif what == "copy" and one and len(playing) < 12:
                plan, _ = duplicate(plan, [one.id])
            elif what == "turn" and dice.random() < 0.3:
                plan = take_away(plan, [dice.choice(plan.video).id])
            elif what == "turn" and len(playing) > 1:
                edit = dice.choice([*plan.video, *plan.layers])
                plan = turn(plan, [edit.id], not edit.enabled)
            elif what == "remove" and one:
                spans = [(one.id, at, at + dice.uniform(0.05, 1.5)) for at in (dice.uniform(one.start, one.end) for _ in range(3))]
                plan = remove_parts(plan, spans, "Words")
            elif what == "back" and cuts:
                edit = dice.choice(dice.choice(cuts).cuts)
                at = dice.uniform(edit.start, edit.end)
                plan = bring_back(plan, [(edit.id, at, at + dice.uniform(0.05, 1))])
            elif what == "pass" and one:
                plan, _ = transition_at(plan, one.id, dice.choice(["slide", "whip"]), dice.choice(["start", "end"]), dice.uniform(0.1, 2))
            elif what == "ramp" and one:
                kind = dice.choice([*RAMPS])
                plan = with_settings(plan, Target(one.id), with_marks(one.settings, "speed", ramp(one, kind))) if one.type == "clip" else plan
            elif what == "set" and one:
                plan = set_clips(plan, [one.id], {"speed": dice.choice([0.5, 1, 2])})
            elif rows := shown(plan):
                line = dice.choice(rows)
                plan = set_text(plan, line.ids, line.text + " more") if what == "text" else set_times(plan, line.ids, line.start + dice.uniform(-1, 1), line.end + dice.uniform(-1, 1))
            if editor.apply(plan, what):
                seen.append(plan)
            assert covered(plan, (seed, what, video(before), video(plan))) == pytest.approx(30, abs=0.001), (seed, what)
            in_sync(plan, (seed, what))
            well_dressed(plan, (seed, what, video(before), video(plan)))
            marks_in_place(plan, (seed, what, video(before), video(plan)))
            for tiny in (e for e in plan.video if e.type == "clip" and e.enabled and e.end - e.start < 0.04):  # only from a piece that was tiny
                assert any(e.end - e.start < 0.06 and e.start < tiny.end and e.end > tiny.start for e in before.video), (seed, what)
        for before in reversed(seen[:-1]):
            editor.undo()
            assert editor.plan == before
        for after in seen[1:]:
            editor.redo()
            assert editor.plan == after


def test_long_videos_stay_quick():
    clips = tuple(Clip(id=f"c{n}", media_id="m", start=n * 3, end=n * 3 + 3) for n in range(1200))
    plan = EditPlan(video=clips, layers=tuple(caption(c, "five words in this one", c.start) for c in clips))
    begin = time.perf_counter()
    plan = trim(plan, "c600", 1801, 1803, 3600)
    plan = split(plan, "c900", 2701.5)
    plan = delete(plan, ["c5"])
    assert time.perf_counter() - begin < 1.5


# Undo, selection and autosave


def test_the_selection_follows_the_plan(app, talk):
    editor, told = Editor(Project(plan=talk)), []
    editor.selection_changed.connect(lambda: told.append(editor.selected))
    editor.select(["two", "d"])
    editor.apply(delete_lines(talk, ["d"]), "delete")
    assert editor.selected == {"two"} and len(told) == 2
    editor.forget("m")
    assert not editor.undo_label


def test_unsaved_work_comes_back_after_a_crash(app, talk, tmp_path, monkeypatch):
    project = Project(plan=talk, path=tmp_path / "My film.forgecut")
    saver = autosave.Autosave(lambda: project)
    assert saver.save() is None  # nothing changed
    project.dirty = True
    saver.save().join()
    assert saver.save() is None and not project.path.exists()  # the user's own file is not touched
    assert autosave.find_lost() == []  # this ForgeCut still runs
    monkeypatch.setattr(autosave, "_alive", lambda _: False)
    lost = autosave.find_lost()
    assert [l.name for l in lost] == ["My film"]
    other = autosave.Autosave(lambda: project)
    found = other.take_over(lost[0])
    assert found.plan == talk and found.dirty and found.path == project.path and other.file.exists()
    other.close()
    assert autosave.find_lost() == []


def test_a_ended_program_is_not_alive():
    assert autosave._alive(autosave._session()) and not autosave._alive([os.getpid(), 1.0]) and not autosave._alive(None)


def test_the_rest_of_a_line_never_joins_the_sentence_before():
    """When the first words of a line are cut out, the other words are still their own line."""
    clip = Clip(id="c1", media_id="m", start=0, end=10, made_by=MadeBy.AUTO)
    plan = EditPlan(video=(clip,), layers=(caption(clip, "first line", 0), caption(clip, "um second line", 3)))
    first_word = plan.layers[1].settings.words[0]
    done = remove_parts(plan, [("c1", first_word.start - 0.1, first_word.end)], "x")
    assert [line.text for line in shown_captions(Arrangement(done))] == ["first line", "second line"]
