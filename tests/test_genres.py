"""The genre files, mixing them, and what Auto Edit makes with them."""

import json

import pytest

from forgecut.analysis.result import Analysis, Line, Transcript, Word
from forgecut.auto import folders
from forgecut.auto.cutter import Pace, find_removals
from forgecut.auto.dress import GAP, STRONG, peaks, pick, scene_changes, strong_moments
from forgecut.auto.edit import Options, auto_edit, report, with_genre
from forgecut.auto.effects import Effect, Song
from forgecut.auto.reframe import format_for, shape_now, shaped
from forgecut.auto.speech import find_punchlines, plain
from forgecut.captions.look import STYLES
from forgecut.genres.describe import told
from forgecut.fx import KINDS
from forgecut.genres.genre import CLEAN, Genre, mix, used, with_level
from forgecut.genres.learn import from_plan
from forgecut.genres.scenes import SCENES
from forgecut.genres.store import PRESETS, all_genres, delete_own, read, resolve, save_own
from forgecut.genres.suggest import suggest, traits
from forgecut.genres.tryout import FPS, LONG, Video, busiest, moment_of, same_moment, try_on
from forgecut.media.probe import probe
from forgecut.plan.effects import bars_of, color_of, set_color, transition_at, zoom_at
from forgecut.plan.schema import Clip, EditPlan, Format, GenreUse, MadeBy, Track, Tracks
from forgecut.plan.timing import Arrangement, passage_of, plays, span
from forgecut.project.model import MediaItem
from forgecut.render.colors import changes_nothing

EVERY = ["action", "cinematic", "comedy", "documentary", "drama", "event", "fashion", "food", "gaming", "horror", "hype_reel", "motivational", "music_video", "paper_collage", "podcast", "product_ad", "retro",
         "romance", "school_project", "sports", "storytime", "travel", "tutorial", "vlog"]  # fmt: skip
FITS = lambda *_: True  # noqa: E731


def item(name="v", duration=60.0, fps=30.0, **more):
    return MediaItem(id=name, path=f"{name}.mp4", size=1, modified=0, kind="video", duration=duration, width=1920, height=1080, fps=fps, audio_codec="aac", sample_rate=44100, **more)


def talk(*lines, start=0.0, pace=0.35, pause=0.9):
    """Every text is a line, with a pause after it."""
    done, at = [], start
    for text in lines:
        words = []
        for word in text.split():
            words.append(Word(text=" " + word, start=round(at, 3), end=round(at + pace * 0.9, 3), sure=0.9))
            at += pace
        done.append(Line(words=tuple(words)))
        at += pause
    return Transcript(language="en", asked="auto", model="base", lines=tuple(done))


def scenery(duration=60.0, cuts=(10, 20, 30, 40, 50), busy=()):
    """Without speech. `busy` are moments where a lot moves."""
    motion = [1.0 + 0.3 * (n % 3) for n in range(int(duration * 4))]
    for moment in busy:
        motion[int(moment * 4)] = 20.0
    return Analysis(cuts=tuple(cuts), motion=tuple(motion), faces=())


def genre(name):
    return next(g for g in all_genres() if g.id == name)


def options(name, **more):
    chosen = genre(name)
    return Options(**{"strength": chosen.cutting.strength, "style": chosen.captions.style, "zooms": True, "transitions": True, "colors": True, "genre": chosen, "use": used(chosen)} | more)


def made(name, found, media=None, plan=None, **more):
    media = media or {"v": item()}
    plan = plan or EditPlan(video=tuple(Clip(media_id=m, start=0, end=i.duration) for m, i in media.items()))
    return auto_edit(plan, media, found if isinstance(found, dict) else {"v": found}, options(name, **more), FITS)


def layers(plan, kind):
    return [l for l in plan.layers if l.type == kind]


# The files


def test_the_genres_are_files_that_can_be_read():
    assert [g.id for g in all_genres()] == EVERY and sorted(f.stem for f in PRESETS.glob("*.json")) == EVERY
    for one in all_genres():
        assert one.about and one.suits.why and one.music.moods and one.captions.style in {s.id for s in STYLES}
        assert one.group and Genre.model_validate_json(one.model_dump_json()) == one
        assert all(plain(w) == w for w in one.suits.words)  # else it is never found in what is said
        assert set(one.effects.kinds) | set(one.effects.whole) <= set(KINDS) and one.sample[-1] in SCENES
    assert len({g.sample[-1] for g in all_genres() if g.id not in ("tutorial", "comedy")}) == len(EVERY) - 2  # the picture of a card


@pytest.mark.parametrize("wrong", ['{"id": "bad"}', "not json", '{"id": "bad", "name": "Bad", "run": "del *"}', '{"id": "bad", "name": "B", "zooms": {"strength": 90}}', '{"id": "other", "name": "B"}'])
def test_a_broken_genre_is_left_out(wrong):
    from forgecut.core.paths import genres_dir

    (genres_dir() / "bad.json").write_text(wrong, encoding="utf-8")
    assert read(genres_dir() / "bad.json") is None and [g.id for g in all_genres()] == EVERY


def test_my_own_genre_becomes_a_card_and_goes_again():
    mine = save_own(genre("horror"), "  Spooky   nights! ", "Mine")
    assert mine.id == "my_spooky_nights" and mine.name == "Spooky nights!" and all_genres()[-1] == mine
    assert save_own(genre("vlog"), "Spooky nights!").id == mine.id and len(all_genres()) == 25
    assert save_own(genre("vlog"), "夜").id.startswith("my_genre_")
    delete_own(mine.id)
    delete_own("horror")  # never one of the app
    delete_own("my_../../x")
    assert [g.id for g in all_genres()][:24] == EVERY and len(all_genres()) == 25
    with pytest.raises(ValueError):
        save_own(genre("vlog"), "   ")


def test_mixing_meets_in_between():
    a, b = genre("vlog"), genre("cinematic")
    both = mix(a, b, 0.7)
    assert both.captions.style == a.captions.style and both.transitions.kinds == pytest.approx({"whip": 0.28, "crossfade": 0.51, "light_leak": 0.21})
    assert a.cutting.shots < both.cutting.shots < b.cutting.shots and both.colors.look == "warm_film"
    assert mix(a, b, 0.3).colors.look == "teal_orange" and mix(a, b, 1).zooms == a.zooms
    for x in all_genres():
        for y in all_genres():
            for level in ("light", "normal", "strong"):
                got = with_level(mix(x, y, 0.55), level)
                assert Genre.model_validate(got.model_dump()) == got  # every number is still allowed
    quiet = mix(genre("comedy"), b, 0.8)  # hard cuts, and a few crossfades
    assert quiet.transitions.kinds == {"crossfade": 0.2} and quiet.transitions.share == 0.2 and quiet.transitions.length == b.transitions.length


def test_intensity():
    light, normal, strong = (with_level(genre("hype_reel"), level) for level in ("light", "normal", "strong"))
    assert light.zooms.strength < normal.zooms.strength < strong.zooms.strength and light.colors.intensity < normal.colors.intensity < strong.colors.intensity
    assert light.cutting.strength == "normal" and strong.cutting.shots < normal.cutting.shots < light.cutting.shots and normal == genre("hype_reel")
    use = used(genre("vlog"), "strong", genre("horror"), 0.7)
    assert use.name == "Vlog 70% + Horror 30%" and resolve(use, all_genres()) == with_level(mix(genre("vlog"), genre("horror"), 0.7), "strong")
    assert resolve(None, all_genres()) == CLEAN and resolve(GenreUse(id="gone", name="Gone"), all_genres()) == CLEAN


def test_every_kind_gets_its_share():
    turns = [pick({"a": 0.6, "b": 0.3, "c": 0.1}, n) for n in range(10)]
    assert [turns.count(k) for k in "abc"] == [6, 3, 1] and turns[0] == "a"


# What fits a video


def test_suggestions_have_reasons():
    talking = Analysis(cuts=(), motion=(0.1,) * 240, faces=((),) * 300, transcript=talk(*["first click here and then the next step"] * 12))
    three = suggest(all_genres(), traits([(60, talking)]))
    assert three[0].genre.id == "tutorial" and len(three) == 3 and all(s.reason.endswith(".") and 20 < len(s.reason) < 160 for s in three)
    wild = suggest(all_genres(), traits([(60, Analysis(cuts=tuple(range(1, 60, 3)), motion=(15.0,) * 240, faces=()))]))
    assert wild[0].genre.id == "hype_reel" and "moving" in wild[0].reason
    slow = suggest(all_genres(), traits([(60, Analysis(cuts=(30,), motion=(0.4,) * 240, faces=((),) * 300))]))
    assert {s.genre.id for s in slow[:2]} == {"cinematic", "horror"}
    assert len(suggest(all_genres(), traits([(60, None)]))) == 3  # nothing is known


# Cutting


def test_shots_get_shorter_towards_the_end():
    found = scenery(cuts=())
    pace = Pace(shots=4, ending=0.5)
    rest, at = [], 0.0
    for gone in [*find_removals(found, 0, 30, "light", Pace(4, 0.5, first=0, last=0.5)), *find_removals(found, 30, 60, "light", Pace(4, 0.5, first=0.5, last=1))]:
        rest.append(gone.start - at)
        at = gone.end
    assert pace.shot(0) == 4 and pace.shot(1) == 2
    assert find_removals(found, 0, 60, "normal") == []  # without a genre nothing is taken from a scene
    assert sum(r > 1 for r in rest) >= 4


def test_the_pause_before_a_punchline_stays():
    from forgecut.analysis.result import Sound, Span

    words = talk("so my friend told me he could cook a big dinner.", "He burned the water.", "after that we went out and we had some pizza", pause=1.5)
    lines = words.lines
    sound = Sound(silences=(Span(start=lines[0].end, end=lines[1].start), Span(start=lines[1].end, end=lines[2].start)), loudness=-20, peak=-3)
    found = Analysis(sound=sound, transcript=words)
    assert find_punchlines(words.words) == [(11, 14)]
    dry, funny = (find_removals(found, 0, lines[2].end, "aggressive", pace) for pace in (Pace(), Pace(punchline=0.7)))
    first = [next(r for r in cuts if r.start < lines[1].start) for cuts in (dry, funny)]
    assert first[0].end - first[1].end == pytest.approx(0.7) and first[0].start == first[1].start
    assert dry[-1] == funny[-1]  # the other pause goes as always


def test_slow_motion_needs_enough_pictures():
    found = scenery()
    fast = made("cinematic", found, {"v": item(fps=60)})
    slowed = [e for e in fast.video if e.type == "clip" and e.settings.speed < 1]
    assert slowed and all(e.settings.speed == 0.5 and "Slow motion" in e.reason for e in slowed)
    assert all(e.settings.speed == 0.8 for e in made("cinematic", found, {"v": item(fps=30)}).video if e in slowed)
    assert not any(plays(e) and e.settings.speed < 1 for e in made("cinematic", found, {"v": item(fps=24)}).video)
    again = made("cinematic", found, {"v": item(fps=60)}, fast)
    assert [round(e.end - e.start, 3) for e in again.video] == [round(e.end - e.start, 3) for e in fast.video]  # it doesn't get slower every time
    other = made("tutorial", found, {"v": item(fps=60)}, fast)
    assert not any(plays(e) and e.settings.speed != 1 for e in other.video)


def test_horror_has_a_sudden_cut_at_the_scare():
    found = scenery(cuts=(), busy=(22,))
    plan = made("horror", found, cut=False)
    assert not any("scare" in e.reason for e in plan.video)  # Auto Cut is off
    plan = made("horror", found, effects=(Effect("boom", 1, "hit"),))
    assert any(e.type == "clip" and e.start < 20 and e.end == 21.6 for e in plan.video)  # quiet before it
    jump = next(e for e in plan.video if e.type == "cut" and "scare" in e.reason)
    assert (jump.start, jump.end) == (21.6, 22) and peaks(found, 0, 60) == [(22, pytest.approx(20 / 1.3))]
    order = Arrangement(plan)
    at = next(c.at for c in order.clips if c.edit.start == 22)
    assert any(abs(span(l, order)[0] - at) < 0.01 and l.settings.strength >= 1.35 for l in layers(plan, "zoom"))
    assert any(abs(span(l, order)[0] - at) < 0.01 for l in layers(plan, "sound"))


# Transitions, colors and the rest


def test_transitions_are_only_where_the_scene_changes():
    found, media = scenery(), {"v": item()}
    for name in EVERY:
        plan = made(name, found, media)
        order = Arrangement(plan)
        places = [passage_of(l, order) for l in layers(plan, "transition")]
        for passage in places:
            if passage.before and passage.after:
                a, b = passage.before.edit, passage.after.edit
                assert any(a.end - 0.05 <= c <= b.start + 0.05 for c in found.cuts), name
                assert passage.end - passage.start <= min(passage.before.length, passage.after.length) + 1e-6
        assert bool(places) == (name not in ("comedy", "podcast"))
    film = made("cinematic", found, media, cut=False)
    kinds = [(l.settings.kind, l.settings.at) for l in layers(film, "transition")]
    assert kinds.count(("fade_black", "start")) == 1 and kinds.count(("fade_black", "end")) == 1 and kinds.count(("crossfade", "start")) == 5
    assert [e.start for e in film.video] == [0, 10, 20, 30, 40, 50]  # one clip became six
    two = made("cinematic", {}, {"a": item("a", 5), "b": item("b", 5)}, cut=False)
    assert [l.settings.kind for l in layers(two, "transition")].count("crossfade") == 1  # another file is another scene


def test_strong_effects_are_not_close_together():
    found = scenery(cuts=tuple(range(2, 60, 2)), busy=range(1, 60))
    for name in EVERY:
        for shape in ("same", "reel"):
            plan = made(name, found, shape=shape, effects=(Effect("s", 1),))
            strong = sorted(strong_moments(plan))
            assert all(b - a > GAP - 0.4 for a, b in zip(strong, strong[1:])), (name, shape)  # a zoom may start a little earlier, with its clip
    assert any(l.settings.kind in STRONG for l in layers(made("hype_reel", found), "transition"))


def test_colors_and_music_come_from_the_genre():
    song = Song("song", 90)
    plan = made("horror", scenery(), music=song)
    color, (music,) = color_of(plan), layers(plan, "music")
    assert color.settings == genre("horror").colors and color.made_by == MadeBy.AUTO and not color.locked and music.settings.volume == 0.18
    assert plan.genre.id == "horror" and layers(made("horror", scenery(), colors=False), "color") == []
    assert all(changes_nothing(genre(n).colors) is False for n in EVERY)
    held = plan.changed(tracks=Tracks(look=Track(locked=True), transitions=Track(locked=True)))
    other = made("vlog", scenery(), plan=held)
    assert color_of(other) == color and [l.settings for l in layers(other, "transition")] == [l.settings for l in layers(plan, "transition")]


def test_horror_keeps_few_subtitles():
    found = Analysis(cuts=(), motion=(1.0,) * 240, transcript=talk(*["we go into the old house", "there is a secret door!", "and then we go on", "it was never 1984", "so we go to it", "and so on we go"]))
    few, all_ = (len(layers(made(n, found, style="simple", cut=False), "caption")) for n in ("horror", "tutorial"))
    assert 1 <= few < all_ / 2
    kept = " ".join(w.text for l in layers(made("horror", found, style="simple", cut=False), "caption") for w in l.settings.words)
    assert "secret" in kept or "1984" in kept


def test_another_genre_leaves_locked_edits_alone():
    found, media = scenery(busy=(5, 15, 25, 35, 45, 55)), {"v": item(), "boom": MediaItem(id="boom", path="boom hit.wav", size=1, modified=0, kind="audio", duration=1, audio_codec="pcm", sample_rate=44100)}
    plan = made("hype_reel", found, {"v": item()}, effects=(Effect("boom", 1, "hit"),), music=Song("boom", 90))
    plan, mine = zoom_at(plan, Arrangement(plan).length - 1.5, 0.5) or (plan, "")
    changed, _ = set_color(plan, {"look": "black_white"})
    new = genre("cinematic")
    after = with_genre(changed, media, {"v": found}, new, used(new), FITS)
    assert after.genre.id == "cinematic" and color_of(after).settings.look == "black_white"  # what was changed by hand wins
    assert not mine or any(l.type == "zoom" and l.locked for l in after.layers)
    assert not any(l.type == "transition" and l.settings.kind in STRONG for l in after.layers)
    assert layers(after, "music")[0].settings.volume == new.music.volume
    after = with_genre(plan, media, {"v": found}, new, used(new), FITS)
    assert color_of(after).settings == new.colors
    back = with_genre(after, media, {"v": found}, CLEAN, None, FITS)
    assert back.genre is None and color_of(back) is None and not layers(back, "transition")
    fitted = made("hype_reel", found, {"v": item()}, target=15)
    after = with_genre(fitted, {"v": item()}, {"v": found}, new, used(new), FITS)
    assert [(e.type, e.start, e.end) for e in after.video if e.type == "cut"] == [(e.type, e.start, e.end) for e in fitted.video if e.type == "cut"]


def test_my_genre_is_what_the_edit_looks_like():
    found = scenery()
    plan = made("cinematic", found, cut=False)
    plan, _ = set_color(plan, {"look": "moody", "intensity": 0.5})
    plan, _ = transition_at(plan, plan.video[1].id, "whip", long=0.4)
    mine = from_plan(plan, genre("cinematic"), Format(width=1920, height=1080, fps=30))
    assert mine.colors.look == "moody" and mine.colors.grain == genre("cinematic").colors.grain and mine.transitions.kinds == {"crossfade": 0.8, "whip": 0.2}
    assert mine.transitions.opening == "fade_black" and mine.transitions.length == 0.9 and mine.zooms.slow == "always" and mine.cutting == genre("cinematic").cutting
    assert Genre.model_validate(json.loads(mine.model_dump_json())) == mine
    empty = from_plan(EditPlan(video=plan.video[:1]), CLEAN, Format(width=1920, height=1080, fps=30))
    assert not empty.zooms.words and empty.transitions.kinds == {}


# Cinematic shapes


def test_shapes():
    tall = {"v": item().model_copy(update={"width": 1080, "height": 1920})}
    wide = {"v": item()}
    plan = EditPlan(video=(Clip(media_id="v", start=0, end=20),))
    assert format_for("cinema", plan, tall) == Format(width=1920, height=1080, fps=30) and format_for("cinema", plan, wide).width == 1920
    assert format_for("reel", plan, wide).height == 1920 and format_for("original", plan, wide) is None
    film = shaped(plan, "wide", tall, {}, FITS)
    assert bars_of(film).settings.ratio == 2.39 and shape_now(film) == "wide" and film.layers[-1].type == "reframe"
    assert shape_now(shaped(film, "cinema", tall, {}, FITS)) == "cinema" and shape_now(shaped(film, "reel", tall, {}, FITS)) == "reel"
    back = shaped(film, "original", tall, {}, FITS)
    assert back.format is None and back.layers == () and shape_now(back) == "original"
    auto = made("cinematic", scenery(), shape="wide")
    assert bars_of(auto).made_by == MadeBy.AUTO and auto.format.width == 1920 and report(auto, wide).transitions >= 3
    assert bars_of(made("vlog", scenery(), plan=auto, shape="reel")) is None and bars_of(made("vlog", scenery(), plan=auto)) is not None


def test_scene_changes_are_found_between_and_inside_clips():
    plan = EditPlan(video=(Clip(media_id="v", start=0, end=10), Clip(media_id="v", start=10, end=25), Clip(media_id="v", start=26, end=28)))
    changes = scene_changes(plan, {"v": scenery()}, {"v": item()})
    assert [(c.at, c.moment) for c in changes] == [(10, None), (20, 20)]


# Words, music and trying it out


def test_every_genre_is_told_in_words():
    for one in (CLEAN, *all_genres()):
        parts = dict(told(one))
        assert [p for p in parts if p not in ("Graphics", "Overlays", "Effects")] == ["Cuts", "Zooms", "Transitions", "Colors", "Subtitles", "Music", "Sounds"] and all(text and text[0].isupper() for text in parts.values())
    scary, funny = dict(told(genre("horror"))), dict(told(genre("comedy")))
    assert scary["Cuts"].startswith("Slow") and "scare" in scary["Cuts"] and scary["Colors"].startswith("Moody") and "only the important lines" in scary["Subtitles"]
    assert funny["Cuts"].startswith("Fast") and "punchline" in funny["Cuts"] and "Sudden" in funny["Zooms"] and "big" in funny["Subtitles"]


def test_the_song_goes_with_the_genre(tmp_path, monkeypatch):
    (tmp_path / "Dark things").mkdir()
    for name in ("Sunny walk.wav", "Rock.wav", "Dark things/01.wav", "TenseNight.wav"):
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(folders, "probe", lambda path: MediaItem(id=path.stem, path=path, size=1, modified=0, kind="audio", duration=90, audio_codec="pcm", sample_rate=44100))
    chosen = {folders.gather(folders.Wanted(tmp_path, length=60, moods=("dark", "tense"))).song.id for _ in range(40)}
    assert chosen == {"01", "TenseNight"}
    assert folders.gather(folders.Wanted(tmp_path, length=60, moods=("dark",), last=str(tmp_path / "Dark things" / "01.wav"))).song.id == "01"  # still the only one that fits
    anything = {folders.gather(folders.Wanted(tmp_path, length=60, moods=("jazz",))).song.id for _ in range(60)}
    assert len(anything) == 4  # there is none: any song


def test_try_genres_on_a_video(app, clips):
    video = probe(clips / "silent.mp4")
    plan = EditPlan(video=(Clip(id="a", media_id=video.id, start=0, end=video.duration),))
    one = Video(plan, {video.id: video}, "wide")
    shown = {}
    try_on(one, {}, [genre("horror"), genre("vlog")], (120, 120), FITS, None, shown.__setitem__)
    assert set(shown) == {0, 1} and all(len(images) >= 0.9 * FPS * min(LONG, video.duration) * 0.5 for images in shown.values())
    assert (shown[0][0].width(), shown[0][0].height()) == (120, 68) and plan.format is None
    middle = shown[1][len(shown[1]) // 2]
    assert middle.pixelColor(60, 1).lightness() < 20 < middle.pixelColor(60, 34).lightness() + 21  # black bars
    stopped = {}
    try_on(one, {}, [genre("horror")], (120, 120), FITS, None, stopped.__setitem__, lambda: True)
    assert not stopped


def test_the_same_moment_in_every_version():
    order = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=10), Clip(id="b", media_id="v", start=20, end=50)))
    assert moment_of(order, 12) == ("v", 22) and same_moment(order, ("v", 22), 0) == 12
    assert same_moment(order, ("v", 15), 0) == pytest.approx(10, abs=0.01) and same_moment(order, ("v", 49), 7) == 33  # cut away, and close to the end
    zoomed, _ = zoom_at(order, 30, 1)
    assert busiest(zoomed) <= 30 <= busiest(zoomed) + LONG and busiest(EditPlan(video=order.video[:1]), 20) == 0
