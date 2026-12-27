"""Overlays: pictures and clips of what is said, and the stand-ins for those that the user doesn't have."""

import random

import cv2
import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter

from forgecut.analysis.result import Analysis, Face
from forgecut.auto.edit import Options, auto_edit, report, with_genre
from forgecut.auto.folders import Found, OwnFiles, Wanted, gather
from forgecut.auto.overlays import Own, choose, drawing_of, ideas_in, key_of, names_for, one_more, own_of, said_at, said_names, same_thing
from forgecut.auto.graphics import sentences_of
from forgecut.auto.things import find_thing, names_in
from forgecut.check.problems import find_problems
from forgecut.genres.learn import from_plan
from forgecut.genres.store import all_genres
from forgecut.graphics.overlays import Overlays, Shown, corners, ratio_of
from forgecut.live.steps import find_steps, same_edit
from forgecut.media.probe import MediaError, probe
from forgecut.media.thumbs import make_thumb
from forgecut.plan.describe import layer_text, reviewable
from forgecut.plan.edits import drop_media, move, split, used_by_clips
from forgecut.plan.effects import overlay_at, place, replace_overlays, set_layers
from forgecut.plan.schema import Clip, EditPlan, Format, GenreUse, Loop, MadeBy, Overlay, OverlayLook, OverlaySettings, Track, Tracks, Way
from forgecut.plan.timing import Arrangement, overlays_of, span

from .test_genres import FITS, item, layers, talk
from .test_look import shown
from .test_render import frames_in, make

pytestmark = pytest.mark.usefixtures("app")
TALL, WIDE = Format(width=360, height=640, fps=30), Format(width=640, height=360, fps=30)
LINES = ("Today we went to the beach with my dog", "Then I bought coffee and bread in the city", "We saw a big church and a red car", "After that we had pizza near the river", "And then we took the bus home")


def genre(name="vlog"):
    return next(g for g in all_genres() if g.id == name)


@pytest.fixture(scope="session")
def pictures(tmp_path_factory):
    """The user's own folder: a photo, a cut-out, one with the wrong ending, a clip, and files that are something else."""
    folder = tmp_path_factory.mktemp("my pictures & más")
    (folder / "Dog").mkdir()

    def paint(name, width, height, color, kind=None):
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        image.fill(color)
        assert image.save(str(folder / name), kind)

    paint("Coffee_cup (2).jpg", 400, 300, Qt.GlobalColor.red)
    paint("beach.png", 300, 500, Qt.GlobalColor.blue)
    paint("Dog/IMG_0412.jpg", 640, 360, Qt.GlobalColor.green)
    paint("invoice 2024.png", 50, 50, Qt.GlobalColor.gray)
    paint("pizza.png.jpg", 200, 200, Qt.GlobalColor.yellow, "PNG")
    cut = QImage(200, 300, QImage.Format.Format_ARGB32)
    cut.fill(Qt.GlobalColor.transparent)
    painter = QPainter(cut)
    painter.setBrush(Qt.GlobalColor.red)
    painter.drawEllipse(20, 70, 160, 160)
    painter.end()
    assert cut.save(str(folder / "car.png"))
    (folder / "church.jpg").write_bytes(b"not a picture")
    return folder


def spoken(*lines, faces=None):
    known = Analysis(transcript=talk(*(lines or LINES)), cuts=(), faces=faces)
    return {"v": known}


def film(name="vlog", own=(), found=None, plan=None, shape="same", **more):
    chosen = genre(name)
    options = Options(cut=False, subtitles=False, shape=shape, genre=chosen, use=GenreUse(id=name, name=chosen.name), overlays=True, own=own, **more)
    return auto_edit(plan or EditPlan(video=(Clip(id="a", media_id="v", start=0, end=20),)), {"v": item(duration=20)}, found or spoken(), options, FITS)


def overlay(clip, start, long, **settings):
    return Overlay(clip_id=clip, start=start, end=start + long, settings=settings)


# Pictures as files


def test_pictures_are_media(pictures, tmp_path):
    photo, wrong = probe(pictures / "Coffee_cup (2).jpg"), probe(pictures / "pizza.png.jpg")
    assert (photo.kind, photo.width, photo.height, photo.duration, photo.has_audio) == ("image", 400, 300, 0, False)
    assert wrong.video_codec == "png" and wrong.width == 200  # it goes by what is in the file
    with pytest.raises(MediaError):
        probe(pictures / "church.jpg")
    thumb = QImage(str(make_thumb(photo)))
    assert thumb.width() > thumb.height() > 0 and thumb.pixelColor(5, 5).red() > 200


# What is said, and what files are called


def test_the_same_thing_in_two_languages():
    assert key_of("Dogs") == key_of("aso") == key_of("my dog".split()[1]) == "dog" and key_of("Juan Cruz") == "juan cruz"
    assert find_thing("kape")[1] == find_thing("coffee")[1] == drawing_of("coffee") and drawing_of("my red car") == find_thing("car")[1] and drawing_of("Juan") == ""
    assert "coffee" in names_for("coffee cup") and "" not in names_for("a")


def test_names_of_files_say_what_is_in_them():
    assert {"coffee", "cup"} <= names_in("Coffee_cup (2)") and "dog" in names_in("myDogs2024")
    assert not names_in("IMG_0412") and not names_in("2024-04-01 23-07-47")


def test_what_can_be_seen_is_found(pictures):
    plan = EditPlan(video=(Clip(media_id="v", start=0, end=30),))
    sentences = sentences_of(Arrangement(plan), spoken())
    shows = [i.shows for i in ideas_in(sentences, ())]
    assert shows == ["Beach", "Dog", "Coffee", "Bread", "City", "Church", "Car", "Pizza", "River", "Bus", "Home"][: len(shows)] and len(shows) >= 9
    own = own_of([probe(pictures / "beach.png"), probe(pictures / "Dog" / "IMG_0412.jpg")], pictures)
    mine = {i.shows: i.own.item.path.name for i in ideas_in(sentences, own) if i.own}
    assert mine == {"Beach": "beach.png", "Dog": "IMG_0412.jpg"}  # the second one is called like its folder
    assert not ideas_in(sentences_of(Arrangement(plan), spoken("I think that it was really good", "So what do you want to know")), ())


def test_a_name_that_only_a_file_knows():
    plan = EditPlan(video=(Clip(media_id="v", start=0, end=30),))
    found = spoken("this is the workshop where we build things")
    sentences = sentences_of(Arrangement(plan), found)
    assert "Workshop" not in [i.shows for i in ideas_in(sentences, ())]
    own = (Own(item("w"), frozenset({"workshop"})),)
    assert [i.shows for i in ideas_in(sentences, own) if i.own] == ["Workshop"]
    assert "workshop" in said_names(found.values()) and "the" not in said_names(found.values())


def test_they_are_spread_over_the_video():
    ideas = ideas_in(sentences_of(Arrangement(EditPlan(video=(Clip(media_id="v", start=0, end=40),))), spoken(*LINES)), ())
    for every in (3, 6, 10):
        times = [i.at for i in choose(ideas, every, 20)]
        assert times and all(b - a > every * 0.4 for a, b in zip(times, times[1:]))
    keys = [i.key for i in choose(ideas, 2, 20)]
    assert len(keys) == len(set(keys))
    assert not [i for i in choose(ideas, 3, 20, busy=[(0, 20)])]


# The folder of the user


def test_only_files_that_fit_are_opened(pictures, monkeypatch):
    from forgecut.auto import folders

    opened, real = [], folders.probe
    monkeypatch.setattr(folders, "probe", lambda path: opened.append(path.name) or real(path))
    found = gather(Wanted(pictures=pictures, said=said_names(spoken().values())))
    assert sorted(opened) == ["Coffee_cup (2).jpg", "IMG_0412.jpg", "beach.png", "car.png", "church.jpg", "pizza.png.jpg"]  # not the invoice
    assert {i.path.name for i in found.pictures} == set(opened) - {"church.jpg"} and found.items == list(found.pictures)
    assert gather(Wanted(pictures=pictures, said=frozenset({"nothing"}))) == Found()


def test_files_for_the_ai(pictures):
    files = OwnFiles([], None, None, pictures=pictures)
    assert files.picture("coffee cup").path.name == "Coffee_cup (2).jpg" and files.picture("my dog").path.parent.name == "Dog" and files.picture("rocket") is None
    mine = item("mine").model_copy(update={"path": pictures / "Coffee.mp4"})
    assert OwnFiles([mine], None, None, pictures=pictures, over=[mine]).picture("coffee") is mine  # what is in the project comes first


# Auto Edit


def test_own_pictures_first_and_stand_ins_for_the_rest(pictures):
    own = own_of([probe(pictures / n) for n in ("Coffee_cup (2).jpg", "beach.png")])
    plan = film(own=own)
    made = layers(plan, "overlay")
    assert len(made) >= 2 and all(l.made_by == MadeBy.AUTO and not l.locked and "is said here" in l.reason for l in made)
    files = {l.settings.shows: l.settings.media_id for l in made if not l.settings.stand_in}
    assert files and set(files.values()) <= {o.item.id for o in own} and any(l.settings.stand_in and l.settings.icon for l in made)
    told = report(plan, {"v": item(duration=20)})
    assert told.overlays == len(made) and told.stand_ins == len(made) - len(files)
    there = overlays_of(Arrangement(plan))
    assert all(a.end <= b.start + 1e-6 for a, b in zip(there, there[1:]))
    said = {w.text.strip().lower(): w.start for l in spoken()["v"].transcript.lines for w in l.words}
    for over in there:
        assert said[over.layer.settings.shows.lower()] == pytest.approx(over.start, abs=0.3)  # when it is said


def test_every_genre_decides_whether_it_has_them():
    first = {"vlog": "sticker", "comedy": "sticker", "hype_reel": "sticker", "tutorial": "window", "paper_collage": "paper", "cinematic": "none", "horror": "none"}
    assert {g.id: g.overlays.style for g in all_genres() if g.id in first} == first
    assert not layers(film("horror"), "overlay") and not layers(film("cinematic"), "overlay")
    looks = {name: {l.settings.look for l in layers(film(name), "overlay")} for name in ("vlog", "tutorial", "paper_collage")}
    assert looks == {"vlog": {"sticker"}, "tutorial": {"window"}, "paper_collage": {"paper"}}


def test_they_do_not_cover_a_face_or_each_other():
    face = Face(x=0.35, y=0.15, w=0.3, h=0.5, sure=0.9)
    found = spoken(faces=((face,),) * 200)
    for shape in ("same", "reel"):
        plan = film(found=found, shape=shape)
        made = layers(plan, "overlay")
        assert made
        if shape == "same":
            for one in made:
                xs, ys = zip(*corners(one.settings, 1.0, WIDE))
                wide, high = min(max(xs), 0.65) - max(min(xs), 0.35), min(max(ys), 0.65) - max(min(ys), 0.15)
                assert min(xs) > -0.02 and max(xs) < 1.02 and (wide <= 0.03 or high <= 0.03), one.settings


def test_replaced_ones_stay_and_are_remembered(pictures):
    mine = probe(pictures / "beach.png")
    first = film()
    swap = layers(first, "overlay")[0]
    plan = replace_overlays(first, [swap.id], mine.id)
    kept = next(l for l in plan.layers if l.id == swap.id)
    assert kept.locked and kept.made_by == MadeBy.MANUAL and not kept.settings.stand_in and (kept.start, kept.settings.x, kept.settings.size) == (swap.start, swap.settings.x, swap.settings.size)
    again = film("comedy", plan=plan)
    assert next(l for l in again.layers if l.id == swap.id) == kept  # Auto Edit leaves it alone
    media = {"v": item(duration=20), mine.id: mine}
    other = with_genre(plan, media, spoken(), genre("tutorial"), GenreUse(id="tutorial", name="Tutorial"), FITS)
    assert next(l for l in other.layers if l.id == swap.id) == kept and {l.settings.look for l in layers(other, "overlay") if not l.locked} <= {"window"}
    unlocked = plan.changed(layers=tuple(l.model_copy(update={"locked": False, "made_by": MadeBy.AUTO}) for l in plan.layers))
    own = own_of([mine.model_copy(update={"path": pictures / "IMG_1.png"})])  # its name says nothing, but it was put there
    more = with_genre(unlocked, media, spoken(), genre("tutorial"), None, FITS, None, own)
    assert mine.id in {l.settings.media_id for l in layers(more, "overlay") if l.settings.shows == swap.settings.shows}


def test_locked_tracks_and_old_projects():
    assert not layers(film(plan=EditPlan(video=(Clip(id="a", media_id="v", start=0, end=20),), tracks=Tracks(overlays=Track(locked=True)))), "overlay")
    old = EditPlan().model_dump()
    del old["tracks"]["overlays"]
    assert EditPlan.model_validate(old) == EditPlan()


def test_a_genre_learns_them():
    learned = from_plan(film("tutorial"), genre("horror"), WIDE)
    assert learned.overlays.style == "window" and 1 < learned.overlays.every < 30
    assert from_plan(film("horror"), genre("vlog"), WIDE).overlays.style == "none"


# In the plan


def test_an_overlay_goes_with_its_clip():
    video = (Clip(id="a", media_id="v", start=10, end=14, settings={"speed": 2}), Clip(id="b", media_id="v", start=20, end=26))
    plan = EditPlan(video=video, layers=(overlay("a", 12, 3, shows="Dog"),))
    layer = plan.layers[0]
    assert span(layer, Arrangement(plan)) == pytest.approx((1, 4))
    moved = move(plan, ["a"], 1)
    assert span(moved.layers[0], Arrangement(moved)) == pytest.approx((7, 8))
    assert len(split(plan, "a", 11).layers) == 1
    placed = place(plan, layer.id, 3, 5)
    assert span(placed.layers[0], Arrangement(placed)) == pytest.approx((3, 5)) and placed.layers[0].clip_id == "b"


def test_a_file_that_is_used_or_taken_away():
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=9),), layers=(overlay("a", 1, 2, media_id="p", shows="Dog"),))
    assert "p" in plan.media_ids() and used_by_clips(plan) == {"v", "p"}
    assert not drop_media(plan, "p").layers
    assert layer_text(plan.layers[0], {"p": "my file"}) == "Dog" and layer_text(overlay("a", 1, 2, media_id="p"), {"p": "my file"}) == "my file"
    assert layer_text(overlay("a", 1, 2, shows="Dog"), {}) == "Dog, stand-in" and layer_text(overlay("a", 1, 2), {}) == "Picture, stand-in" and layer_text(overlay("a", 1, 2, media_id="x"), {}) == "Missing file"
    mine, auto = plan, plan.changed(layers=(plan.layers[0].model_copy(update={"made_by": MadeBy.AUTO}),))
    assert not reviewable(mine) and reviewable(auto) == [(plan.layers[0].id,)]


def test_the_same_stand_in_twice():
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=19),), layers=(overlay("a", 1, 2, shows="Dog"), overlay("a", 5, 2, shows="aso"), overlay("a", 9, 2, shows="Cat"), overlay("a", 12, 2, shows="dogs", media_id="p")))
    assert same_thing(plan, plan.layers[0].id) == [plan.layers[1].id] and same_thing(plan, plan.layers[2].id) == []
    nameless = plan.changed(layers=(overlay("a", 1, 2), overlay("a", 5, 2)))
    assert same_thing(nameless, nameless.layers[0].id) == []  # nobody knows what they show


def test_one_more_looks_like_the_others():
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=20),))
    media = {"v": item(duration=20)}
    assert said_at(plan, spoken(), 2.0) and said_at(plan, spoken(), 2.0)[0] in ("Beach", "Dog")
    first, one = one_more(plan, media, spoken(), WIDE, 1.0, 2.4, "Coffee", look="card")
    second, two = one_more(first, media, spoken(), WIDE, 6.0, 2.4, "Rocket")
    now = {l.id: l.settings for l in second.layers}
    assert now[one].look == now[two].look == "card" and now[two].turn == 0 and now[one].icon == find_thing("coffee")[1] and now[two].stand_in
    whole, three = one_more(second, media, spoken(), WIDE, 12.0, 2.4, "City", look="full")
    assert next(l for l in whole.layers if l.id == three).settings.x == 0.5
    assert one_more(plan, media, {}, WIDE, 99, 2.4) is None


def test_the_agents_put_them_there():
    before, after = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=20),)), film(own=())
    steps = find_steps(before, after)
    texts = [s.text for s in steps]
    assert any(t.startswith("Drawing “") for t in texts), texts
    for order in (steps, steps[::-1]):
        plan = before
        for step in order:
            plan = step.do(plan)
        assert same_edit(plan, after)
    other = replace_overlays(after, [layers(after, "overlay")[0].id], "p")
    assert [s.text for s in find_steps(after, other)] == ["Changing an overlay"]


def test_stand_ins_are_a_hint_and_no_mistake():
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=19),), layers=(overlay("a", 1, 2, shows="Dog"), overlay("a", 5, 2, shows="dog"), overlay("a", 9, 2, media_id="p", shows="Cat")))
    media = {"v": item(duration=19), "p": item("p")}
    problems = find_problems(plan, media, {}, WIDE, {"p"})
    assert [(p.kind, p.ids) for p in problems] == [("missing", (plan.layers[2].id,)), ("stand_in", tuple(l.id for l in plan.layers[:2]))]
    assert problems[0].at == pytest.approx(9) and "2 times" in problems[1].detail and problems[1].fix


# How they look


def seen(settings, media=None, at=1.0, left=1.0, size=(360, 640), **more):
    """An overlay on a grey video."""
    art = Overlays((media or {}).get)
    try:
        from forgecut.graphics.overlays import lay

        grey = [np.full((size[1], size[0], 4), 110, np.uint8)]
        shape = Format(width=size[0], height=size[1], fps=30)
        return lay(grey, art.ready([Shown("x", settings, at, left, **more)], size[0], size[1], 1, shape))[0][..., :3].astype(int)
    finally:
        art.close()


@pytest.mark.parametrize("look", OverlayLook.__args__)
def test_every_look_is_in_its_place(look, pictures):
    photo = probe(pictures / "Coffee_cup (2).jpg")
    for s, media in ((OverlaySettings(shows="Coffee", icon="☕", look=look, x=0.5, y=0.4, size=0.5), {}), (OverlaySettings(shows="Coffee", media_id=photo.id, look=look, x=0.5, y=0.4, size=0.5), {photo.id: photo})):
        picture = seen(s, media)
        changed = np.abs(picture - 110).max(axis=2) > 25
        assert changed.any()
        if look == "full":
            assert changed.mean() > 0.9
            if not s.media_id:
                ink = (picture.max(axis=2) < 70).any(axis=1)
                assert ink.any() and not ink[round(0.7 * 640) :].any()  # its word is not behind the subtitles
            continue
        rows, columns = np.flatnonzero(changed.any(axis=1)), np.flatnonzero(changed.any(axis=0))
        xs, ys = zip(*corners(s, ratio_of(s, media.get(s.media_id)), TALL))
        far = 26 if look in ("neon", "comic") else 14  # the light around it, and the rays
        assert (columns[0], columns[-1]) == (pytest.approx(min(xs) * 360, abs=far), pytest.approx(max(xs) * 360, abs=far)) and rows[0] == pytest.approx(min(ys) * 640, abs=far)
        if s.media_id:
            blue, green, red = picture[round(0.4 * 640) - 10, 180]
            assert red > 200 and green < 60 and blue < 60  # the photo itself


def test_cut_outs_and_turned_ones(pictures):
    car = probe(pictures / "car.png")
    picture = seen(OverlaySettings(media_id=car.id, look="sticker", x=0.5, y=0.5, size=0.6, turn=0), {car.id: car})
    assert picture[320, 180, 2] > 200 and picture[320, 180, 0] < 60  # red
    corner = corners(OverlaySettings(size=0.6), ratio_of(OverlaySettings(media_id="x"), car), TALL)[0]
    x, y = round(corner[0] * 360) + 6, round(corner[1] * 640) + 6
    assert np.abs(picture[y, x] - 110).max() < 12  # nothing around it


def test_it_comes_and_goes():
    s = OverlaySettings(shows="Coffee", icon="☕", look="card", enter="fade", color="#FF0000")
    much = lambda **k: np.abs(seen(s, **k) - 110).mean()  # noqa: E731
    assert much(at=0.0) < much(at=0.1) < much(at=1.0) and much(at=2, left=0.02) < much(at=2, left=0.1) < much(at=2, left=1)
    assert much(at=0.0, comes=False) == pytest.approx(much(at=1.0), rel=0.05)
    assert np.abs(seen(s.model_copy(update={"enter": "none"}), at=0.0) - seen(s, at=1.0)).max() <= 2


def test_every_way_to_come_and_go():
    s = OverlaySettings(shows="Coffee", icon="☕", look="card", x=0.4, y=0.6, size=0.5, come=0.4, go=0.4)
    there, nothing = seen(s.model_copy(update={"enter": "none"}), at=1.0), np.full((640, 360, 3), 110.0)
    for way in Way.__args__:
        comes = [seen(s.model_copy(update={"enter": way, "leave": "none"}), at=at, left=2) for at in (0.0, 0.2, 0.41)]
        goes = [seen(s.model_copy(update={"enter": "none", "leave": way}), at=2, left=left) for left in (0.41, 0.2, 0.0)]
        for films in (comes, goes[::-1]):
            assert np.abs(films[2] - there).mean() < 0.6, way
            if way not in ("none", "flicker"):  # a lamp that flickers is seen at once
                assert np.abs(films[0] - nothing).mean() < np.abs(there - nothing).mean() * 0.3, (way, "it is seen before it comes")
                assert np.abs(films[1] - there).mean() > 0.2, way
        assert np.abs(seen(s.model_copy(update={"enter": way, "leave": "same"}), at=2, left=0.2) - goes[1]).max() <= 2, way


def test_every_movement_while_it_is_there():
    s = OverlaySettings(shows="Coffee", icon="☕", look="card", x=0.5, y=0.5, size=0.5, enter="none", leave="none")
    still = seen(s, at=1.0)
    for loop in Loop.__args__[1:]:
        films = [seen(s.model_copy(update={"loop": loop, "loop_strength": much}), at=at, left=4 - at) for much in (0.2, 1.0) for at in (0.15, 0.55, 0.95, 1.3, 1.75)]
        gaps = [np.abs(f - still).mean() for f in films]
        assert max(gaps[5:]) > 0.5, loop
        if loop not in ("spin", "blink"):
            assert max(gaps[:5]) < max(gaps[5:]), f"{loop}: a stronger one moves more"


def test_the_settings_of_a_look(pictures, tmp_path):
    photo = probe(pictures / "Coffee_cup (2).jpg")
    base, media = OverlaySettings(media_id=photo.id, look="card", x=0.5, y=0.5, size=0.6), {photo.id: photo}
    now = lambda **k: seen(base.model_copy(update=k), media)  # noqa: E731
    middle = lambda p: p[320, 180]  # noqa: E731
    assert middle(now())[2] > 200 and 130 < middle(now(opacity=0.4))[2] < 200
    assert now(shadow=0.0).min() > now(shadow=1.0).min() - 1 and np.abs(now(shadow=0.0) - now(shadow=1.0)).mean() > 0.3
    wide, thin = (np.abs(now(look="polaroid", edge=e, edge_color="#00FF00") - (0, 255, 0)).max(axis=2) < 60 for e in (2.0, 0.5))
    assert wide.sum() > thin.sum() * 1.5 > 0
    wall = QImage(200, 200, QImage.Format.Format_RGB32)
    wall.fill(QColor("#10C040"))
    painter = QPainter(wall)
    painter.fillRect(60, 60, 80, 80, Qt.GlobalColor.red)
    painter.end()
    wall.save(str(tmp_path / "wall.png"))
    green = probe(tmp_path / "wall.png")
    for look, place in (("plain", (320, 100)), ("full", (40, 180))):
        shown_, cut = (seen(base.model_copy(update={"media_id": green.id, "look": look, "shadow": 0.0, "key": key, "key_color": "#10C040"}), {green.id: green}) for key in (False, True))
        assert shown_[place][1] > 170 and np.abs(cut[place] - 110).max() < 6 and cut[320, 180][2] > 220, look
    half = QImage(200, 100, QImage.Format.Format_RGB32)
    half.fill(Qt.GlobalColor.blue)
    painter = QPainter(half)
    painter.fillRect(0, 0, 100, 100, Qt.GlobalColor.red)
    painter.end()
    half.save(str(tmp_path / "half.png"))
    two = probe(tmp_path / "half.png")
    for mirror in (False, True):
        picture = seen(base.model_copy(update={"media_id": two.id, "mirror": mirror}), {two.id: two})
        left, right = picture[320, 120], picture[320, 240]
        assert (left[2] > 200 and right[0] > 200) != mirror


@pytest.mark.parametrize("what", ["stand-in", "photo", "clip", "whole clip", "polaroid", "circle", "window", "phone", "neon", "comic", "turning clip"])
def test_the_export_looks_like_the_preview(what, clips, pictures, tmp_path):
    source, clip, photo = probe(clips / "silent.mp4"), probe(clips / "normal's [1].mp4"), probe(pictures / "beach.png")
    settings = {
        "stand-in": {"shows": "Coffee", "icon": "☕"}, "photo": {"media_id": photo.id, "look": "paper", "turn": 5}, "clip": {"media_id": clip.id, "look": "card", "source_start": 0.4},
        **{look: {"media_id": clip.id, "look": look, "source_start": 0.4, "turn": 4 if look == "polaroid" else 0} for look in ("polaroid", "circle", "window", "phone", "neon", "comic")},
        "turning clip": {"media_id": clip.id, "look": "card", "enter": "swing", "leave": "blur", "loop": "swing", "loop_strength": 1.0, "mirror": True, "opacity": 0.8},
        "whole clip": {"media_id": clip.id, "look": "full", "enter": "fade", "source_start": 0.5},
    }[what]  # fmt: skip
    video = Clip(id="a", media_id=source.id, start=0, end=1.4)
    plan = EditPlan(video=(video,), layers=(overlay("a", 0.2, 1.0, **({"x": 0.5, "y": 0.45, "size": 0.6} | settings)),))
    frames, media = [2, 8, 14, 25, 34, 40], [source, clip, photo]
    made = frames_in(make(plan, media, tmp_path / "x", WIDE), WIDE.width, WIDE.height)
    assert len(made) == 42
    preview = shown(plan, media, frames, WIDE)
    without = shown(plan.changed(layers=()), media, frames, WIDE)
    for number, (frame, picture) in enumerate(zip(frames, preview)):
        grey = 16 + (picture[..., 2] * 0.2126 + picture[..., 1] * 0.7152 + picture[..., 0] * 0.0722) * 219 / 255
        gap = np.abs(cv2.blur(grey, (5, 5)) - cv2.blur(made[frame].astype(float), (5, 5)))
        assert gap.mean() < 4.5, (what, frame, gap.mean())
        assert (np.abs(picture.astype(int) - without[number]).mean() > 1) == (frame in (14, 25) or frame in (8, 34) and what != "nothing"), (what, frame)


def test_a_hidden_track_shows_none(clips):
    source = probe(clips / "silent.mp4")
    plan = EditPlan(video=(Clip(id="a", media_id=source.id, start=0, end=1),), layers=(overlay("a", 0, 1, shows="Coffee", icon="☕"),))
    hidden = plan.changed(tracks=Tracks(overlays=Track(hidden=True)))
    off = plan.changed(layers=(plan.layers[0].model_copy(update={"enabled": False}),))
    nothing = shown(plan.changed(layers=()), [source], [15], WIDE)
    assert (shown(hidden, [source], [15], WIDE) == nothing).all() and (shown(off, [source], [15], WIDE) == nothing).all() and (shown(plan, [source], [15], WIDE) != nothing).any()


def test_a_file_that_is_gone_leaves_the_video_alone(clips, tmp_path):
    source = probe(clips / "silent.mp4")
    gone = item("gone").model_copy(update={"kind": "image", "path": tmp_path / "gone.png"})
    plan = EditPlan(video=(Clip(id="a", media_id=source.id, start=0, end=1),), layers=(overlay("a", 0, 1, media_id="gone"), overlay("a", 0, 1, media_id="nobody knows")))
    assert shown(plan, [source, gone], [15], WIDE).shape == (1, 360, 640, 4)


def test_random_ones_never_break_the_preview(clips, pictures):
    source, media = probe(clips / "silent.mp4"), [probe(pictures / n) for n in ("beach.png", "car.png")] + [probe(clips / "normal's [1].mp4")]
    dice = random.Random(3)
    for _ in range(12):
        many = tuple(
            overlay("a", dice.uniform(0, 1.5), dice.uniform(0.1, 2), media_id=dice.choice(["", *(m.id for m in media)]), look=dice.choice(["sticker", "card", "paper", "full"]), x=dice.random(), y=dice.random(),
                    size=dice.uniform(0.08, 2), turn=dice.uniform(-180, 180), enter=dice.choice(["pop", "slide", "fade", "none"]), label=dice.random() < 0.5, shows=dice.choice(["", "Dog", "A very long name of something to see"]), icon=dice.choice(["", "🐶"]))
            for _ in range(3)
        )  # fmt: skip
        plan = EditPlan(video=(Clip(id="a", media_id=source.id, start=0, end=2),), layers=many)
        assert shown(plan, [source, *media], [0, 20, 45, 59], dice.choice([TALL, WIDE])).shape[0] == 4


def test_settings_by_hand():
    plan, made = overlay_at(EditPlan(video=(Clip(id="a", media_id="v", start=0, end=9),)), 2)
    layer = plan.layers[0]
    assert layer.id == made and layer.locked and layer.settings.stand_in and layer.end - layer.start == pytest.approx(2.4)
    assert set_layers(plan, [made], {"size": 0.7}).layers[0].settings.size == 0.7
