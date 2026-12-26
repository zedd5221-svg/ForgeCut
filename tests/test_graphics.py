"""Paper graphics: where they are, what is written on them, and that the export looks like the preview."""

import random
from collections import Counter

import cv2
import numpy as np
import pytest

from forgecut.analysis.result import Analysis, Face
from forgecut.auto.edit import Options, auto_edit, with_genre
from forgecut.auto.effects import Effect
from forgecut.auto.graphics import PULL, Said, find_lists, one_more, person_in, sentences_of, title_for
from forgecut.auto.speech import plain
from forgecut.captions.ass import write_ass
from forgecut.captions.edits import set_strong, set_text
from forgecut.captions.look import look_for
from forgecut.captions.shown import on_picture, shown_captions
from forgecut.check.problems import over_faces
from forgecut.genres.learn import from_plan
from forgecut.genres.store import all_genres
from forgecut.graphics.layout import pieces_of, seen_on, title_text
from forgecut.graphics.stage import Moment, Stage
from forgecut.live.steps import find_steps, same_edit
from forgecut.media.probe import probe
from forgecut.plan.describe import edit_rows, reviewable
from forgecut.plan.edits import move, split
from forgecut.plan.effects import graphic_at, place, set_layers
from forgecut.plan.schema import Agent, Caption, CaptionSettings, Clip, EditPlan, Format, GenreUse, Graphic, GraphicSettings, MadeBy, Track, Tracks, Zoom
from forgecut.plan.timing import Arrangement, pages_of, span
from forgecut.render.geometry import zoom_level
from forgecut.render.person import Scissors

from .test_auto_effects import PHOTO, photo
from .test_edits import words
from .test_genres import FITS, item, layers, talk
from .test_look import shown
from .test_render import SMALL, frames_in, make, numbered  # noqa: F401

pytestmark = pytest.mark.usefixtures("app")  # everything here writes text
TALL = Format(width=360, height=640, fps=30)
WIDE = Format(width=640, height=360, fps=30)
KINDS = ("behind", "list", "frame")


def paper():
    return next(g for g in all_genres() if g.id == "paper_collage")


def settings(kind="behind", *texts, **more):
    return GraphicSettings(kind=kind, texts=[{"text": t, "at": 0.3 + 0.4 * n} for n, t in enumerate(texts)], **more)


def graphic(clip, start, long, kind="behind", *texts, **more):
    return Graphic(clip_id=clip, start=start, end=start + long, settings=settings(kind, *texts, **more))


def spoken(text, slow=0.35):
    """What is said, as sentences."""
    found = {"v": Analysis(transcript=talk(*[s.strip() for s in text.split("|")], pace=slow))}
    return sentences_of(Arrangement(EditPlan(video=(Clip(media_id="v", start=0, end=60),))), found)


# Where it is


def test_a_graphic_belongs_to_a_clip_and_can_go_on_over_the_next_ones():
    video = (Clip(id="a", media_id="v", start=10, end=14, settings={"speed": 2}), Clip(id="b", media_id="v", start=20, end=26))
    plan = EditPlan(video=video, layers=(graphic("a", 12, 4),))
    order = Arrangement(plan)
    assert span(plan.layers[0], order) == pytest.approx((1, 5))  # its length is of the finished video
    assert span(plan.layers[0].model_copy(update={"end": 99}), order) == pytest.approx((1, 8))
    moved = move(plan, ["a"], 1)
    assert span(moved.layers[0], Arrangement(moved)) == pytest.approx((7, 8))  # it goes with its clip, and stops with the video
    two = split(plan, "a", 11)
    assert len(two.layers) == 1 and span(two.layers[0], Arrangement(two)) == pytest.approx((1, 5))


def test_one_after_another_never_two_at_once():
    clip = Clip(id="a", media_id="v", start=0, end=20)
    plan = EditPlan(video=(clip,), layers=(graphic("a", 1, 5), graphic("a", 4, 3), graphic("a", 7, 2), graphic("a", 12, 3), graphic("a", 13, 1).model_copy(update={"enabled": False})))
    pages = pages_of(Arrangement(plan))
    assert [(p.start, p.end, p.comes, p.leaves) for p in pages] == [(1, 4, True, False), (4, 7, False, False), (7, 9, False, True), (12, 15, True, True)]
    assert pages_of(Arrangement(plan.changed(tracks=Tracks(graphics=Track(hidden=True))))) == []


def test_moving_it_by_hand_keeps_its_texts_with_the_words():
    clip = Clip(id="a", media_id="v", start=5, end=25)
    plan = EditPlan(video=(clip,), layers=(graphic("a", 10, 4, "list", "One", "Two"),))
    one = plan.layers[0].id
    said = lambda p: [span(p.layers[0], Arrangement(p))[0] + t.at for t in p.layers[0].settings.texts]  # noqa: E731
    later = place(plan, one, 5.2, 9)
    assert span(later.layers[0], Arrangement(later)) == pytest.approx((5.2, 9)) and said(later) == pytest.approx(said(plan)) and later.layers[0].locked
    longer = place(plan, one, 5, 12)
    assert span(longer.layers[0], Arrangement(longer)) == pytest.approx((5, 12)) and longer.layers[0].settings == plan.layers[0].settings
    moved = place(plan, one, 8, 12)
    assert span(moved.layers[0], Arrangement(moved)) == pytest.approx((8, 12)) and moved.layers[0].settings == plan.layers[0].settings


def test_random_edits_leave_every_step_possible():
    """From any plan with graphics to any other, in the small steps of the agents."""
    for seed in range(40):
        dice = random.Random(seed)
        plan = EditPlan(video=(Clip(media_id="v", start=0, end=30),))
        plans = [plan]
        for _ in range(12):
            what, clip = dice.choice(["add", "add", "split", "move", "place", "text"]), dice.choice(plan.video)
            there = layers(plan, "graphic")
            if what == "add":
                plan = graphic_at(plan, dice.uniform(0, 28), dice.uniform(1, 6), settings(dice.choice(KINDS), "Hello"))[0]
            elif what == "split":
                plan = split(plan, clip.id, dice.uniform(clip.start, clip.end))
            elif what == "move":
                plan = move(plan, [clip.id], dice.randrange(len(plan.video)))
            elif there and what == "place":
                at = dice.uniform(0, 25)
                plan = place(plan, dice.choice(there).id, at, at + dice.uniform(0.5, 6))
            elif there:
                plan = set_layers(plan, [dice.choice(there).id], {"texts": [{"text": f"New {dice.random():.3f}", "at": 1}]})
            plans.append(plan)
            owners = {e.id: e for e in plan.video}
            assert all(owners[l.clip_id].start - 1e-6 <= l.start <= owners[l.clip_id].end + 1e-6 for l in layers(plan, "graphic")), (seed, what)
        before, after = dice.sample(plans, 2)
        steps, now = find_steps(before, after), before
        for step in steps:
            now = step.do(now) or now
        assert same_edit(now, after), seed


# What is written on it


@pytest.mark.parametrize("text, wanted", [
    ("It does the rough cut, subtitles, and motion graphics.", ["rough cut", "subtitles", "motion graphics"]),
    ("I love coffee, tea and cake.", ["coffee", "tea", "cake"]),
    ("Kailangan mo ng itlog, asin, at mantika.", ["itlog", "asin", "mantika"]),
    ("First, clean the pan. | Second, add some oil. | Third, fry the eggs slowly.", ["clean the pan", "add some oil", "fry the eggs slowly"]),
    ("Number one, drink water. | Number two, sleep early. | And finally, stop scrolling.", ["drink water", "sleep early", "stop scrolling"]),
    ("So, the first thing you need is water, | the second thing is a hat, because the sun is strong.", ["water", "hat"]),
    ("The first time I went there was good. | The second one is better.", None),
    ("Well, you know, I think we should go.", None), ("Yesterday, John, my best friend, went home.", None), ("I opened the door and he said, look, there it is.", None),
])  # fmt: skip
def test_what_is_counted_up_becomes_a_list(text, wanted):
    found = find_lists(spoken(text))
    assert [[t.text for t in l.texts] for l in found] == ([wanted] if wanted else [])
    said = [w for s in spoken(text) for w in s]
    for listed in found:
        for one in listed.texts:  # it comes in when it is said
            assert any(w.bare == one.text.split()[0] and abs(listed.start + one.at - w.start) < 0.06 for w in said)
        assert listed.end > listed.start + listed.texts[-1].at + 1


def test_the_title_is_what_matters_most():
    said = spoken("So today we are going to visit Manila | and it is a very small thing | the secret is free")
    counts = Counter(plain(w.text) for s in said for w in s)
    assert title_for(said[0], counts, set())[0] == "visit Manila"
    assert title_for(said[1], counts, {"small"}) is None or "small" not in title_for(said[1], counts, {"small"})[0]
    assert title_for([Said("the", 0, 1, False), Said("and", 1, 2, False)], counts, set()) is None
    assert title_text("motion graphics") == "MOTION\nGRAPHICS" and title_text("motion graphics", True) == "MOTION GRAPHICS"


STORY = ["Hello everyone this is a very useful app", "you need a camera, a light, and a microphone", "and then we go to the old market in Manila", "it was a really beautiful morning there",
         "and people were selling fresh mangoes", "follow me for more videos like this"]  # fmt: skip


def reel(faces=True, plan=None, **more):
    seen = tuple((Face(x=0.42, y=0.2, w=0.12, h=0.3, sure=0.9),) if faces else () for _ in range(400))
    transcript = talk(*(s + "." for s in STORY), pace=0.4)
    long = transcript.lines[-1].end + 0.4
    media, found = {"v": item(duration=long)}, {"v": Analysis(cuts=(), motion=(1.0,) * 400, transcript=transcript, faces=seen)}
    choice = Options(**{"cut": False, "style": "small_words", "shape": "reel", "zooms": True, "graphics": True, "genre": paper(), "use": GenreUse(id="paper_collage", name="Paper Collage")} | more)
    return auto_edit(plan or EditPlan(video=(Clip(media_id="v", start=0, end=long),)), media, found, choice, FITS), media, found


def test_a_raw_clip_becomes_a_paper_reel():
    plan, media, found = reel(effects=(Effect("whoosh", 1, "move"), Effect("pop", 0.3, "pop")))
    order, papers = Arrangement(plan), layers(plan, "graphic")
    kinds = [l.settings.kind for l in papers]
    places = [span(l, order) for l in papers]
    assert kinds[0] == "behind" and kinds.count("list") == 1 and kinds[-1] == "frame" and places[-1][1] == pytest.approx(order.length)
    assert 0.2 < places[0][0] < 0.5 and all(b <= c + 1e-6 for (_, b), (c, _) in zip(places, places[1:]))
    listed = papers[kinds.index("list")].settings
    assert [t.text for t in listed.texts] == ["camera", "light", "microphone"] and not listed.subtitles
    heard = {w.text.strip(" .,"): w.start for w in found["v"].transcript.words}
    for one, (start, end) in zip(papers, places):
        for text in one.settings.texts:  # words of the speaker, not before they are said
            first = text.text.split()[0]
            assert first in heard and start + text.at > heard[first] - 0.1 and start + text.at < end - 0.5
    assert all(l.made_by == MadeBy.AUTO and l.agent == Agent.EFFECTS and not l.locked and l.reason for l in papers)
    first = papers[0].settings
    assert first.lower <= 0.2 and 0.04 < first.y < 0.24
    pulls = [l for l in layers(plan, "zoom") if l.settings.style == "pull"]
    assert len(pulls) == 1 and span(pulls[0], order) == pytest.approx((0, PULL))
    for zoom in layers(plan, "zoom"):  # none where the paper hides it
        assert zoom in pulls or not any(a < span(zoom, order)[0] < b for a, b in places)
    sounds = [span(l, order)[0] for l in layers(plan, "sound")]
    assert all(any(abs(at - start) < 0.1 for at in sounds) for start, _ in places[1:])  # the first one is so soon after the zoom that they share it
    assert all(c - b > 1.2 or c == b for (_, b), (c, _) in zip(places, places[1:]))  # the plain video is seen in between
    strong = [w.text.strip(" .,") for l in layers(plan, "caption") for w in l.settings.words if w.strong]
    assert strong and all(l.settings.style == "small_words" for l in layers(plan, "caption")) and "Manila" in strong


def test_without_a_face_or_speech():
    plan, _, _ = reel(faces=False)
    assert layers(plan, "graphic") and all(l.settings.kind in ("list", "frame") for l in layers(plan, "graphic"))
    media = {"v": item(duration=20)}
    quiet = auto_edit(EditPlan(video=(Clip(media_id="v", start=0, end=20),)), media, {"v": Analysis(cuts=(), motion=(1.0,) * 80, faces=())}, Options(cut=False, graphics=True, genre=paper()), FITS)
    assert [(l.settings.kind, l.settings.texts) for l in layers(quiet, "graphic")] == [("frame", ())]  # only the end
    assert not layers(reel(graphics=False)[0], "graphic")


def test_auto_edit_makes_them_again_and_leaves_mine():
    plan, media, found = reel()
    first = layers(plan, "graphic")[0]
    mine = set_layers(plan, [first.id], {"texts": [{"text": "My own", "at": 1}]})
    again, _, _ = reel(plan=mine)
    papers = layers(again, "graphic")
    assert papers[0].settings.texts[0].text == "My own" and len(papers) == len(layers(plan, "graphic")) and len(pages_of(Arrangement(again))) == len(papers)
    other = with_genre(mine, media, found, next(g for g in all_genres() if g.id == "vlog"), None, FITS)
    assert [l.settings.texts[0].text for l in layers(other, "graphic")] == ["My own"] and not any(l.settings.style == "pull" for l in layers(other, "zoom"))
    held = plan.changed(tracks=Tracks(graphics=Track(locked=True)))
    assert layers(with_genre(held, media, found, paper(), None, FITS), "graphic") == layers(plan, "graphic")
    learned = from_plan(plan, paper(), TALL)
    assert learned.graphics.style == "paper" and learned.zooms.opening == pytest.approx(1.5) and from_plan(plan.changed(layers=()), paper(), TALL).graphics.style == "none"


def test_they_are_named_and_reviewed():
    plan, _, _ = reel()
    rows = [r for r in edit_rows(plan, {}) if r.kind == "graphic"]
    assert len(rows) == len(layers(plan, "graphic")) and rows[1].text == "“camera, light, microphone”, page with a list"
    stops = {i for ids in reviewable(plan) for i in ids}
    assert {l.id for l in layers(plan, "graphic")} <= stops
    says = [s.text for s in find_steps(EditPlan(video=plan.video), plan)]
    assert "Making a page with a list" in says and "Starting close to the face" in says and any(s.startswith("Writing “") for s in says)


def test_one_by_hand_fits_the_others():
    plan, media, found = reel()
    plan = set_layers(plan.changed(layers=tuple(l for l in plan.layers if l.type != "graphic")), [], {})
    made, new = one_more(plan, media, found, TALL, 1.0, 4.0, "behind")
    layer = made.layers[-1]
    assert layer.id == new and layer.made_by == MadeBy.MANUAL and layer.locked and len(layer.settings.texts) == 1
    red = set_layers(made, [new], {"color": "#FF0000", "font": "Arial"})
    second = one_more(red, media, found, TALL, 7.0, 4.0, "list", ["old market", "Manila", "not said"])[0].layers[-1]
    assert (second.settings.color, second.settings.font, second.settings.subtitles) == ("#FF0000", "Arial", False)
    at = [t.at for t in second.settings.texts]
    assert at == sorted(at) and len(set(at)) == 3 and [t.text for t in second.settings.texts] == ["old market", "Manila", "not said"]


# The subtitles


def test_important_words_have_their_own_color(app):
    clip = Clip(id="a", media_id="v", start=0, end=4)
    said = words("this is important")
    look = look_for("small_words", True)
    line = Caption(clip_id="a", start=0, end=1.4, settings=CaptionSettings(words=said, **look))
    plan = EditPlan(video=(clip,), layers=(line,))
    plan = set_strong(plan, [line.id], 2, True)
    now = shown_captions(Arrangement(plan))[0]
    assert now.strong == {2} and [w.strong for w in plan.layers[0].settings.words] == [False, False, True]
    text = write_ass([now], TALL.width, TALL.height, TALL.fps)
    assert "3BD9FF" in text.upper()  # libass writes blue first
    typed = set_text(plan, [line.id], "this was important")
    assert [w.text for l in typed.layers for w in l.settings.words if w.strong] == ["important"]


def test_a_list_has_no_subtitles_over_it():
    clip = Clip(id="a", media_id="v", start=0, end=10)
    line = Caption(clip_id="a", start=1, end=9, settings=CaptionSettings(words=words("one two three four five six seven eight", 1.0, 1.0)))
    plan = EditPlan(video=(clip,), layers=(line, graphic("a", 3, 2, "list", "A", "B", subtitles=False), graphic("a", 7, 1, "frame", "C")))
    order = Arrangement(plan)
    assert [(l.start, l.end) for l in on_picture(order)] == [(1, 3), (5, 9)] and [(l.start, l.end) for l in shown_captions(order)] == [(1, 9)]


def test_a_face_that_is_behind_paper_is_not_covered():
    face = (Face(x=0.3, y=0.7, w=0.2, h=0.2, sure=0.9),)
    found, media = {"v": Analysis(faces=(face,) * 60)}, {"v": item(duration=10)}
    clip = Clip(id="a", media_id="v", start=0, end=10)
    line = Caption(clip_id="a", start=1, end=9, settings=CaptionSettings(words=words("one two", 1.0, 4.0), y=0.8))
    plan = EditPlan(video=(clip,), layers=(line,))
    assert over_faces(plan, media, found, WIDE)
    assert not over_faces(plan.changed(layers=(line, graphic("a", 0, 10, "list", "A", "B"))), media, found, WIDE)
    assert seen_on(settings("frame"), 0, 0) == (0.10, 0.215) and seen_on(settings("behind", "A", lower=0.1), 0.5, 0.5) == (0.5, 0.6)
    there, top = person_in(plan, Arrangement(plan), media, found, WIDE, 0, 5)
    assert there and top == pytest.approx(0.7 - 0.4 * 0.2)


# The pictures


def test_a_pull_starts_close_and_ends_where_it_was():
    zoom = Zoom(start=0, end=1, settings={"style": "pull", "strength": 1.5})
    levels = [zoom_level(zoom, share) for share in (0, 0.25, 0.5, 1)]
    assert levels[0] == pytest.approx(1.5) and levels[-1] == pytest.approx(1) and levels == sorted(levels, reverse=True)


def test_the_paper_covers_everything_but_the_person(app):
    high, wide = TALL.height, TALL.width
    picture = np.full((high, wide, 4), (200, 0, 200, 255), np.uint8)  # a color that paper never has
    person = np.zeros((high, wide), np.uint8)
    person[250:, 120:240] = 255
    now = Moment(settings("behind", "Hello"), 2.5, 2.0, True, True)
    out = Stage().show([picture], now, TALL, person)[0].astype(int)
    pink = (out[..., 0] > 150) & (out[..., 1] < 60) & (out[..., 2] > 150)
    assert pink[300:500, 130:230].mean() > 0.95 and pink[person == 0].mean() < 0.01
    page = Stage().show([picture], Moment(settings("list", "One", "Two"), 2.5, 2.0, True, True), TALL)[0].astype(int)
    assert not ((page[..., 0] > 150) & (page[..., 1] < 60) & (page[..., 2] > 150)).any()
    early, late = (Stage().show([picture], Moment(settings("list", "One", "Two"), at, 2.0, False, True), TALL)[0] for at in (0.2, 1.4))
    assert np.abs(early.astype(int) - late).max() > 100  # the lines come in


def test_the_same_seed_gives_the_same_paper():
    assert pieces_of(settings("behind", "A", seed=4), 1080, 1920) == pieces_of(settings("behind", "A", seed=4), 1080, 1920)
    assert pieces_of(settings("behind", "A", seed=4), 1080, 1920) != pieces_of(settings("behind", "A", seed=5), 1080, 1920)


def test_the_person_is_cut_out():
    picture = cv2.cvtColor(photo(), cv2.COLOR_RGB2BGRA)
    mask = Scissors().cut([picture], 0, 0)
    assert mask.shape == picture.shape[:2] or mask.dtype == np.uint8
    mask = cv2.resize(mask, (100, 100))
    assert mask[45:60, 45:55].mean() > 230 and mask[:15, :8].mean() < 60 and PHOTO.exists()


@pytest.fixture(scope="module")
def portrait(tmp_path_factory, clips):
    """A real face that stands before a grey wall for three seconds."""
    from forgecut.core.ffmpeg import run_tool

    folder = tmp_path_factory.mktemp("portrait")
    run_tool("ffmpeg", ["-v", "error", "-y", "-loop", "1", "-t", "3", "-i", PHOTO, "-vf", "scale=360:640:force_original_aspect_ratio=increase,crop=360:640,fps=30", "-c:v", "libx264", "-qp", "8", "-pix_fmt", "yuv420p", folder / "face.mp4"])
    return folder / "face.mp4"


@pytest.mark.parametrize("kind", KINDS)
def test_the_export_looks_like_the_preview(app, portrait, tmp_path, kind):
    source = probe(portrait)
    clip = Clip(id="a", media_id=source.id, start=0, end=2)
    plan = EditPlan(video=(clip,), layers=(graphic("a", 0.2, 1.6, kind, "Hello", "You", y=0.12),))
    frames = [2, 12, 20, 40, 58]
    made = frames_in(make(plan, [source], tmp_path / "x", TALL), TALL.width, TALL.height)
    assert len(made) == 60
    preview = shown(plan, [source], frames, TALL)
    for frame, picture in zip(frames, preview):
        grey = cv2.cvtColor(picture[..., :3], cv2.COLOR_BGR2GRAY).astype(float) * 219 / 255 + 16
        gap = np.abs(cv2.blur(grey, (5, 5)) - cv2.blur(made[frame].astype(float), (5, 5)))
        assert gap.mean() < 3.5, (kind, frame, gap.mean())
    plain_one = shown(plan.changed(layers=()), [source], [40], TALL)[0]
    assert np.abs(preview[3].astype(int) - plain_one).mean() > 8


def test_a_small_preview_has_the_same_places(app):
    big, small = (Stage().show([np.zeros((h, w, 4), np.uint8)], Moment(settings("list", "One", "Two"), 2, 2, True, True), TALL)[0] for w, h in ((720, 1280), (180, 320)))
    assert np.abs(cv2.resize(big, (180, 320), interpolation=cv2.INTER_AREA).astype(int) - small).mean() < 6
