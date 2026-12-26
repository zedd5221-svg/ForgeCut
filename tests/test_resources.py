"""Pieces that the user keeps, and the two shelves with folders, colors, stars and notes."""

import json

import pytest

from forgecut.plan import effects, pieces
from forgecut.plan.schema import WHOLE, Caption, Clip, Cut, Curve, EditPlan, Mark, Music, Word, ZoomSettings
from forgecut.plan.timing import Arrangement, span
from forgecut.project import resources
from forgecut.project.model import Project
from forgecut.project.resources import KEY, Folder, Shelf, Tag, Thing, load_own, save_own, shelf_of
from forgecut.project.store import open_project, save_project


def plan_now() -> EditPlan:
    """Three clips with a removed part, a subtitle, two titles, a picture, a zoom, a sound and music."""
    a, cut, b, c = Clip(id="a", media_id="m1", start=0, end=4), Cut(id="x", media_id="m1", start=4, end=5), Clip(id="b", media_id="m1", start=5, end=9, settings={"speed": 2}), Clip(id="c", media_id="m2", start=0, end=6)
    words = Caption(id="w", clip_id="a", start=1, end=2, settings={"words": (Word(text="Hello", start=1, end=2),)})
    plan = EditPlan(video=(a, cut, b, c), layers=(words,))
    for at, kind, long in ((1.0, "title_pop", 2.0), (4.5, "quote", 3.0)):
        plan, _ = effects.effect_at(plan, at, kind, long)
    plan, _ = effects.overlay_at(plan, 6.5, 1.5, {"media_id": "p", "shows": "Beach"})
    plan, _ = effects.sound_at(plan, "s", 7.0, 0.5)
    plan, zoom = effects.zoom_at(plan, 8.0, 2.0)
    curve = Curve(name="strength", marks=(Mark(at=2.5, value=1.0), Mark(at=3.5, value=1.5)))
    settings = ZoomSettings.model_validate(next(l for l in plan.layers if l.id == zoom).settings.model_dump() | {"curves": (curve,)})
    plan = plan.changed(layers=tuple(l.model_copy(update={"settings": settings}) if l.id == zoom else l for l in plan.layers))
    return plan.changed(layers=(*plan.layers, Music(start=0, end=30, settings={"media_id": "song"})))


def of(plan: EditPlan, *kinds: str) -> list[str]:
    return [l.id for l in plan.layers if l.type in kinds]


def test_clips_keep_everything_on_them():
    plan = plan_now()
    piece = pieces.take(plan, {"a", "b", *of(plan, "effect")})
    assert [c.clip.id for c in piece.clips] == ["a", "b"] and not piece.layers and piece.length == pytest.approx(6)
    assert {l.type for l in piece.clips[0].layers} == {"caption", "effect"} and piece.media_ids == {"m1"}
    later, new = pieces.put(plan, piece, 0, 3)
    assert len(new) == 2 and not {"a", "b"} & set(new) and Arrangement(later).length == pytest.approx(Arrangement(plan).length + 6)
    assert sum(l.type == "caption" for l in later.layers) == 2


def test_layers_stay_as_far_apart_as_they_are():
    plan = plan_now()
    ids = of(plan, "effect", "overlay", "sound")
    piece = pieces.take(plan, ids)
    assert not piece.clips and [round(l.after, 2) for l in piece.layers] == [0, 3.5, 5.5, 6.0] and piece.media_ids == {"p", "s"} and piece.length == pytest.approx(7)
    empty = EditPlan(video=(Clip(id="z", media_id="m2", start=0, end=20),))
    later, new = pieces.put(empty, piece, 3.0, 0)
    order = Arrangement(later)
    was = [[round(t, 3) for t in span(l, Arrangement(plan))] for l in plan.layers if l.id in ids]
    now = [[round(t - 2, 3) for t in span(l, order)] for l in later.layers]
    assert len(new) == 4 and now == was and all(l.locked and l.clip_id == "z" for l in later.layers)
    assert [l.settings for l in later.layers] == [l.settings for l in plan.layers if l.id in ids]


def test_the_marks_of_a_zoom_go_along():
    plan = plan_now()
    zoom = next(l for l in plan.layers if l.type == "zoom")
    piece = pieces.take(plan, [zoom.id])
    assert [round(m.at - 2.5 + zoom.start, 3) for m in piece.layers[0].layer.settings.curves[0].marks] == [0, 1]
    later, (new,) = pieces.put(EditPlan(video=(Clip(id="z", media_id="m2", start=10, end=30),)), piece, 5, 0)
    made = next(l for l in later.layers if l.id == new)
    assert made.start == pytest.approx(15) and [round(m.at - made.start, 3) for m in made.settings.curves[0].marks] == [round(m.at - zoom.start, 3) for m in zoom.settings.curves[0].marks]
    assert pieces.put(later, piece, 5.5, 0)[1] == []  # there is one already


def test_an_effect_over_everything_and_music():
    plan = plan_now()
    plan, whole = effects.effect_at(plan, 0, "vhs", whole=True)
    piece = pieces.take(plan, [whole, *of(plan, "music")])
    assert piece.length == pytest.approx(30)
    later, new = pieces.put(EditPlan(video=(Clip(id="z", media_id="m2", start=0, end=5),)), piece, 2, 0)
    by_type = {l.type: l for l in later.layers}
    assert len(new) == 2 and (by_type["effect"].start, by_type["effect"].end, by_type["effect"].clip_id) == (0, WHOLE, None) and by_type["music"].start == 2


def test_what_means_nothing_alone_is_not_kept():
    plan = plan_now()
    assert pieces.take(plan, of(plan, "caption")) is None and pieces.take(plan, []) is None
    assert pieces.put(EditPlan(), pieces.take(plan, of(plan, "effect")), 0, 0) == (EditPlan(), [])
    later, new = pieces.put(EditPlan(video=(Clip(media_id="m", start=0, end=2),)), pieces.take(plan, of(plan, "effect")), 50, 0)
    assert len(new) == 1 and span(later.layers[0], Arrangement(later))[0] < 2  # the second one would come after the end


def test_other_files_and_names():
    plan = plan_now()
    piece = pieces.take(plan, of(plan, "overlay", "sound")).with_files({"p": "new p", "s": 'odd "name"'})
    assert piece.media_ids == {"new p", 'odd "name"'}
    assert pieces.name_of(plan, {"a", "b"}, "Talk") == "Talk and 1 more" and pieces.name_of(plan, {"a", *of(plan, "effect")}, " A \n b ") == "A b"
    assert len(pieces.name_of(plan, {"a", "b", "c"}, "x" * 90)) <= 60


# The shelves


def test_folders_and_tags():
    shelf = Shelf()
    first = shelf.folder_named(" Beach   day ")
    assert first.name == "Beach day" and shelf.folder_named("beach DAY") is first and shelf.folder_named("Beach day", new=True).name == "Beach day 2"
    shelf.give(["m1", "m2"], folder=first.id, star=True)
    shelf.give(["m2"], color="red")
    assert shelf.tag("m2") == Tag(folder=first.id, color="red", star=True) and shelf.tag("nobody") == Tag()
    shelf.change_folder(first.id, name="  ", color="blue")
    assert shelf.folder(first.id).color == ""  # a folder has a name
    shelf.change_folder(first.id, name="Sea", color="blue", open=False)
    assert shelf.folder(first.id) == Folder(id=first.id, name="Sea", color="blue", open=False)
    shelf.drop_folder(first.id)
    assert shelf.tag("m1") == Tag(star=True) and len(shelf.folders) == 1
    shelf.give(["m1"], star=False)
    assert "m1" not in shelf.tags
    shelf.tidy(["m1"])
    assert not shelf.tags


def test_a_project_keeps_its_shelf(tmp_path):
    shelf = Shelf(things=[Thing(kind="note", name="Ideas", text="Start with the waves")])
    plan = plan_now()
    shelf.things.append(Thing(kind="piece", name="Titles", piece=pieces.take(plan, of(plan, "effect"))))
    shelf.give([shelf.things[0].id], color="green", folder=shelf.folder_named("Later").id)
    save_project(Project(extra={KEY: shelf.dump()}), tmp_path / "a.forgecut")
    assert shelf_of(open_project(tmp_path / "a.forgecut").extra[KEY]) == shelf
    assert Shelf().dump() == {}


def test_what_cannot_be_read_does_not_take_the_rest_along():
    good = Thing(kind="note", name="Fine")
    raw = {"folders": [{"name": "Here"}, {"name": 5}, "?"], "things": [good.model_dump(mode="json"), {"kind": "bomb"}], "tags": {good.id: {"star": True}, "b": {"color": "invisible"}}, "files": None}
    shelf = shelf_of(raw)
    assert [f.name for f in shelf.folders] == ["Here"] and shelf.things == [good] and list(shelf.tags) == [good.id]
    assert shelf_of(None) == shelf_of([]) == Shelf()


def test_the_shelf_for_all_projects(monkeypatch, tmp_path):
    monkeypatch.setattr(resources, "resources_dir", lambda: tmp_path)
    assert load_own() == Shelf()
    shelf = Shelf(things=[Thing(kind="note", name="Où est la mer ?")])
    save_own(shelf)
    assert load_own() == shelf and not list(tmp_path.glob("*.part"))
    (tmp_path / "always_here.json").write_text("{ broken")
    assert load_own() == Shelf() and (tmp_path / "always_here.unreadable.json").read_text() == "{ broken"
    save_own(shelf)
    assert json.loads((tmp_path / "always_here.json").read_text(encoding="utf-8"))["things"][0]["name"] == "Où est la mer ?"
