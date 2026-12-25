"""The mixer with music, sound effects and cleanup, and the tools behind them."""

import subprocess

import numpy as np
import pytest

from forgecut.analysis.result import Analysis, Line, Transcript, Word
from forgecut.core.ffmpeg import tool_command
from forgecut.plan.effects import music_at, set_cleanup, set_layers, sound_at
from forgecut.plan.schema import Clip, ClipSettings, EditPlan, Track, Tracks
from forgecut.plan.timing import Arrangement
from forgecut.render.clean import evenness, without_noise
from forgecut.render.loudness import Meter
from forgecut.render.sound import CEILING, RATE, Extra, Level, Mixer, speech_of, used_media


def tone(seconds, loud=0.2, pitch=440):
    wave = np.sin(2 * np.pi * pitch * np.arange(round(seconds * RATE)) / RATE) * loud * 32767
    return np.repeat(wave.astype(np.int16)[:, None], 2, axis=1)


def flat(seconds, level):
    return np.full((round(seconds * RATE), 2), round(level * 32768), np.int16)


def at(mixer, second):
    return float(mixer.read(round(second * RATE), 1)[0, 0])


@pytest.fixture
def plan():
    return EditPlan(video=(Clip(id="a", media_id="v", start=0, end=5), Clip(id="b", media_id="v", start=6, end=10, settings=ClipSettings(speed=2))))


def test_music_and_effects_are_mixed_in(plan):
    plan, music = music_at(plan, "m", 1, 20)
    plan, sound = sound_at(plan, "s", 5.5, 1)
    plan = set_layers(plan, [music], {"volume": 0.5, "duck": 0, "source_start": 2})
    plan = set_layers(plan, [sound], {"volume": 1})
    sounds = {"v": flat(10, 0), "m": np.concatenate([flat(2, 0.1), flat(20, 0.4)]), "s": flat(1, 0.3)}
    mixer = Mixer(Arrangement(plan), sounds)
    assert at(mixer, 0.9) == 0 and at(mixer, 1.25) == pytest.approx(0.1, abs=0.01) and at(mixer, 3) == pytest.approx(0.2, abs=0.001)
    assert at(mixer, 5.6) == pytest.approx(0.2 + 0.3, abs=0.15) and at(mixer, 6.99) < 0.02  # it fades out where the video ends
    assert used_media(plan) == ["v", "m", "s"]
    quiet = plan.changed(tracks=Tracks(music=Track(hidden=True)))
    assert at(Mixer(Arrangement(quiet), sounds), 3) == 0 and used_media(quiet) == ["v", "s"]
    assert at(Mixer(Arrangement(plan), sounds, music=False), 3) == 0


def test_it_does_not_matter_how_much_is_read_at_once(plan):
    plan, _ = music_at(plan, "m", 0, 20)
    plan, _ = set_cleanup(plan, {})
    rng = np.random.default_rng(1)
    sounds = {"v": (rng.normal(0, 0.3, (10 * RATE, 2)).clip(-1, 1) * 32767).astype(np.int16), "m": tone(20, 0.8)}
    extra = {"v": Extra(sounds["v"] // 2, np.linspace(-5, 5, 100).astype(np.float32), ((1, 2), (6.5, 7)))}
    mixer = Mixer(Arrangement(plan), sounds, extra=extra, level=Level(9))
    whole = mixer.read(0, mixer.length)
    for start, count in ((0, 2400), (12345, 777), (4 * RATE, RATE * 2), (mixer.length - 500, 500)):
        assert np.abs(mixer.read(start, count) - whole[start : start + count]).max() < 1e-4
    assert np.abs(whole).max() <= CEILING + 0.02  # nothing is cut off
    assert not mixer.read(mixer.length, 100).any() and not mixer.read(-200, 100).any()


def test_music_makes_room_for_speech(plan):
    plan, music = music_at(plan, "m", 0, 20)
    plan = set_layers(plan, [music], {"volume": 1, "duck": 0.6, "fade_out": 0})
    sounds, extra = {"v": flat(10, 0), "m": flat(20, 0.2)}, {"v": Extra(speech=((2, 3), (8, 9)))}
    mixer = Mixer(Arrangement(plan), sounds, extra=extra)
    assert at(mixer, 1) == pytest.approx(0.2, abs=0.001) and at(mixer, 2.5) == pytest.approx(0.08, abs=0.001) and at(mixer, 4) == pytest.approx(0.2, abs=0.001)
    assert 0.08 < at(mixer, 1.85) < 0.2 and 0.08 < at(mixer, 3.3) < 0.2
    assert at(mixer, 6.25) == pytest.approx(0.08, abs=0.001)  # the second clip plays twice as fast
    muted = plan.changed(tracks=Tracks(voice=Track(hidden=True)))
    assert at(Mixer(Arrangement(muted), sounds, extra=extra), 2.5) == pytest.approx(0.2, abs=0.001)


def test_when_someone_speaks():
    def word(a, b):
        return Word(text=" x", start=a, end=b, sure=1)

    text = Transcript(language="en", asked="auto", model="x", lines=(Line(words=(word(1, 1.5), word(1.6, 2))), Line(words=(word(2.5, 3), word(4, 5)))))
    assert speech_of(Analysis(transcript=text)) == ((1, 3), (4, 5)) and speech_of(None) == () and speech_of(Analysis()) == ()


def test_the_finished_video_is_as_loud_as_asked(plan):
    plan, cleanup = set_cleanup(plan, {"noise": 0, "even": 0, "loudness": -14})
    sounds = {"v": tone(10, 0.05)}
    level = Level()
    mixer = Mixer(Arrangement(plan), sounds, level=level)
    level.db = mixer.wanted_level()
    meter = Meter()
    meter.feed(mixer.read(0, mixer.length))
    assert meter.loudness() == pytest.approx(-14, abs=0.2) and level.db > 5
    assert Mixer(Arrangement(set_layers(plan, [cleanup], {"loudness": None})), sounds, level=level).wanted_level() == 0
    assert Mixer(Arrangement(plan), {}).wanted_level() == 0 and mixer.wanted_level(lambda: True) is None


def test_our_meter_agrees_with_ffmpeg():
    rng, t = np.random.default_rng(3), np.arange(RATE * 6) / RATE
    sound = ((np.sin(2 * np.pi * 440 * t) * 0.2 * (np.sin(t * 2) > 0) + rng.normal(0, 0.02, len(t)))[:, None] * np.array([1, 0.5])).astype(np.float32)
    meter = Meter()
    for start in range(0, len(sound), 7001):
        meter.feed(sound[start : start + 7001])
    args = ["-hide_banner", "-f", "f32le", "-ar", "48000", "-ac", "2", "-i", "pipe:0", "-af", "ebur128", "-f", "null", "-"]
    said = subprocess.run(tool_command("ffmpeg", args), input=sound.tobytes(), capture_output=True).stderr.decode()
    theirs = float([l for l in said.splitlines() if "I:" in l][-1].split()[1])
    assert meter.loudness() == pytest.approx(theirs, abs=0.15)


def speechlike(seconds, seed=1):
    """Tones that come and go, like syllables, with a pause of a second after every two."""
    t = np.arange(round(seconds * RATE)) / RATE
    wave = sum(np.sin(2 * np.pi * 150 * n * t) / n for n in range(1, 12)) * (0.5 + 0.5 * np.sin(2 * np.pi * 4 * t)) * (t % 3 < 2) * 0.12
    return np.repeat((wave * 32767).astype(np.int16)[:, None], 2, axis=1)


def loud(samples):
    return 10 * np.log10((samples.astype(float) ** 2).mean() + 1e-9)


def test_noise_goes_and_speech_stays():
    voice = speechlike(12)
    noise = np.random.default_rng(2).normal(0, 200, voice.shape)
    dirty = (voice + noise).clip(-32768, 32767).astype(np.int16)
    clean = np.concatenate(list(without_noise(dirty)))
    pause, talk = (slice(round(a * RATE), round(b * RATE)) for a, b in ((5.2, 5.8), (6.2, 7.8)))
    assert clean.shape == dirty.shape
    assert loud(clean[pause]) < loud(dirty[pause]) - 15 and loud(clean[talk] - voice[talk].astype(float)) < loud(noise[talk]) - 3
    assert loud(clean[talk]) == pytest.approx(loud(voice[talk]), abs=0.7)


def test_what_has_no_noise_stays_the_same():
    for sound in (tone(5), flat(3, 0), np.zeros((100, 2), np.int16), speechlike(7)):
        clean = np.concatenate([np.zeros((0, 2), np.int16), *without_noise(sound)])
        assert clean.shape == sound.shape and np.abs(clean.astype(int) - sound).max() <= (3 if len(sound) != 7 * RATE else 900)


def test_quiet_speech_comes_up_and_pauses_do_not():
    meter, voice = Meter(), speechlike(24).astype(np.float32) / 32768
    voice[12 * RATE :] *= 0.4
    meter.feed(voice)
    levels = evenness(meter.tenths)
    assert len(levels) == 240 and levels[180:230].mean() - levels[10:110].mean() == pytest.approx(8, abs=1.2)
    assert np.abs(np.diff(levels)).max() < 1.6 and np.abs(levels).max() <= 9.01
    assert not evenness(np.zeros(50)).any() and len(evenness(np.zeros(0))) == 1
