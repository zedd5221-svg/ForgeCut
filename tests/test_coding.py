"""The coding edit: listening to a song, writing its words as code, typing them in time, and drawing it."""

import random
from types import SimpleNamespace

import numpy as np
import pytest

from forgecut.ai.view import make_view, summary
from forgecut.analysis import models, singing
from forgecut.analysis.lyrics import matched, plain, read_lyrics
from forgecut.analysis.models import find_model
from forgecut.analysis.result import Analysis, Line, Lyrics, Transcript, Word
from forgecut.analysis.worker import Job, needed
from forgecut.coding import make
from forgecut.coding.camera import STYLES, first_of_four
from forgecut.coding.draw import file_name, from_text, moment, show_of
from forgecut.coding.languages import LANGUAGES
from forgecut.coding.make import Sung, Wishes, best_part, changed, made, put, retimed, sung_in, title_of
from forgecut.coding.themes import THEMES, brackets, painted, theme_of
from forgecut.coding.typed import pieces, places, typed
from forgecut.coding.write import by_beat, phrases, write
from forgecut.core.ffmpeg import run_tool
from forgecut.fx import store
from forgecut.media.probe import probe
from forgecut.plan import edits
from forgecut.plan.describe import effect_text
from forgecut.plan.schema import Clip, CodeLine, CodeSong, EditPlan, EffectSettings, Format, SungWord
from forgecut.plan.timing import Arrangement, songs_of, span
from forgecut.project.model import MediaItem
from forgecut.render.look import Look

TEXT = """Night after night I write your name
Every little word is a spark for you
Oh oh oh
If you stay I will never turn the music down
Don't let go, hold on to me
Tell me why the city never sleeps
We are broken stars and 100 miles away"""


def sung(text=TEXT, start=2.0, each=0.4, line_gap=0.6) -> tuple:
    lines, at = [], start
    for row in text.splitlines():
        words = []
        for word in row.split():
            words.append(SungWord(text=word, start=round(at, 3), end=round(at + each * 0.8, 3)))
            at += each
        lines.append(tuple(words))
        at += line_gap
    return tuple(lines)


def song(length=40.0, lines=None, media_id="song") -> Sung:
    return Sung(media_id, length, sung() if lines is None else lines, tuple(round(0.5 * n, 3) for n in range(int(length * 2))), tuple(0.4 + 0.5 * (n % 20 < 3) for n in range(int(length * 10))))


# Lyrics as text


def test_lyrics_are_read_with_and_without_times():
    given = read_lyrics("[Chorus]\nHello  my friend -\n\n(Verse 2)\n– \nBye, bye")
    assert [g.words for g in given] == [("Hello", "my", "friend-"), ("Bye,", "bye")] and all(g.at is None for g in given)
    timed = read_lyrics("[ar:Me]\n[00:12.50][01:02.5]Again and again\n[00:05]First <00:05.40>one")
    assert [(g.at, g.words[0]) for g in timed] == [(5.0, "First"), (12.5, "Again"), (62.5, "Again")]
    assert timed[0].times == (None, 5.4)
    assert read_lyrics("") == [] == read_lyrics("[Intro]\n...")


def test_the_same_words_are_found_again():
    a, b = ([plain(w) for w in t.split()] for t in ("I was going down to the river tonight", "was goin down the big river Tonight!"))
    assert matched(a, b) == [(1, 0), (2, 1), (3, 2), (5, 3), (6, 5), (7, 6)]
    assert matched([], b) == [] == matched(a, [])


# Listening


def test_words_start_where_the_voice_comes_in():
    """The model says that a word starts where the one before ends, also when nobody sings there for a while."""
    up = np.zeros(1000, np.float32) + 0.05
    for at in (1.0, 1.6, 4.2):
        up[round(at * 100) - 2 : round(at * 100) + 3] = (0.4, 0.9, 1.3, 0.9, 0.4)
    found = singing.settled(np.array([0.9, 1.5, 2.0]), np.array([1.5, 2.0, 4.6]), up)
    assert np.allclose(found, np.array([1.0, 1.6, 4.2]) - singing.EARLY, atol=0.015)
    assert len(singing.settled(np.array([]), np.array([]), up)) == 0


def test_the_voice_is_found_in_a_file(tmp_path):
    """Two notes in the middle, over a loud chord at the sides."""
    file = tmp_path / "notes.wav"
    voice = "+".join(f"0.5*sin(2*PI*{f}*t)*between(t,{a},{b})" for f, a, b in ((600, 1, 1.5), (800, 2, 2.6)))
    run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", f"aevalsrc='{voice}+0.3*sin(2*PI*500*t)|{voice}-0.3*sin(2*PI*500*t)':d=3.5:s=16000", file])
    up = singing.rises(file)
    assert len(up) == pytest.approx(350, abs=2)
    peaks = sorted(np.argsort(up)[-6:] / 100)
    assert all(min(abs(p - 1), abs(p - 2)) < 0.05 for p in peaks) and {round(p) for p in peaks} == {1, 2}


class Whisper:
    """Stands in for the speech model."""

    hf_tokenizer = None
    model = SimpleNamespace(is_multilingual=True)

    def detect_language(self, *_args, **_options):
        return "en", 0.9, []

    def transcribe(self, sound, **options):
        assert not options["vad_filter"] and "initial_prompt" not in options  # measured: both make it worse for songs
        word = lambda text, a, b: SimpleNamespace(word=text, start=a, end=b, probability=0.8)
        yield_ = [
            SimpleNamespace(words=[word(" Hello", 0.4, 1.4), word(" there", 1.4, 2.5)], end=2.5, no_speech_prob=0.1),
            SimpleNamespace(words=[word(" You", 3, 3.4)], end=3.4, no_speech_prob=0.9),
        ]
        return yield_, SimpleNamespace(duration=3.5)


def test_a_song_is_written_down(monkeypatch, tmp_path):
    up = np.zeros(400, np.float32)
    up[100], up[200] = 1.5, 1.5
    monkeypatch.setattr(singing, "opened", lambda *_: Whisper())
    monkeypatch.setattr(singing, "rises", lambda _path: up)
    text = singing.hear_song(np.zeros(56000, np.int16), tmp_path / "x.mp3", find_model("turbo"), "auto", False, lambda _: None)
    assert [l.text for l in text.lines] == ["Hello there"] and text.language == "en"
    assert [w.start for w in text.words] == [0.98, 1.98]


def test_lines_get_their_place_from_what_was_heard():
    given = read_lyrics("one two three\nfour five six\nseven eight nine\nten eleven")
    heard = [Word(text=w, start=t, end=t + 0.4, sure=1) for w, t in (("one", 10), ("three", 11), ("seven", 40), ("ate", 40.5), ("nine", 41))]
    about = singing.guessed(given, heard, 60.0)
    assert about[0][0] == 10 and about[2][0] == 40 and 11 < about[1][0] < about[1][1] <= 40 and about[3][0] >= 41
    assert all(a[0] <= b[0] for a, b in zip(about, about[1:]))
    nothing = singing.guessed(given, [], 60.0)
    assert len(nothing) == 4 and all(0 <= a <= b <= 60.3 for a, b in nothing)
    groups = singing._groups(about)
    assert len(groups) > 1 and [n for a, b in groups for n in range(a, b)] == [0, 1, 2, 3]


def test_the_words_of_the_user_are_kept():
    found = [{"word": " Don", "start": 0.0, "end": 0.2, "probability": 0.9}, {"word": "'t", "start": 0.2, "end": 0.4, "probability": 0.7}, {"word": " stop,", "start": 0.5, "end": 1.0, "probability": 0.8}]
    back = singing._back(["Don't", "stop,", "now"], found, 10.0, 12.0)
    assert [(w.text.strip(), w.start, w.end) for w in back] == [("Don't", 10.0, 10.4), ("stop,", 10.5, 11.0), ("now", 11.0, 11.2)]


def test_only_what_a_song_needs_is_done(clips, monkeypatch):
    monkeypatch.setattr(models.SpeechModel, "ready", True)
    item = probe(clips / "song.mp3")

    def parts(found, **more):
        return needed(Job(**(dict(item=item, model="turbo", language="auto", card=False, song=True) | more)), found)

    text = Transcript(language="en", asked="auto", model="turbo", lines=())
    whole = Analysis(sung=text, beats=(), energy=(0.5,), lyrics=Lyrics(text="la la", model="turbo", lines=()))
    assert parts(Analysis()) == ["sound", "energy", "beats", "singing"] and parts(whole) == [] == parts(whole, lyrics="la la")
    assert parts(whole, lyrics="other words") == ["sound", "placing"]
    assert parts(whole, language="tl", lyrics="la la") == ["sound", "singing", "placing"]
    monkeypatch.setattr(models.SpeechModel, "ready", False)
    assert parts(whole, language="tl") == ["sound", "model", "singing"]


def test_energy_is_compared_with_the_rest_of_the_song():
    t = np.arange(16000 * 4) / 16000
    loud = np.where(t < 2, 800, 16000) * np.sin(2 * np.pi * 300 * t)
    energy = singing.energy_of(loud.astype(np.int16))
    assert len(energy) == 40 and max(energy[:19]) < 0.3 and min(energy[21:]) > 0.8
    assert set(singing.energy_of(np.zeros(16000, np.int16))) == {0.0} and singing.energy_of(np.zeros(5, np.int16)) == ()


# Writing and typing


def test_words_are_found_in_code():
    assert [c for a, b in pieces("theNightIs(iSay, \"don't\").x2") for c in ["theNightIs(iSay, \"don't\").x2"[a:b]]] == ["the", "Night", "Is", "i", "Say", "don't", "x", "2"]
    words = [SungWord(text=t, start=n, end=n + 0.5) for n, t in enumerate(("If", "you", "LOVE", "me,", "la-la"))]
    assert places('if (youLove("me la-la")) {', words) == {0: (0, 2), 1: (4, 7), 2: (7, 11), 3: (13, 15), 4: (16, 21)}


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_sung_word_is_typed_when_it_is_sung(language):
    parts = phrases(sung())
    assert [w for p in parts for w in p.words] == [w for line in sung() for w in line]
    for seed in range(25):
        lines = write(parts, language, random.Random(seed), 0.6, "My song", "Me")
        rows = typed(CodeSong(lines=tuple(lines), end=40, language=language)).rows
        assert [w for r in rows for w in r.line.words] == [w for p in parts for w in p.words]
        for row in rows:
            assert len(painted(row.line.code, language, THEMES["neon"])) == len(row.line.code) and len(row.line.code) < 80
            assert set(row.places) == set(range(len(row.line.words))), row.line.code  # nothing of the song is missing
            assert (np.diff(row.times) >= 0).all()
            for n, (a, b) in row.places.items():
                word = row.line.words[n]
                assert abs(row.times[a] - word.start) < 0.001 and row.times[b - 1] <= word.end + 0.001
        depth = 0
        for line in lines:  # blocks are closed again
            assert abs(line.depth - depth) <= 1 or line.depth < depth
            depth = line.depth if line.code else depth
        assert lines[-1].depth == 0 or "" in {f.close for f in LANGUAGES[language].forms}  # Python ends a block with nothing


def test_the_words_decide_what_a_line_becomes():
    def lines(text, language="typescript"):
        return [write(phrases(sung(text, start=0.5)), language, random.Random(n), 0)[0].code for n in range(60)]

    assert sum(code.startswith("if (") for code in lines("If you stay tonight\nI am home again")) > 20
    assert all(code.startswith("// Oh oh oh") for code in lines("Oh oh oh"))
    assert sum("console.log" in code for code in lines("tell me again")) > sum("console.log" in code for code in lines("blue sky again"))
    assert len(set(lines("Every little word is new"))) > 30


def test_the_cursor_goes_from_line_to_line():
    typing = typed(CodeSong(lines=tuple(write(phrases(sung()), "python", random.Random(3), 0, "x")), end=40))
    assert (np.diff(typing.at) >= 0).all() and (np.diff(typing.row) >= 0).all()
    assert typing.cursor(-1) == -1 and typing.cursor(1e6) == len(typing.at) - 1
    for row in typing.rows:
        if row.line.words:
            assert row.come <= row.times[0] + 1e-6


def test_code_changed_by_hand_keeps_its_time():
    words = sung("never let me go", start=5.0)[0]
    row = typed(CodeSong(lines=(CodeLine(code='forever = letMe("go!!")', words=words),), end=10)).rows[0]
    assert row.places == {1: (10, 13), 2: (13, 15), 3: (17, 19)} and row.times[10] == words[1].start
    other = typed(CodeSong(lines=(CodeLine(code="something(else)", words=words),), end=10)).rows[0]
    assert other.times[0] == words[0].start and other.times[-1] < words[-1].end
    assert len(typed(CodeSong(lines=(CodeLine(code="", words=words),), end=10)).rows) == 1


def test_code_on_the_beat_where_nobody_sings():
    beats = [0.5 * n for n in range(40)]
    parts = by_beat(beats, 3.0, 9.0, random.Random(1))
    assert [w.start for p in parts for w in p.words] == [b for b in beats if 3 <= b < 8.85] and not parts[0].sung
    assert by_beat([], 0, 9, random.Random(1)) == []
    silent = made(song(lines=()), Wishes(end=20.0, title="Beat"), 5).code
    typed_at = [w.start for line in silent.lines for w in line.words]
    assert len(typed_at) > 20 and set(typed_at) <= set(silent.beats)


def test_brackets_and_colors():
    assert brackets('a(b("(c")[d])') == [(3, 8), (9, 11), (1, 12)]
    colors = painted('if (stay("x"))  // no', "typescript", THEMES["neon"])
    assert colors[0][0] == THEMES["neon"].keyword and colors[4][0] == THEMES["neon"].function and colors[9][0] == THEMES["neon"].string
    assert painted("# oh oh", "python", THEMES["neon"]) == [(THEMES["neon"].comment, True)] * 7
    mine = theme_of("own", "#112233", "#445566", "#778899")
    assert (mine.function, mine.string, mine.keyword) == ("#112233", "#445566", "#778899") and theme_of("gone") is THEMES["neon"]


# Making one


def test_every_new_one_is_different():
    before, seen = [], []
    for seed in range(40):
        settings = made(song(), Wishes(end=30.0, title="Song"), 7000 + seed, before)
        now = make.remembered(before, settings)[-1]
        if before:
            assert all(getattr(now, n) != getattr(before[-1], n) for n in ("language", "skin", "way", "shape"))
        before = make.remembered(before, settings)
        seen.append(tuple(l.code for l in settings.code.lines))
    assert len(set(seen)) == 40 and len(before) == make.LAST
    assert made(song(), Wishes(end=30.0), 5, before) == made(song(), Wishes(end=30.0), 5, before)


def test_what_the_user_chose_stays():
    wishes = Wishes(end=30.0, language="rust", skin="amber", way="drift", shape="grid", size=0.9, amount=0.1, strength=0.2, speed=0.3, blur=0.0, title="Mine", maker="Me", font="Consolas")
    for seed in range(5):
        s = made(song(), wishes, seed, [make.Design("rust", "amber", "drift", "grid")])
        assert (s.code.language, s.skin, s.way, s.shape, s.size, s.amount, s.strength, s.speed, s.blur, s.font) == ("rust", "amber", "drift", "grid", 0.9, 0.1, 0.2, 0.3, 0.0, "Consolas")
        assert file_name(s.code) == "mine.rs"


def test_the_song_decides_with_the_rest():
    glad, sad = (sung("\n".join([text] * 6)) for text in ("love dance party sun", "tears pain goodbye alone"))
    colors = {name: [made(song(lines=lines), Wishes(end=30.0), n).skin for n in range(80)] for name, lines in (("glad", glad), ("sad", sad))}
    assert sum(c in make.GLAD_COLORS for c in colors["glad"]) > sum(c in make.GLAD_COLORS for c in colors["sad"])
    slow = Sung("s", 40, sung(), tuple(n * 0.9 for n in range(40)), (0.2,) * 400)
    fast = Sung("s", 40, sung(), tuple(n * 0.4 for n in range(90)), (0.9,) * 400)
    assert sum(made(slow, Wishes(end=30.0), n).way == "drift" for n in range(60)) > sum(made(fast, Wishes(end=30.0), n).way == "drift" for n in range(60))
    assert np.mean([made(fast, Wishes(end=30.0), n).speed for n in range(20)]) > np.mean([made(slow, Wishes(end=30.0), n).speed for n in range(20)])


def test_the_best_part_is_loud_and_starts_with_a_line():
    lines = sung("\n".join(["quiet words in the verse now"] * 5 + ["this is the loud chorus here"] * 5 + ["and then it ends so slowly"] * 5), start=1.0)
    begin, end = best_part(Sung("s", 50.0, lines, (), tuple(0.9 if 15 < n / 10 < 32 else 0.2 for n in range(500))), 15.0)
    assert 13 < begin < 17 and 12 < end - begin <= 15.1
    assert any(abs(begin + 0.6 - line[0].start) < 0.01 for line in lines) and not any(line[0].start < end < line[-1].end for line in lines)
    assert best_part(song(20.0), 30) == (0.0, 20.0) and best_part(Sung("s", 90.0), 30)[0] == 0


@pytest.mark.parametrize("name, title", [("01 Someone - My Song (Official Video)", "My Song"), ("my_song_lyrics", "my song"), ("[4K] Só Você", "Só Você"), ("99 Luft", "Luft"), ("()", "song")])
def test_the_title_comes_from_the_file(name, title):
    assert title_of(name) == title


def test_the_strong_beat_of_four():
    assert first_of_four([0.2, 0.3, 0.9, 0.2] * 6) == 2 and first_of_four([1.0]) == 0


def test_the_analysis_gives_the_song():
    line = Line(words=(Word(text=" Hey", start=1, end=1.2, sure=0.9), Word(text=" ", start=2, end=2.1, sure=0.9)))
    found = Analysis(sung=Transcript(language="en", asked="auto", model="base", lines=(line,)), beats=(1.0, 2.0), energy=(0.5,))
    assert sung_in("x", 9, found).lines == ((SungWord(text="Hey", start=1, end=1.2),),) and sung_in("x", 9, None) == Sung("x", 9)
    mine = found.model_copy(update={"lyrics": Lyrics(text="Yo", model="base", lines=(Line(words=(Word(text=" Yo", start=1, end=1.2, sure=1),)),))})
    assert sung_in("x", 9, mine).lines[0][0].text == "Yo"


# In the edit

TALL = Format(width=1080, height=1920, fps=30)


def at_of(plan, step=0.5):
    """At which second of the song the code is, for moments of the finished video. None where there is no code."""
    look = Look(Arrangement(plan), plan.format or TALL, lambda _: None)
    return {n * step: (one[0].song if (one := look.struck(round(n * step * 30))) else None) for n in range(int(Arrangement(plan).length / step))}


def test_a_video_of_its_own():
    settings = made(song(), Wishes(begin=5.0, end=25.0, title="x"), 1)
    plan, effect = put(EditPlan(), settings, "new", TALL)
    assert plan.format == TALL and Arrangement(plan).length == 20 and [(c.start, c.end) for c in plan.video] == [(5, 25)]
    assert all(there == pytest.approx(5 + out, abs=0.001) for out, there in at_of(plan).items())
    assert EditPlan.model_validate_json(plan.model_dump_json()) == plan
    assert make.song_edit(plan, "song").id == effect and make.song_edit(plan, "other") is None


def test_the_words_of_a_song_stay_in_the_project(tmp_path, monkeypatch):
    settings = made(song(), Wishes(title="Secret Name", maker="Somebody", extras=1.0), 1)
    plan, effect = put(EditPlan(), settings, "new", TALL)
    media = {"song": MediaItem(id="song", path=tmp_path / "Secret Name.mp3", kind="audio", duration=40, size=1, modified=1)}
    seen = make_view(plan, media, lambda _: [], {"song": Analysis(sung=Transcript(language="en", asked="", model="m", lines=()))})
    said = (seen.text + summary(seen)).lower()
    assert "coding" in said and "text" not in summary(seen) and not any(w in said for w in ("secret", "somebody", "music down", "stay", "broken"))
    monkeypatch.setattr(store, "effects_dir", lambda: tmp_path)
    kept = store.save_own("effect", "Mine", settings.model_dump())
    text = "".join(f.read_text(encoding="utf-8") for f in tmp_path.rglob("*.json"))
    assert text and "Secret" not in text and "Somebody" not in text and "broken" not in text and kept.settings["skin"] == settings.skin
    assert effect_text(settings) == "Coding edit of “Secret Name”" and not settings.without_file("song").code and settings.without_file("film").code


def test_the_code_stays_with_its_song():
    settings = made(song(), Wishes(begin=5.0, end=25.0), 1)
    plan, effect = put(EditPlan(video=(Clip(media_id="film", start=0, end=10),)), settings, "end")
    clip = plan.video[1].id
    order = Arrangement(plan)
    assert span(plan.layers[0], order) == (10, 30) and at_of(plan)[9.5] is None and at_of(plan)[12.0] == pytest.approx(7, abs=0.001)
    trimmed = edits.trim(plan, clip, 8.0, 25.0, 40.0)
    assert at_of(trimmed)[10.0] == pytest.approx(8, abs=0.001) and at_of(trimmed)[20.0] == pytest.approx(18, abs=0.001)
    fast = plan.changed(video=(plan.video[0], plan.video[1].model_copy(update={"settings": plan.video[1].settings.model_copy(update={"speed": 2.0})})))
    assert at_of(fast)[15.0] == pytest.approx(15, abs=0.001)
    turned = plan.changed(video=(plan.video[1], plan.video[0]))
    assert at_of(turned)[0.0] == pytest.approx(5, abs=0.001) and at_of(turned)[21.0] is None
    between = plan.changed(video=(plan.video[1].model_copy(update={"end": 10}), plan.video[0], Clip(media_id="song", start=12, end=20)))
    assert at_of(between)[2.0] == pytest.approx(7, abs=0.001) and at_of(between)[8.0] is None and at_of(between)[16.0] == pytest.approx(13, abs=0.001)


def test_over_a_video():
    settings = made(song(), Wishes(begin=5.0, end=25.0), 1)
    plan, effect = put(EditPlan(video=(Clip(media_id="film", start=0, end=30),)), settings, "over")
    music = next(l for l in plan.layers if l.type == "music")
    assert (music.settings.source_start, music.settings.duck) == (5, 0) and plan.layers[-1].settings.x < 1
    assert at_of(plan)[3.0] == pytest.approx(8, abs=0.001) and at_of(plan)[25.0] is None
    later = plan.changed(layers=tuple(l.model_copy(update={"start": 4, "end": 24}) if l.type == "music" else l for l in plan.layers))
    assert at_of(later)[2.0] is None and at_of(later)[5.0] == pytest.approx(6, abs=0.001)
    alone = plan.changed(layers=tuple(l for l in plan.layers if l.type != "music"))  # without its song there is no code
    assert not songs_of(Arrangement(alone), "song") and not Look(Arrangement(alone), TALL, lambda _: None).struck(90) and span(alone.layers[0], Arrangement(alone)) is None
    assert not edits.drop_media(plan, "song").layers and edits.drop_media(plan, "film").layers


@pytest.mark.parametrize("place", ["new", "end", "over"])
def test_another_version_takes_its_place(place):
    before = EditPlan() if place == "new" else EditPlan(video=(Clip(media_id="film", start=0, end=30),))
    first, second = (made(song(), Wishes(begin=5.0, end=end), seed) for seed, end in ((1, 25.0), (2, 18.0)))
    plan, effect = put(before, first, place, TALL)
    same = changed(plan, effect, made(song(), Wishes(begin=5.0, end=25.0), 3))
    assert same.video == plan.video and len(same.layers) == len(plan.layers) and same != plan
    other = changed(plan, effect, second)
    assert len(other.video) == len(plan.video) and [l.id for l in other.layers] == [l.id for l in plan.layers]
    played = songs_of(Arrangement(other), "song")
    assert len(played) == 1 and played[0].end - played[0].start == pytest.approx(13) and played[0].song(played[0].start) == 5


def test_a_line_can_be_moved():
    lines = [CodeLine(code=" ".join(w.text for w in words), words=words) for words in sung("one two\nthree four\nfive six", start=1.0)]
    later = retimed(lines, 1, lines[1].words[0].start + 0.2)
    assert later[1].words[0].start == pytest.approx(lines[1].words[0].start + 0.2) and later[0] == lines[0] and later[2] == lines[2]
    for to in (0.0, 99.0):
        at = [w.start for line in retimed(lines, 1, to) for w in line.words]
        assert at == sorted(at)
    assert retimed([CodeLine(code="}")], 0, 3) == [CodeLine(code="}")]


# The picture

BLACK = np.zeros((320, 180, 3), np.uint8)


def test_the_same_moment_is_always_the_same_picture(app):
    s = made(song(), Wishes(end=30.0, title="x", maker="y"), 4)
    first = moment(BLACK, s, 8.0, 22.0, 8.0)
    show_of(s.code).way(s.way, 99, 10)
    moment(BLACK, s, 20.0, 10.0, 20.0)
    assert np.array_equal(first, moment(BLACK, s, 8.0, 22.0, 8.0)) and first.max() > 150 and not BLACK.any()
    assert not np.array_equal(first, moment(BLACK, s.model_copy(update={"seed": 77}), 8.0, 22.0, 8.0))


def test_a_letter_comes_exactly_when_it_is_sung(app):
    words = sung("hold on", start=3.0, each=1.0)
    code = CodeSong(end=8, lines=(CodeLine(code="hold(on)", words=words[0]),))
    s = EffectSettings(kind="coding", code=code, way="flat", shape="black", strength=0, speed=0, blur=0, x=1)
    light = [int(moment(BLACK, s, t, 8 - t, t)[:, :, 1].astype(int).sum()) for t in (3.0 - 0.034, 3.0 + 0.001, 4.0 - 0.034, 4.0 + 0.001)]
    row = typed(code).rows[0]
    assert row.times[0] == 3.0 and row.times[5] == 4.0
    assert light[1] > light[0] and light[3] > light[2]


@pytest.mark.parametrize("way", STYLES)
def test_every_camera_shows_the_words_when_they_are_sung(app, way):
    from forgecut.coding.camera import HIGH, onto_screen

    for wide, high in ((180, 320), (320, 180)):
        outside = seen = 0
        for seed in range(6):
            s = made(song(), Wishes(end=30.0, way=way, title="x"), seed)
            show, letter = show_of(s.code), min(wide, high) * (0.03 + 0.074 * s.size)
            road = show.way(way, s.seed, wide / letter)
            for n, row in enumerate(show.typing.rows):
                for first, _ in row.places.values():
                    x, y, w = onto_screen(road.at(row.times[first]), letter, wide, high, 1.7 * s.amount) @ (first + row.line.depth * show.tab, n * HIGH, 1)
                    outside += not (w > 0 and 0 <= x / w <= wide and 0 <= y / w <= high)
                    seen += 1
        assert seen > 200 and outside / seen < 0.02, (way, wide)


def test_words_without_a_song_are_typed_too(app):
    code = from_text("Hello world\n\nthis is mine", 6.0, 3)
    assert [w.text for line in code.lines for w in line.words] == ["Hello", "world", "this", "is", "mine"] and from_text("", 3.0, 0).lines
    s = EffectSettings(kind="coding", text="Hello world", x=0.5)
    gray = np.full((180, 320, 3), 128, np.uint8)
    out = moment(gray, s, 2.0, 4.0)
    assert out[2, 2].max() < 100 and out.max() > 180 and (gray == 128).all()


def test_damaged_settings_draw_something(app):
    s = made(song(), Wishes(end=30.0), 4)
    for change in ({"skin": "gone"}, {"way": "gone"}, {"shape": "gone"}, {"font": "No such font"}, {"code": s.code.model_copy(update={"language": "gone"})}, {"code": CodeSong(end=5)}, {"size": 0, "amount": 1}, {"size": 1, "angle": 90}):
        assert moment(BLACK, s.model_copy(update=change), 3.0, 5.0, 3.0).shape == BLACK.shape
    for t in (-5.0, 0.0, 29.99, 200.0):
        moment(BLACK, s, max(0, t), 1.0, t)
