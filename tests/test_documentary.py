"""The documentary: the map data, what a sentence gives away, the scenes, the voice, the sounds, and the layers."""

import json
import subprocess
import sys
from dataclasses import replace
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import pytest

from forgecut.analysis import result
from forgecut.analysis.result import READ, Analysis, Line, Transcript, Word
from forgecut.auto.graphics import Said
from forgecut.captions.layout import fits
from forgecut.captions.shown import on_picture
from forgecut.core.ffmpeg import run_tool
from forgecut.core.paths import app_dir, narration_dir
from forgecut.documentary import REASON, make, sounds, speak, voice
from forgecut.documentary.director import KINDS, LOOKS, Design, main_text, parts_of, replaced, sounds_of
from forgecut.documentary.facts import facts_of, strong_words
from forgecut.documentary.make import MOST, SHAPES, Wishes
from forgecut.fx.kinds import KINDS as EFFECTS, defaults
from forgecut.media.probe import probe
from forgecut.plan.schema import EffectSettings
from forgecut.plan.timing import Arrangement, span
from forgecut.world import atlas

TEXT = """How the sea made the Philippines

In 1521, Ferdinand Magellan reached the islands we now call the Philippines. Chinese merchants sold tea, silk and pottery here.
From 1565 on, large ships sailed from Manila to Acapulco. Why did they come here?

Today more than 115 million people live on over 7,600 islands, and about 12% of them live in Metro Manila.
In 1980 there were 48 million people, in 2000 there were 78 million, and in 2020 there were 110 million.
Maria Santos, a historian, said "We were always connected by the sea." The sea still decides how people live."""


def facts(text):
    return facts_of(tuple(Said(f" {w}", n * 0.4, n * 0.4 + 0.35, False) for n, w in enumerate(text.split())))


def spoken(text=TEXT, speed=1.0):
    """A file that the narrator made without a voice: only the time that the words take."""
    file = speak.speak(speak.SpeakJob(text=text, voice="silent", speed=speed), lambda part: None)
    item = probe(file)
    return item, {item.id: result.load(result.file_key(file))}


def ground(text=TEXT, shape="9:16", captions=True):
    item, found = spoken(text)
    return item, make.ground_of_file(item, found, shape, captions, fits)


# The map


def test_places_are_found_by_their_names():
    here = atlas.find("Philippines")
    assert here.is_area and here.land == "PHL" and here.box[0] < 122 < here.box[2] and here.box[1] < 12 < here.box[3]
    assert atlas.find("cebu") and atlas.find("São Paulo").name == atlas.find("Sao Paulo").name
    assert atlas.find("U.S.").name == "United States" and atlas.find("nowhere at all") is None and atlas.find("") is None
    assert 3500 < atlas.far_between(atlas.find("London"), atlas.find("New York")) * (1 if atlas.far_between(atlas.find("London"), atlas.find("New York")) > 1000 else 1000) < 8000


def test_the_height_of_a_map_and_back():
    for lat in (-60, -10, 0, 14.6, 71):
        assert atlas.down(atlas.up(lat)) == pytest.approx(lat, abs=0.001)


# What a sentence gives away


@pytest.mark.parametrize("text, places, route", [
    ("From Manila to Cebu it is only 570 kilometers.", ["Manila", "Cebu"], ("Manila", "Cebu")),
    ("Paris Hilton went to Paris in May.", ["Paris"], None),
    ("George Washington never saw Georgia.", [], None),
    ("He wanted a nice reading room.", [], None),
    ("Spanish ships carried silver from Mexico to Manila.", ["Spain", "Mexico", "Manila"], ("Mexico", "Manila")),
    ("Noong 1898, idineklara ang kalayaan sa Kawit, Cavite.", ["Cavite"], None),
])  # fmt: skip
def test_places_in_a_sentence(text, places, route):
    f = facts(text)
    assert [h.place.name for h in f.places] == places
    assert (f.route and (f.route[0].name, f.route[1].name)) == route


@pytest.mark.parametrize("text, figures", [
    ("The U.S. paid $20 million for it in 1898.", [("$20 million", "$")]),
    ("More than 115 million people live on over 7,600 islands.", [("115 million", ""), ("7,600", "")]),
    ("One in four families has no car.", [("1 in 4", "share")]),
    ("About 12% of them live in Metro Manila.", [("12%", "%")]),
    ("Sa Mindanao, may 26 milyon na tao.", [("26 milyon", "")]),
    ("Half of the workers left in the 1990s.", [("50%", "%")]),
])  # fmt: skip
def test_numbers_in_a_sentence(text, figures):
    assert [(f.shown, f.unit) for f in facts(text).figures] == figures


def test_years_people_quotes_and_pairs():
    assert [y.date for y in facts("José Rizal was born in Calamba, Laguna, on June 19, 1861.").years] == ["June 19, 1861"]
    assert [p for p, _ in facts("José Rizal was born in 1861.").people] == ["José Rizal"]
    f = facts('Dr. Cruz said, "We were always connected by the sea."')
    assert f.quote == ("We were always connected by the sea.", "Dr. Cruz")
    f = facts("In 1980 there were 48 million people, in 2000 there were 78 million, and in 2020 there were 110 million.")
    assert [(name, x.shown) for name, x in f.pairs] == [("1980", "48 million"), ("2000", "78 million"), ("2020", "110 million")]
    assert facts("Why is rice so expensive?").asks and facts("Why is rice so expensive?").things
    assert strong_words(()) == set() or not strong_words(())


@pytest.mark.parametrize("text", ["", "a", "...", "1", "$", "%", "- - -", '"', '"" said', "in in in to to", "1521 1521 1521", "from to", "and, and, and", "ñ é 中文 العربية", "9" * 60, "1/0 0% 100000000000000000000%"])
def test_odd_sentences_are_no_problem(text):
    f = facts(text)
    assert isinstance(f.places, tuple) and isinstance(f.figures, tuple)


# How a text is read


def test_a_text_becomes_sentences():
    assert voice.sentences("Dr. Cruz lives in the U.S. now. He is 40! Really?") == ["Dr. Cruz lives in the U.S. now.", "He is 40!", "Really?"]
    assert voice.sentences("- A point") == ["A point"] and voice.sentences("...") == []
    assert voice.paragraphs("A title\n\nOne. Two.\nThree\n\n\n ") == [["A title"], ["One.", "Two.", "Three"]]


@pytest.mark.parametrize("text, read", [
    ("In 1521", "In fifteen twenty one"), ("in 2007,", "in two thousand seven"), ("in 1905.", "in nineteen oh five"), ("in 2020", "in twenty twenty"), ("the 1990s", "the nineteen nineties"),
    ("paid $20 million", "paid 20 million dollars"), ("costs $1", "costs 1 dollar"), ("₱4.50 each", "4 pesos 50 each"), ("12% of them", "12 percent of them"), ("570 km away", "570 kilometers away"),
    ("1914-1918", "nineteen fourteen to nineteen eighteen"), ("Dr. Cruz & Co", "Doctor Cruz and Co"), ("$5M", "5 million dollars"),
])  # fmt: skip
def test_numbers_are_read_aloud(text, read):
    got = voice.as_read(text.split())
    assert len(got) == len(text.split()) and " ".join(got) == read


def test_the_words_of_the_narrator_are_known(monkeypatch):
    done = []
    job = speak.SpeakJob(text=TEXT, voice="silent")
    file = speak.speak(job, done.append)
    assert file.parent == narration_dir() and file.name.startswith("How the sea made the ") and done[-1] == 1
    words = [w for l in result.load(result.file_key(file)).transcript.lines for w in l.words]
    assert " ".join(w.text.strip() for w in words) == " ".join(TEXT.split())
    assert all(a.start < a.end <= b.start + 0.001 for a, b in pairwise(words)) and words[-1].end <= speak.length_of(file)
    assert result.load(result.file_key(file)).transcript.model == READ
    monkeypatch.setattr(speak, "narrate", None)  # it is not read again
    assert speak.speak(job, done.append) == file
    assert speak.SpeakJob(text=TEXT, voice="silent", speed=1.2).out != job.out


def test_a_name_from_a_text_is_no_danger_for_the_folder():
    out = speak.SpeakJob(text='..\\..\\C:/x: "?*<>| CON', voice="silent").out
    assert out.parent == narration_dir() and not set(out.name) & set('\\/:*?"<>|')
    assert speak.SpeakJob(text="... ñ", voice="silent").out.name.endswith(".wav")


def test_the_narrator_is_a_program_of_its_own(tmp_path):
    job = tmp_path / "job.json"
    job.write_text(speak.SpeakJob(text="It works. In 1999.", voice="silent").model_dump_json(), encoding="utf-8")
    run = subprocess.run([sys.executable, "-X", "utf8", "-m", "forgecut.documentary.speak", str(job)], capture_output=True, text=True, cwd=app_dir(), timeout=60)
    told = [json.loads(line) for line in run.stdout.splitlines()]
    assert run.returncode == 0 and "file" in told[-1] and told[-1]["file"].endswith(".wav")
    job.write_text(speak.SpeakJob(text="It works.", voice="windows:Nobody at all").model_dump_json(), encoding="utf-8")
    run = subprocess.run([sys.executable, "-X", "utf8", "-m", "forgecut.documentary.speak", str(job)], capture_output=True, text=True, cwd=app_dir(), timeout=60)
    assert run.returncode and "error" in json.loads(run.stdout.splitlines()[-1])


# Music and small sounds


@pytest.mark.parametrize("mood", sounds.MOODS)
def test_music_is_made_and_is_the_same_every_time(mood):
    one = sounds.make_music(12, 3, mood)
    assert one.shape == (12 * sounds.RATE, 2) and 0.05 < np.abs(one).max() < 0.95 and abs(one.mean()) < 0.001
    assert np.array_equal(one, sounds.make_music(12, 3, mood)) and not np.array_equal(one, sounds.make_music(12, 4, mood))
    assert np.sqrt((one[: sounds.RATE * 3] ** 2).mean()) > 0.005  # it begins at once
    played = sounds.as_played(one)
    assert played.dtype == np.int16 and played.shape == one.shape


def test_long_music_goes_on_without_a_hole(monkeypatch):
    monkeypatch.setattr(sounds, "PIECE", 60)
    long = sounds.make_music(130, 2, "calm")
    loud = [np.sqrt((long[n * sounds.RATE : (n + 1) * sounds.RATE] ** 2).mean()) for n in range(3, 125)]
    assert len(long) == 130 * sounds.RATE and min(loud) > 0.2 * np.median(loud) and np.abs(np.diff(long[:, 0])).max() < 0.4


def test_small_sounds_are_files_of_their_own():
    for name in sounds.SOUNDS:
        item = probe(sounds.sound_file(name))
        assert item.kind == "audio" and 0.02 < item.duration < 2.5
    file = sounds.music_file(6.2, 1, "calm")
    before = file.stat().st_mtime_ns
    assert probe(file).duration == pytest.approx(7, abs=0.05) and sounds.music_file(6.2, 1, "calm").stat().st_mtime_ns == before


# The scenes


@pytest.fixture(scope="module")
def story(app, tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("FORGECUT_DATA", str(tmp_path_factory.mktemp("story")))
        item, there = ground()
        yield SimpleNamespace(item=item, ground=there)


def test_the_scenes_show_what_is_said(story):
    scenes = make.scenes_for(story.ground, Wishes(seed=1))
    assert scenes[0].start == 0 and scenes[-1].end == pytest.approx(story.ground.length)
    assert all(a.end == pytest.approx(b.start) for a, b in pairwise(scenes)) and all(s.end - s.start > 0.8 for s in scenes)
    by_text = {s.beat.text: s for s in scenes}
    assert scenes[0].kind == "chapter" and by_text["From 1565 on, large ships sailed from Manila to Acapulco."].kind == "route"
    chart = by_text["In 1980 there were 48 million people, in 2000 there were 78 million, and in 2020 there were 110 million."]
    assert chart.kind in ("line", "columns") and "2000 78" in main_text(chart, Design())
    quote = next(s for s in scenes if s.kind == "quote")
    assert main_text(quote, Design()).replace("*", "").startswith("We were always connected by the sea.") and "Maria Santos" in main_text(quote, Design())
    assert not any(s.kind == "speaker" for s in scenes)  # there is nobody to see


def test_the_same_number_gives_the_same_scenes(story):
    assert make.scenes_for(story.ground, Wishes(seed=5)) == make.scenes_for(story.ground, Wishes(seed=5))
    ways = {tuple(s.kind for s in make.scenes_for(story.ground, Wishes(seed=n))) for n in range(8)}
    looks = {make.design_of(Wishes(seed=n), story.ground.plan.format).look for n in range(80)}
    assert len(ways) > 2 and looks == set(LOOKS)


def test_every_kind_of_scene_can_be_chosen_for_every_sentence(story):
    scenes = make.scenes_for(story.ground, Wishes(seed=2))
    known = set(EffectSettings.model_fields)
    for shape in SHAPES:
        wide, high = SHAPES[shape]
        d = make.design_of(Wishes(seed=3), story.ground.plan.format.model_copy(update={"width": wide, "height": high}))
        for number, kind in [(n, k) for n in range(len(scenes)) for k in KINDS]:
            scene = replaced(scenes, number, kind=kind)[number]
            parts = parts_of(scene, d)
            assert scene.kind == kind and (kind == "speaker" or parts and main_text(scene, d).strip())
            for part in parts:
                assert part.kind in EFFECTS and set(part.settings) <= known and 0 <= part.start < scene.end - scene.start
                EffectSettings(**defaults(part.kind) | part.settings)


def test_what_the_user_writes_is_shown(story):
    scenes = make.scenes_for(story.ground, Wishes(seed=2))
    mine = replaced(scenes, 1, kind="number", text="42 %\nof everything")
    assert "42 %" in next(p for p in parts_of(mine[1], Design()) if p.main).settings["text"] and mine[2:] == scenes[2:]
    again = replaced(mine, 1, kind="quote")
    assert "42" not in main_text(again[1], Design())  # the words of a number are no quote
    odd = replaced(scenes, 1, kind="columns", text=":::\n\n-\n5")
    assert parts_of(odd[1], Design())


def test_small_sounds_are_not_too_many(story):
    for seed in range(5):
        there = sounds_of(make.scenes_for(story.ground, Wishes(seed=seed)))
        assert there and all(b - a >= 2 for (_, a), (_, b) in pairwise(there)) and {n for n, _ in there} <= set(sounds.SOUNDS)


# The layers


def test_every_part_is_a_layer(story):
    scenes, design = make.scenes_for(story.ground, Wishes(seed=1)), make.design_of(Wishes(seed=1), story.ground.plan.format)
    small = {name: (f"s-{name}", 0.5) for name in sounds.SOUNDS}
    plan = make.put(story.ground.plan, scenes, design, small, "music")
    order, mine = Arrangement(plan), [l for l in plan.layers if make.is_ours(l)]
    assert plan.video == story.ground.plan.video and all(l.locked and l.reason.startswith(REASON) for l in mine)
    assert {l.type for l in mine} == {"effect", "sound", "music"} and [l for l in plan.layers if l.type == "caption"]
    pages = [span(l, order) for l in mine if l.type == "effect" and l.settings.kind in ("doc_page", "doc_map", "doc_chapter")]
    edge = 0.0
    for start, end in sorted(pages):  # there is never a black moment
        assert start <= edge + 0.02
        edge = max(edge, end)
    assert edge == pytest.approx(order.length, abs=0.05)
    assert make.without(plan).layers == tuple(l for l in make.without(story.ground.plan).layers) or not any(make.is_ours(l) for l in make.without(plan).layers)
    twice = make.put(plan, scenes, design, small, "music")
    assert len(twice.layers) == len(plan.layers)  # it takes the place of the old one


def test_no_subtitles_where_the_same_words_are_large(story):
    scenes, design = make.scenes_for(story.ground, Wishes(seed=1)), make.design_of(Wishes(seed=1), story.ground.plan.format)
    plan = make.put(story.ground.plan, scenes, design)
    shown = on_picture(Arrangement(plan))
    assert shown
    for scene in scenes:
        if scene.kind in ("quote", "chapter"):
            assert not any(min(c.end, scene.end - 0.1) - max(c.start, scene.start + 0.5) > 0.3 for c in shown)


def test_subtitles_have_the_color_that_can_be_read_on_the_page(story):
    scenes = replaced(make.scenes_for(story.ground, Wishes(seed=1)), 2, kind="number")
    scene = scenes[2]
    for look, other in (("light", False), ("night", False), ("light", True)):
        plan = make.put(story.ground.plan, scenes[:2] + (replace(scene, other=other),) + scenes[3:], Design(look=look))
        here = [c for c in on_picture(Arrangement(plan)) if min(c.end, scene.end) - max(c.start, scene.start) > 0.8 * (c.end - c.start)]
        assert here and {c.settings.color for c in here} == {"#15171C" if look == "light" and not other else "#FFFFFF"}
        assert [l for l in plan.layers if l.type == "caption"] == [l for l in story.ground.plan.layers if l.type == "caption"]  # what the user can set stays
        mine = plan.changed(layers=tuple(l.model_copy(update={"locked": True}) if l.type == "caption" else l for l in plan.layers))
        assert {c.settings.color for c in on_picture(Arrangement(mine))} == {"#FFFFFF"}


def test_over_a_video_with_a_speaker(app, clips, tmp_path):
    item, found = spoken()
    file = tmp_path / "speaker.mp4"
    run_tool("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=160x90:r=10:d={item.duration}", "-i", item.path, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", file])
    video = probe(file)
    there = make.ground_of_file(video, {video.id: found[item.id]}, "9:16", True, fits)
    assert there.speaker and len(there.plan.video) == 1
    much = []
    for cover in MOST:
        scenes = make.scenes_for(there, Wishes(seed=1, cover=cover))
        much.append(sum(s.end - s.start for s in scenes if s.kind != "speaker") / there.length)
    assert much == sorted(much) and much[0] < 0.45 and much[-1] > 0.85
    # over an edit that is there already, everything else stays
    plan = make.put(there.plan, make.scenes_for(there, Wishes(seed=1)), Design(), None, "music")
    again = make.ground_of_plan(plan, {video.id: video}, {video.id: found[item.id]}, True, fits)
    assert again.plan.layers == there.plan.layers and [b.text for b in again.beats] == [b.text for b in there.beats]


def test_silence_has_no_scenes(app):
    item, _ = spoken("Hello there.")
    empty = {item.id: Analysis(transcript=Transcript(language="en", asked="auto", model="base", lines=()))}
    there = make.ground_of_file(item, empty, "1:1", True, fits)
    assert there.beats == () and make.scenes_for(there, Wishes()) == () and make.put(there.plan, (), Design()).video
    assert not make.spoken(empty.values()) and not make.spoken([None])


def test_three_words_are_enough(app):
    line = Line(words=(Word(text=" Hello", start=0.2, end=0.6, sure=1), Word(text=" from", start=0.6, end=0.8, sure=1), Word(text=" Manila.", start=0.8, end=1.3, sure=1)))
    item, _ = spoken("Hello there, this is only the sound.")
    there = make.ground_of_file(item, {item.id: Analysis(transcript=Transcript(language="en", asked="auto", model="base", lines=(line,)))}, "16:9", True, fits)
    scenes = make.scenes_for(there, Wishes(seed=1))
    assert len(scenes) == 1 and make.put(there.plan, scenes, Design()).layers
