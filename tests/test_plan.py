import pytest
from pydantic import ValidationError

from forgecut.plan.schema import (
    Caption, CaptionSettings, Clip, ClipSettings, Color, Crop, Cut, CutSettings, EditPlan, Format, FramePoint,
    MadeBy, Music, MusicSettings, Reframe, ReframeSettings, Sound, SoundSettings, Transition, Word, Zoom,
)


def full_plan() -> EditPlan:
    clip = Clip(id="c1", media_id="m1", start=0, end=4, settings=ClipSettings(speed=1.5, crop=Crop(left=0.1)))
    words = (Word(text="Kumusta", start=1, end=1.4), Word(text="guys", start=1.4, end=1.8))
    return EditPlan(
        format=Format(width=1080, height=1920, fps=30),
        video=(
            clip,
            Cut(id="x1", media_id="m1", start=4, end=6.1, made_by="auto", agent="cutter", reason="Removed 2.1s silence", settings=CutSettings(kind="silence")),
            Clip(id="c2", media_id="m1", start=6.1, end=9),
        ),
        layers=(
            Zoom(clip_id="c1", start=1, end=2),
            Reframe(clip_id="c1", start=0, end=4, settings=ReframeSettings(path=(FramePoint(time=0, x=0.5, y=0.5),))),
            Transition(clip_id="c2", start=6.1, end=6.6),
            Caption(clip_id="c1", start=1, end=2, settings=CaptionSettings(words=words)),
            Color(start=0, end=6),
            Sound(clip_id="c1", start=1, end=1.5, settings=SoundSettings(media_id="s1")),
            Music(start=0, end=6, settings=MusicSettings(media_id="s2")),
        ),
    )


def test_every_edit_type_survives_json():
    plan = full_plan()
    assert EditPlan.model_validate_json(plan.model_dump_json()) == plan


def test_new_edits_are_manual_on_unlocked_and_have_their_own_id():
    a, b = Clip(media_id="m", start=0, end=1), Clip(media_id="m", start=0, end=1)
    assert a.id != b.id
    assert (a.made_by, a.enabled, a.locked) == (MadeBy.MANUAL, True, False)


def test_media_ids_covers_clips_cuts_and_sounds():
    assert full_plan().media_ids() == {"m1", "s1", "s2"}


def test_plans_cannot_be_changed_in_place():
    with pytest.raises(ValidationError):
        full_plan().video[0].start = 3


@pytest.mark.parametrize("bad", [
    {"start": 5, "end": 5},
    {"start": -1, "end": 5},
    {"start": 0, "end": float("inf")},
    {"start": 0, "end": 5, "settings": {"speed": 0}},
    {"start": 0, "end": 5, "settings": {"crop": {"left": 0.6, "right": 0.5}}},
    {"start": 0, "end": 5, "shell": "del *"},
    {"start": 0, "end": 5, "type": "command"},
])
def test_bad_clips_are_refused(bad):
    with pytest.raises(ValidationError):
        EditPlan.model_validate({"video": [{"type": "clip", "media_id": "m", **bad}]})


def test_two_edits_cannot_share_an_id():
    clip = Clip(id="same", media_id="m", start=0, end=1)
    with pytest.raises(ValidationError, match="share the id"):
        EditPlan(video=(clip,), layers=(Color(id="same", start=0, end=1),))


def test_a_layer_must_belong_to_a_real_clip_or_cut():
    cut = Cut(id="x", media_id="m", start=0, end=1)
    assert EditPlan(video=(cut,), layers=(Zoom(clip_id="x", start=0, end=1),))
    with pytest.raises(ValidationError, match="does not exist"):
        EditPlan(video=(cut,), layers=(Zoom(clip_id="gone", start=0, end=1),))


@pytest.mark.parametrize("times", [[(0, 1), (0.5, 1.5)], [(0, 3)], [(1, 0.5)]])
def test_caption_words_must_be_in_order_and_inside(times):
    words = tuple(Word(text="hi", start=s, end=e) for s, e in times)
    with pytest.raises(ValidationError, match="out of order or outside"):
        Caption(start=0, end=2, settings=CaptionSettings(words=words))
