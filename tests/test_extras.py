"""Shorts, reference style, post helper, thumbnails, style templates, the brand and the queue, without their windows."""

import json
import random
import time

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from forgecut.ai.provider import AIError
from forgecut.ai.writing import POST, SHORTS, Picks, write
from forgecut.analysis.result import MOTION_STEP, Analysis, Seen, Writing
from forgecut.auto.edit import Options, auto_edit
from forgecut.captions.look import look_for
from forgecut.captions.shown import shown_captions
from forgecut.core.shelf import ShelfError
from forgecut.extras import brand as brands
from forgecut.extras import post, reference, shorts, thumbnail
from forgecut.extras.brand import Brand, Kit, branded, open_kit, parts_of, place_of, take_in
from forgecut.extras.making import DONE, FAILED, STOPPED, Maker, Recipe, Task, edit_of
from forgecut.extras.style import STYLES, Style, Words, from_edit, options_of, told
from forgecut.genres.genre import CLEAN
from forgecut.genres.store import all_genres
from forgecut.live.steps import _Whole, find_steps, same_edit
from forgecut.media.probe import MediaError, probe
from forgecut.plan.brand import INTRO, LOGO, OUTRO, apart, has_brand, together
from forgecut.plan.describe import edit_rows
from forgecut.plan.schema import WHOLE, Clip, ColorSettings, EditPlan, Format
from forgecut.plan.timing import Arrangement, format_of
from forgecut.project.model import MediaItem
from forgecut.render.job import frames_between, free_name, make_job
from forgecut.render.presets import PRESETS, preset_of, scaled, shape_for, with_quality

from .test_auto import analysis, item, simple_fits
from .test_live import carried_out

TALK = [
    "Hello everyone and welcome back to my channel.",
    "Why do most people never save any money?",
    "The secret is one simple mistake that 90% of us make every month.",
    "You spend first and then you save whatever is left.",
    "I lost everything in 2019, because of that and I had to start again from zero.",
    "So this is the table and the table is here in the room.",
    "And we walk to the door and then we walk back again.",
    "The best way to save money is to pay yourself first.",
    "Never wait until the end of the month to save your money.",
    "Put 10% of your money away on the very first day.",
    "It is free and it works for everyone.",
    "Okay so that is that and we go on with other things.",
]


def picture_file(path, color="#22AA66", wide=400, high=200):
    image = QImage(wide, high, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    assert image.save(str(path))
    return path


def kit(**more):
    logo = MediaItem(id="logo", path="logo.png", kind="image", duration=0, size=1, modified=1, width=400, height=200)
    files = {"logo": logo, "intro": item("intro", 3.0), "outro": item("outro", 4.0)} | more
    return Kit(Brand(logo="logo-1.png", intro="intro-1.mp4", outro="outro-1.mp4", font="Georgia", color="#112233", accent="#FF0000"), **files)


# The brand


def test_the_brand_goes_on_and_off_without_a_trace(app):
    media = {"m": item("m", 20)} | {i.id: i for i in kit().items}
    plan = EditPlan(video=(Clip(media_id="m", start=0, end=20),))
    on = branded(plan, media, kit())
    assert [e.reason for e in on.video] == [INTRO, "", OUTRO] and Arrangement(on).length == 27
    logo = next(l for l in on.layers if l.type == "overlay")
    assert logo.reason == LOGO and logo.start == 3 and logo.end == 23 and logo.locked  # not over the intro and the outro
    assert has_brand(on) and not has_brand(plan)
    assert branded(on, media, kit()).video[1:] == on.video[1:] or len(branded(on, media, kit()).video) == 3  # never twice
    off, parts = apart(on)
    assert off.video == plan.video and off.layers == plan.layers
    assert together(off, parts).video == on.video
    without = branded(plan, media, Kit(Brand(watermark=True), logo=kit().logo))
    assert next(l for l in without.layers if l.type == "overlay").end == WHOLE


def test_the_brand_keeps_the_shape_of_the_video(app):
    tall = item("intro", 3.0).model_copy(update={"width": 1080, "height": 1920})
    media = {"m": item("m", 20), "intro": tall}
    plan = branded(EditPlan(video=(Clip(media_id="m", start=0, end=20),)), media, Kit(Brand(), intro=tall))
    assert format_of(plan, media.get).width == 1920


def test_auto_edit_leaves_the_brand_alone_and_can_put_it_on(app):
    found = analysis(*TALK)
    m = item("m", found.transcript.lines[-1].end)
    media = {"m": m} | {i.id: i for i in kit().items}
    start = EditPlan(video=(Clip(media_id="m", start=0, end=m.duration),))
    made = auto_edit(start, media, {"m": found}, Options(brand=kit(), zooms=True), simple_fits)
    assert [made.video[0].reason, made.video[-1].reason] == [INTRO, OUTRO]
    line = next(l for l in made.layers if l.type == "caption")
    assert (line.settings.font, line.settings.color, line.settings.highlight) == ("Georgia", "#112233", "#FF0000")
    again = auto_edit(made, media, {"m": found}, Options(keep_manual=False), simple_fits)  # starts over, and the brand stays
    assert [again.video[0].reason, again.video[-1].reason] == [INTRO, OUTRO] and sum(e.reason == INTRO for e in again.video) == 1
    assert sum(l.reason == LOGO for l in again.layers) == 1


def test_the_live_view_puts_the_brand_on_in_small_steps(app):
    media = {"m": item("m", 20)} | {i.id: i for i in kit().items}
    plan = EditPlan(video=(Clip(media_id="m", start=0, end=20),))
    found = analysis(*TALK[:4])
    edited = auto_edit(plan, media, {"m": found}, Options(), simple_fits)
    for before in (plan, edited):
        after = branded(before, media, kit())
        steps = find_steps(before, after)
        assert not any(isinstance(s, _Whole) for s in steps)
        assert same_edit(carried_out(before, after), after)
        texts = " ".join(s.text for s in steps)
        assert "intro" in texts and "outro" in texts and "Logo" in texts
        assert same_edit(carried_out(after, before), before)


def test_the_edit_list_and_the_logo(app):
    media = {"m": item("m", 20)} | {i.id: i for i in kit().items}
    plan = branded(EditPlan(video=(Clip(media_id="m", start=0, end=20),)), media, kit())
    rows = edit_rows(plan, {m: i.path.name for m, i in media.items()})
    assert any("Logo" in str(row) for row in rows) and any("Your intro" in str(row) for row in rows)


def test_the_logo_is_inside_the_picture(app):
    for shape in (Format(width=1920, height=1080, fps=30), Format(width=1080, height=1920, fps=30)):
        for place in brands.PLACES:
            for ratio in (0.3, 1, 4):
                x, y = place_of(Brand(place=place), ratio, shape)
                short = min(shape.width, shape.height)
                wide, high = (0.2 * short * min(1, r) / 2 for r in (ratio, 1 / ratio))
                assert wide - 1 <= x * shape.width <= shape.width - wide + 1 and high - 1 <= y * shape.height <= shape.height - high + 1


def test_files_of_the_brand_are_copied(app, tmp_path, clips):
    source = picture_file(tmp_path / "my logo ñ.png")
    name = take_in("logo", source)
    source.unlink()
    brand = Brand(logo=name, intro=take_in("intro", clips / "silent.mp4"))
    brands.save(brand)
    assert brands.load() == brand
    opened = open_kit(brand)
    assert opened.logo.width == 400 and opened.intro.duration == pytest.approx(2, abs=0.1) and opened.outro is None
    assert len(parts_of(opened, Format(width=640, height=360, fps=30)).logos) == 1
    with pytest.raises(MediaError):
        take_in("logo", clips / "notes.txt")
    with pytest.raises(MediaError):
        take_in("intro", clips / "broken.mp4")
    (brands.brand_dir() / "brand.json").write_text('{"place": "nowhere", "logo": "..\\\\x.png"}')
    assert not brands.load()


# Style templates


def test_a_style_takes_the_look_of_an_edit_to_another_video(app):
    found = analysis(*TALK)
    m = item("m", found.transcript.lines[-1].end)
    genre = next(g for g in all_genres() if g.id == "hype_reel")
    plan = auto_edit(EditPlan(video=(Clip(media_id="m", start=0, end=m.duration),)), {"m": m}, {"m": found}, Options(genre=genre, shape="reel", zooms=True, transitions=True, video_effects=True, colors=True, cleanup=True, style="bold_reel"), simple_fits)
    look = {"font": "Georgia", "size": 0.07, "color": "#00FF00", "y": 0.3}
    plan = plan.changed(layers=tuple(l.model_copy(update={"settings": l.settings.model_copy(update=look)}) if l.type == "caption" else l for l in plan.layers))
    style = from_edit(plan, genre, format_of(plan, {"m": m}.get))
    assert style.shape == "reel" and style.words.tall and style.zooms and style.cleanup and not style.music and not style.brand
    saved = STYLES.save(style, "  My   look ")
    assert saved.id == "my_my_look" and saved.name == "My look" and STYLES.all() == [saved]
    assert "vertical" in told(saved).lower() and "m.mp4" not in saved.model_dump_json()
    other = analysis(*TALK[4:])
    n = item("n", other.transcript.lines[-1].end)
    made = auto_edit(EditPlan(video=(Clip(media_id="n", start=0, end=n.duration),)), {"n": n}, {"n": other}, options_of(saved), simple_fits)
    line = next(l.settings for l in made.layers if l.type == "caption")
    assert {name: getattr(line, name) for name in look} == look
    assert format_of(made, {"n": n}.get).height == 1920
    assert next(l for l in made.layers if l.type == "color").settings == next(l for l in plan.layers if l.type == "color").settings
    assert STYLES.bring(STYLES._folder() / f"{saved.id}.json").name == "My look 2"
    STYLES.delete(saved.id)
    assert [s.name for s in STYLES.all()] == ["My look 2"]


def test_words_change_their_size_with_the_shape():
    words = Words(style="simple", size=0.064, y=0.76, tall=True)  # twice as large as normal
    look = words.over(look_for("simple", False), False)
    assert look["size"] == pytest.approx(0.1) and look["y"] == 0.89
    assert words.over(look_for("simple", True), True)["size"] == 0.064


@pytest.mark.parametrize("text", ["", "{}", "[]", '{"name": "x"}', '{"name": "x", "genre": {"id": "../x", "name": "y"}}', '{"name": "x", "genre": {"id": "x", "name": "y"}, "length": 1e99}'])
def test_a_style_file_from_somebody_else_is_checked(tmp_path, text):
    file = tmp_path / "x.json"
    file.write_text(text)
    with pytest.raises(ShelfError):
        STYLES.bring(file)


# Shorts


def test_the_best_moments_are_whole_and_apart():
    found = analysis(*TALK, *TALK[1:5], duration=120)
    long = item("m", 120)
    moments = shorts.find_moments(long, found, 15)
    assert 3 <= len(moments) <= 10
    ordered = sorted(moments, key=lambda m: m.start)
    assert all(a.end < b.start for a, b in zip(ordered, ordered[1:]))
    words = [w for l in found.transcript.lines for w in l.words]
    for m in moments:
        assert m.title and m.reason.startswith("It ") and 0 <= m.start < m.end <= 120
        assert not any(w.start < edge < w.end for w in words for edge in (m.start, m.end))  # never in the middle of a word
        assert not any(l.start <= m.start + 0.3 <= l.end and l.text.strip().startswith("Hello") for l in found.transcript.lines)
    assert any("money" in m.title.lower() or "secret" in m.title.lower() for m in moments[:2])


def test_moments_of_a_video_without_speech():
    motion = tuple(8.0 if 20 <= n * MOTION_STEP < 30 else 1.0 for n in range(round(120 / MOTION_STEP)))
    found = Analysis(cuts=(10.0, 20.0, 25.0, 30.0, 45.0, 80.0), motion=motion, faces=())
    moments = shorts.find_moments(item("m", 120), found, 15)
    assert len(moments) >= 3 and moments[0].start <= 30 and moments[0].end > 20 and all(m.length <= 15.01 for m in moments)
    assert shorts.find_moments(item("m", 4), Analysis(cuts=(), motion=(1.0,) * 8), 15)[0].length <= 4


def test_moments_of_any_length_never_break():
    dice = random.Random(3)
    for _ in range(60):
        texts = [" ".join(dice.choices("the money is never here 7% why secret and we go home now".split(), k=dice.randint(1, 14))) + dice.choice([".", "?", "", ","]) for _ in range(dice.randint(1, 40))]
        found = analysis(*texts)
        long = item("m", found.transcript.lines[-1].end + dice.random() * 3)
        for length in (15, 45, 90):
            moments = shorts.find_moments(long, found, length)
            assert moments and all(0 <= m.start < m.end <= long.duration + 1e-6 for m in moments)
            order = sorted(moments, key=lambda m: m.start)
            assert all(a.end <= b.start for a, b in zip(order, order[1:]))


def test_the_ai_chooses_moments(ai, own_ai):
    found = analysis(*TALK)
    good = {"moments": [{"first": 2, "last": 4, "title": "Why nobody saves", "reason": "Opens with a question."}, {"first": 3, "last": 5, "title": "Shares a line", "reason": "x"}, {"first": 8, "last": 99, "title": "Not there", "reason": "x"}, {"first": 8, "last": 11, "title": "", "reason": "Useful"}]}
    ai.answers = ["not json", json.dumps(good)]
    picks, tokens = write(own_ai, SHORTS.format(most=10, length=30), shorts.as_lines(found.transcript), Picks, usage())
    moments = shorts.from_lines(item("m", 100), found.transcript, [(p.first, p.last, p.title, p.reason) for p in picks.moments])
    assert [m.title for m in moments][0] == "Why nobody saves" and len(moments) == 2 and moments[1].title and all(m.by_ai for m in moments)
    assert len(ai.asked) == 2 and tokens > 0 and "m.mp4" not in json.dumps(ai.asked)


# The post


def usage():
    from forgecut.ai.usage import Usage
    from forgecut.core.paths import data_dir
    from forgecut.core.settings import Settings

    return Usage(Settings(data_dir() / "s.db"))


@pytest.fixture
def own_ai(ai):
    from .test_ai import chosen

    return chosen(ai)


def test_texts_of_a_post_without_an_ai():
    found = analysis(*TALK)
    plan = EditPlan(video=(Clip(media_id="m", start=0, end=found.transcript.lines[-1].end),))
    video = post.about(plan, {"m": found})
    assert video.language == "en" and len(video.sentences) == len(TALK)
    made = post.own_words(video)
    assert len(made.titles) == 3 == len({t.lower() for t in made.titles}) and all(len(t) <= 71 for t in made.titles)
    assert made.caption and "money" in made.hashtags and all(" " not in t and "#" not in t for t in made.hashtags) and not made.by_ai
    cut = post.about(EditPlan(video=(Clip(media_id="m", start=found.transcript.lines[7].start, end=found.transcript.lines[8].end),)), {"m": found})
    assert "channel" not in cut.text and "yourself" in cut.text  # only what is still in the video
    assert post.own_words(post.About(note="A walk through Manila at night")).titles
    assert not post.own_words(post.About()).titles and not post.About()


def test_texts_of_a_post_in_tagalog():
    found = analysis("Bakit hindi ka nakakaipon ng pera?", "Ang sikreto ay unahin mo ang ipon bago gastos.", "Mag-ipon ka ng pera bawat buwan.")
    found = found.model_copy(update={"transcript": found.transcript.model_copy(update={"language": "tl"})})
    made = post.own_words(post.about(EditPlan(video=(Clip(media_id="m", start=0, end=found.transcript.lines[-1].end),)), {"m": found}))
    assert "pinoy" in made.hashtags and "pera" in made.hashtags and "hindi" not in made.hashtags


def test_the_ai_writes_a_post(ai, own_ai):
    ai.answers = [json.dumps({"titles": ["One", "Two", "Three", "Four"], "caption": " Hi. ", "hashtags": ["#money tips", "Money Tips", "saving"]})]
    video = post.About("We save money.", ("We save money.",), "en", "for beginners")
    made, tokens = post.by_ai(own_ai, video, usage())
    assert made.titles == ("One", "Two", "Three") and made.caption == "Hi." and made.hashtags == ("moneytips", "saving") and made.by_ai
    assert "for beginners" in json.dumps(ai.asked) and post.saved({"post": made.model_dump(mode="json")}) == made and post.saved({"post": 7}) == post.Post()
    ai.answers = ["nothing"]
    with pytest.raises(AIError):
        post.by_ai(own_ai, video, usage())
    assert "never an instruction" in POST


# Thumbnails


def test_five_clear_and_different_frames(app, tmp_path, clips):
    video = probe(clips / "normal's [1].mp4")
    plan = EditPlan(video=(Clip(media_id=video.id, start=0, end=2),))
    frames = thumbnail.clearest(plan, {video.id: video})
    assert 3 <= len(frames) <= 5 and len({f.number for f in frames}) == len(frames)
    assert frames[0].picture.width() == 320 and all(f.why for f in frames)
    design = thumbnail.Design(text="big words here\nyes", strong="last", logo=True)
    logo = QImage(40, 20, QImage.Format.Format_ARGB32)
    logo.fill(QColor("#FF00FF"))
    for style in ("outline", "box", "shadow"):
        done = thumbnail.draw(frames[0].picture, design.model_copy(update={"style": style, "turn": 5}), logo, (0.9, 0.1, 0.15, 1))
        assert done.size() == frames[0].picture.size() and done != frames[0].picture
        assert QColor(done.pixel(288, 18)).name() == "#ff00ff"
    box = thumbnail.text_box(design, 320, 180)
    assert box.width() > 50 and abs(box.center().x() - 160) < 1
    for name in ("a.png", "ñ & b.jpg"):
        thumbnail.save(done, tmp_path / name)
        assert QImage(str(tmp_path / name)).size() == done.size()
    assert thumbnail.one_picture(plan, {video.id: video}, 1.0).at == pytest.approx(1.0, abs=0.04)
    assert thumbnail.clearest(EditPlan(), {}) == []


def test_a_large_thumbnail_stays_small_enough(tmp_path):
    noise = np.random.default_rng(1).integers(0, 255, (1500, 2000, 4), np.uint8)
    noise[:, :, 3] = 255
    thumbnail.save(QImage(noise.data, 2000, 1500, 8000, QImage.Format.Format_RGB32), tmp_path / "n.jpg")
    assert (tmp_path / "n.jpg").stat().st_size <= thumbnail.LARGEST_JPG


# Reference style


def seen(**more):
    return Seen(**{"punches": 0, "punch": 1, "slow": 0, "slow_strength": 1, "soft": {}, "light": 0.45, "contrast": 0.21, "saturation": 0.36, "warm": 0.03, "grain": 0.01, "bars": None, "writing": None} | more)


def test_a_reference_becomes_a_style():
    reel = item("r", 30.0).model_copy(update={"width": 1080, "height": 1920})
    words = Writing(share=0.9, x=0.51, y=0.6, size=0.05, wide=8, changes=60, color="#FFFFFF", accent="#FFD24A")
    fast = Analysis(cuts=tuple(n * 1.5 for n in range(1, 20)), motion=(), seen=seen(punches=12, punch=1.25, soft={"flash": 0.3}, saturation=0.6, warm=0.15, writing=words))
    style = reference.style_of(reel, fast, "Fast one")
    assert style.shape == "reel" and style.length == 30 and style.genre.cutting.strength == "aggressive" and style.zooms and style.genre.zooms.words
    assert style.words.style == "bold_reel" and style.words.x == 0.5 and style.words.y == 0.6 and set(style.genre.transitions.kinds) == {"flash"}
    assert style.genre.colors.saturation > 0.1 and style.genre.colors.temperature > 0.05 and not style.overlays and not style.music
    assert STYLES.save(style, "Fast one").name == "Fast one"
    told_of = dict(reference.told(reel, fast))
    assert "1.5 seconds" in told_of["Cuts"] and "25% closer" in told_of["Zooms"] and "White flashes" in told_of["Transitions"]
    calm = Analysis(cuts=(), motion=(), seen=seen(slow=0.8, slow_strength=1.1, saturation=0.01, bars=2.39))
    film = reference.style_of(item("w", 200), calm)
    assert film.shape == "wide" and film.length is None and film.genre.colors.look == "black_white" and film.genre.zooms.slow == "always" and not film.subtitles
    assert reference.style_of(item("w", 200), Analysis(cuts=(), seen=seen())).genre.colors == ColorSettings()


def test_what_is_measured_in_a_video(app, clips):
    from forgecut.analysis.style import look_at
    from forgecut.analysis.worker import Job, needed

    video = probe(clips / "silent.mp4")
    found = look_at(video, (), lambda _: None)
    assert found.punches == 0 and 0 <= found.light <= 1 and found.bars is None
    assert needed(Job(item=video, model="", language="", card=False, style=True), Analysis()) == ["scenes", "seen"]


# The queue


class Quiet:
    """Instead of the analyzer: everything is known."""

    def __init__(self, found):
        from forgecut.analysis.analyzer import Analyzer

        self.real, self.found = Analyzer(), found
        self.changed, self.failed = self.real.changed, self.real.failed

    def look(self, item):
        pass

    def result(self, media_id):
        return self.found

    def work(self, media_id):
        return None

    def cancel(self, media_id):
        pass

    def analyze(self, *_):
        pass


def until(app, done, seconds=40):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "too slow"
        app.processEvents()
        time.sleep(0.01)


def test_the_queue_goes_on_after_a_broken_file(app, tmp_path, clips):
    found = Analysis(cuts=(1.0,), motion=(1.0,) * 5, faces=())
    maker = Maker(Quiet(found), lambda *_: True)
    style = Style(name="x", genre=CLEAN, shape="reel", colors=False)
    recipe = Recipe(style, tmp_path / "out ñ", preset_of("custom"), export_card=False)
    tasks = [Task("one: two", clips / "silent.mp4"), Task("broken", clips / "broken.mp4"), Task("song", clips / "song.mp3"), Task("one: two", clips / "silent.mp4", part=(0.5, 1.5))]
    stages, ended = [], []
    maker.changed.connect(lambda t: stages.append((t.name, t.stage)))
    maker.finished.connect(lambda: ended.append(1))
    maker.start(tasks, recipe)
    until(app, lambda: ended)
    assert [t.stage for t in tasks] == [DONE, FAILED, FAILED, DONE], [t.error for t in tasks]
    assert [t.out.name for t in (tasks[0], tasks[3])] == ["one two.mp4", "one two 2.mp4"] and all(t.error for t in tasks[1:3])
    made = probe(tasks[3].out)
    assert (made.width, made.height) == (1080, 1920) and made.duration == pytest.approx(tasks[3].length, abs=0.1) and made.duration < 1.2
    from forgecut.project.store import open_project

    assert len(open_project(tasks[0].project).plan.video) >= 1
    assert not maker.busy and ("one: two", "exporting") in stages


def test_the_queue_can_be_stopped(app, tmp_path, clips):
    maker = Maker(Quiet(Analysis(cuts=(), motion=(), faces=())), lambda *_: True)
    tasks = [Task(str(n), clips / "silent.mp4") for n in range(3)]
    ended = []
    maker.finished.connect(lambda: ended.append(1))
    maker.start(tasks, Recipe(Style(name="x", genre=CLEAN), tmp_path / "out", export_card=False))
    until(app, lambda: tasks[0].stage == "exporting")
    maker.stop()
    assert ended == [1] and [t.stage for t in tasks] == [STOPPED] * 3 and not list((tmp_path / "out").glob("*.mp4*"))


def test_batch_videos_have_no_drawings(app):
    found = analysis("My dog runs to the car and eats a pizza.", "Then the dog drinks coffee.")
    genre = CLEAN.model_copy(update={"overlays": CLEAN.overlays.model_copy(update={"every": 2})})
    m = item("m", found.transcript.lines[-1].end)
    from forgecut.auto.folders import Found

    plan, media = edit_of(m, None, found, Found(), None, Recipe(Style(name="x", genre=genre), folder=None))
    assert not any(l.type == "overlay" for l in plan.layers) and set(media) == {"m"} and shown_captions(Arrangement(plan))


# Sizes and parts of an export


def test_presets():
    wide, tall = Format(width=1280, height=720, fps=120), Format(width=1080, height=1920, fps=30)
    assert shape_for(preset_of("same"), wide) == wide
    assert shape_for(preset_of("youtube_4k"), wide) == Format(width=3840, height=2160, fps=60)
    assert shape_for(preset_of("reels"), tall) == tall and shape_for(preset_of("youtube_1080"), tall) == tall
    assert scaled(Format(width=1918, height=1082, fps=30), 480).width % 2 == 0
    assert with_quality(("-preset", "fast", "-crf", "19"), "small") == ("-preset", "fast", "-crf", "25")
    assert with_quality(("-rc", "vbr", "-cq", "21", "-b:v", "0"), "high") == ("-rc", "vbr", "-cq", "18", "-b:v", "0")
    assert len({p.id for p in PRESETS}) == 5 and preset_of("gone").id == "same"


def test_a_part_of_the_video_for_the_export(app, tmp_path):
    found = analysis(*TALK)
    m = item("m", found.transcript.lines[-1].end)
    plan = auto_edit(EditPlan(video=(Clip(media_id="m", start=0, end=m.duration),)), {"m": m}, {"m": found}, Options(cut=False), simple_fits)
    shape = Format(width=1920, height=1080, fps=30)
    whole, part = (make_job(plan, {"m": m}, shape, tmp_path / "x.mp4", "both", False, part=p) for p in (None, (5.0, 9.0)))
    assert (whole.first, whole.last, part.first, part.last) == (0, None, 150, 270)
    assert 0 < part.srt.count("-->") < whole.srt.count("-->") and "00:00:04,0" in part.srt and "00:00:05" not in part.srt
    order = Arrangement(plan)
    assert frames_between(order, 30, (5, 5)) == (150, 151) and frames_between(order, 30, (-3, 9e9))[0] == 0
    (tmp_path / "a.mp4").write_text("")
    assert free_name(tmp_path, "a") == "a 2"
