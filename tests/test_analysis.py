"""Analysis: silences, scenes, words, the PC check, and the window around them.
The speech models themselves are too big for tests, and downloads are faked."""

import hashlib
import io
import shutil
import urllib.error
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forgecut.analysis import analyzer as analyzer_module
from forgecut.analysis import models, result, speech
from forgecut.analysis.analyzer import Analyzer
from forgecut.analysis.models import AnalysisError, download, find_model, recommend, uses_card
from forgecut.analysis.result import Analysis, Line, Sound, Span, Transcript, Word
from forgecut.analysis.scenes import find_scenes
from forgecut.analysis.sound import RATE, find_silences, read_sound
from forgecut.analysis.worker import Job, needed
from forgecut.core.ffmpeg import FFmpegError, run_tool, stream_tool
from forgecut.core.pc import GB, PC, Card, check_pc, preview_for
from forgecut.core.process import python_exe
from forgecut.media.probe import probe
from forgecut.ui import pc_check

from .test_window import add, pause, wait, window  # noqa: F401

FAKE = str(Path(__file__).with_name("fake_worker.py"))
RTX = Card("NVIDIA GeForce RTX 3050", 4 * GB)


def nothing(_done):
    pass


def spans(found):
    return [(round(s.start, 1), round(s.end, 1)) for s in found]


# Silences


def talk(*parts, noise=0.001):
    """(seconds, loudness) one after another, over a background noise."""
    made = [np.sin(np.arange(int(s * RATE)) * 0.1) * loud for s, loud in parts]
    sound = np.concatenate(made) + np.random.default_rng(1).normal(0, noise, sum(map(len, made)))
    return (sound.clip(-1, 1) * 32767).astype(np.int16)


@pytest.mark.parametrize("loud, noise", [(0.5, 0.0), (0.5, 0.001), (0.3, 0.03), (0.02, 0.0005)])
def test_silences_are_found_in_clean_noisy_and_quiet_recordings(loud, noise):
    sound = talk((2, loud), (1, 0), (2, loud), (0.2, 0), (1, loud), (1.5, 0), noise=noise)
    assert spans(find_silences(sound, 7.7)) == [(2, 3), (6.2, 7.7)]  # 0.2 s is a normal pause


def test_a_click_does_not_end_a_silence():
    assert spans(find_silences(talk((1, 0.5), (1, 0), (0.03, 0.4), (1, 0), (1, 0.5)), 4.03)) == [(1, 3)]


def test_music_without_pauses_has_no_silence():
    assert find_silences(talk((5, 0.4)), 5) == ()


def test_a_file_with_silent_sound_is_one_silence():
    assert spans(find_silences(np.zeros(3 * RATE, np.int16), 3)) == [(0, 3)]
    assert spans(find_silences(np.zeros(0, np.int16), 3)) == [(0, 3)]


def test_silence_goes_on_when_the_picture_is_longer_than_the_sound():
    assert spans(find_silences(talk((2, 0.5), (0.2, 0)), 4)) == [(2, 4)]
    assert spans(find_silences(talk((2, 0.5)), 4)) == [(2, 4)]


def test_sound_that_starts_late_keeps_its_time(tmp_path):
    file = tmp_path / "late & 100%.mp4"
    run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "color=s=64x64:r=10:d=3", "-itsoffset", "1.5", "-f", "lavfi", "-i", "sine=d=1.5", "-c:v", "libx264", "-c:a", "aac", file])
    item = probe(file)
    samples, sound = read_sound(file, item.duration, nothing)
    assert spans(sound.silences)[0] == (0, 1.5)
    assert abs(len(samples) / RATE - 3) < 0.1 and -30 < sound.loudness < -5 and sound.peak < 0


def test_a_tool_that_fails_says_why(tmp_path):
    with pytest.raises(FFmpegError, match="nope"):
        list(stream_tool("ffmpeg", ["-v", "error", "-i", tmp_path / "nope.mp4", "-f", "null", "-"], 100))


# Scenes


def test_scene_changes_are_found_at_the_right_time(tmp_path):
    file = tmp_path / "three scenes.mp4"
    graph = "[0][1][2]concat=n=3,format=yuv420p"
    parts = [a for s in ("testsrc2=s=240x320:r=30:d=2", "smptebars=s=240x320:r=30:d=1.5", "mandelbrot=s=240x320:r=30") for a in ("-f", "lavfi", "-i", s)]
    run_tool("ffmpeg", ["-v", "error", *parts, "-filter_complex", graph, "-t", "5", "-c:v", "libx264", "-preset", "ultrafast", file])
    seen = []
    cuts, motion, black = find_scenes(probe(file), seen.append)
    assert cuts == (2.0, 3.5)
    assert min(motion[:8]) > 1 and max(motion[8:14]) < 0.1 and min(motion[15:19]) > 0.1  # the color bars in the middle stand still
    assert seen[0] == 0 and seen == sorted(seen) and seen[-1] <= 1


@pytest.mark.parametrize("name", ["phone.mp4", "variable.mp4", "no length.webm"])
def test_one_scene_has_no_cuts(clips, name):
    assert find_scenes(probe(clips / name), nothing)[0] == ()


# Words


def word(text, start, end):
    return Word(text=text, start=start, end=end, sure=1)


def test_word_edges_move_out_of_silences():
    quiet = (Span(start=1, end=2), Span(start=3, end=3.3))
    words = [word(" a", 0.5, 1.2), word(" b", 1.4, 2.5), word(" c", 2.5, 3.0), word(" d", 3.05, 3.2), word(" e", 3.1, 3.1), word(" f", 4, 4)]
    fitted = [(w.start, w.end) for w in speech.fit_to_sound(words, quiet)]
    assert fitted[:4] == [(0.5, 1), (2, 2.5), (2.5, 3.0), (3.05, 3.2)]  # a word that is all quiet stays
    assert all(end > start for start, end in fitted)


def test_a_word_across_a_silence_keeps_its_longer_side():
    quiet = (Span(start=1, end=2),)
    assert [(w.start, w.end) for w in speech.fit_to_sound([word("a", 0.9, 2.6), word("b", 0.2, 2.1)], quiet)] == [(2, 2.6), (0.2, 1)]


def test_lines_break_at_sentences_and_pauses():
    words = [word(" Hi", 0, 0.2), word(" there.", 0.2, 0.5), word(" So", 0.6, 0.8), word(" um", 2, 2.2), *(word(" yes", 2.2 + n / 10, 2.3 + n / 10) for n in range(40))]
    lines = speech.make_lines(words)
    assert [line.text for line in lines[:2]] == ["Hi there.", "So"]
    assert all(len(line.text) <= speech.LONG_LINE for line in lines) and sum(len(line.words) for line in lines) == len(words)
    assert speech.make_lines([]) == ()


def test_the_processor_takes_over_when_the_graphics_card_fails(monkeypatch, tmp_path):
    used = []

    def listen(sound, model, language, device, kind, progress):
        used.append(device)
        if device == "cuda":
            raise RuntimeError("CUDA failed with error out of memory")
        return "tl", [word(" Kumusta", 0, 0.5)]

    monkeypatch.setattr(speech, "_listen", listen)
    monkeypatch.setattr(speech, "gpu_folders", lambda: [tmp_path])
    text = speech.write_down(talk((1, 0.5)), find_model("base"), "auto", True, nothing)
    assert used == ["cuda", "cpu"]
    assert (text.language, text.asked, text.model, text.lines[0].text) == ("tl", "auto", "base", "Kumusta")
    used.clear()
    speech.write_down(talk((1, 0.5)), find_model("base"), "auto", False, nothing)
    assert used == ["cpu"]


def test_only_big_models_get_an_example_sentence(monkeypatch):
    """Measured: with one, the small models lose or repeat sentences. Without one, the big ones stop writing punctuation."""
    asked = []

    class Whisper:
        def __init__(self, *_args, **_options):
            pass

        def detect_language(self, *_args, **_options):
            return "tl", 0.9, []

        def transcribe(self, _sound, **options):
            asked.append((options["language"], bool(options["initial_prompt"])))
            return [], None

    monkeypatch.setattr("faster_whisper.WhisperModel", Whisper)
    for model in models.MODELS:
        speech.write_down(talk((1, 0.5)), model, "auto", False, nothing)
    speech.write_down(talk((1, 0.5)), find_model("turbo"), "ja", False, nothing)
    assert asked == [("tl", False), ("tl", False), ("tl", True), ("tl", True), ("ja", False)]


# Getting a speech model

DATA = b"model" * 1000


class Answer(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status = status


@pytest.fixture
def web(monkeypatch):
    """A stand-in for the website. Its `asked` lists (file, first byte)."""
    def open_file(model, name, start=0):
        web.asked.append((name, start))
        if web.offline:
            raise urllib.error.URLError("no internet")
        data = web.data if name == "model.bin" else b"{}"
        return Answer(data[start:], 206) if start and web.resumes else Answer(data)

    web = open_file
    web.asked, web.offline, web.data, web.resumes = [], False, DATA, True
    monkeypatch.setattr(models, "_open", open_file)
    return web


@pytest.fixture
def model():
    return replace(find_model("base"), size=len(DATA), sha256=hashlib.sha256(DATA).hexdigest())


def test_a_model_is_downloaded_once(web, model):
    seen = []
    download(model, seen.append)
    assert model.ready and seen[-1] == 1 and (model.folder / "model.bin").read_bytes() == DATA
    web.asked.clear()
    download(model, nothing)
    assert web.asked == []


@pytest.mark.parametrize("resumes", [True, False])
def test_a_stopped_download_goes_on(web, model, resumes):
    model.folder.mkdir(parents=True)
    (model.folder / "model.bin.part").write_bytes(DATA[:2000])
    web.resumes = resumes
    download(model, nothing)
    assert ("model.bin", 2000) in web.asked and (model.folder / "model.bin").read_bytes() == DATA


def test_a_damaged_model_is_refused(web, model):
    web.data = b"x" * len(DATA)
    with pytest.raises(AnalysisError, match="damaged"):
        download(model, nothing)
    assert not model.ready and not (model.folder / "model.bin.part").exists()


def test_a_download_that_breaks_off_keeps_what_it_has(web, model):
    web.data = DATA[:3000]
    with pytest.raises(AnalysisError, match="Check your internet"):
        download(model, nothing)
    assert (model.folder / "model.bin.part").stat().st_size == 3000


def test_no_internet_and_no_space_are_explained(web, model):
    web.offline = True
    with pytest.raises(AnalysisError, match="Check your internet"):
        download(model, nothing)
    with pytest.raises(AnalysisError, match="free space"):
        download(replace(model, size=10**16), nothing)


# The PC check


@pytest.mark.parametrize("cores, memory, cards, card, best", [
    (8, 16, (RTX,), True, "turbo"),
    (8, 16, (Card("NVIDIA GeForce MX150", 2 * GB),), True, "small"),
    (8, 16, (RTX,), False, "small"),  # NVIDIA's libraries are not installed
    (4, 8, (), False, "base"),
    (8, 4, (), False, "base"),
])
def test_the_speech_model_suits_the_pc(cores, memory, cards, card, best):
    assert recommend(PC("CPU", cores, memory * GB, cards), card).id == best


def test_only_a_usable_nvidia_card_counts(monkeypatch, tmp_path):
    monkeypatch.setattr(models, "gpu_folders", lambda: [tmp_path])
    assert uses_card(PC("CPU", 8, 16 * GB, (RTX,)))
    assert not uses_card(PC("CPU", 8, 16 * GB, (Card("AMD Radeon", 8 * GB),)))
    assert not uses_card(PC("CPU", 8, 16 * GB, (Card("NVIDIA GT 710", 1 * GB),)))
    monkeypatch.setattr(models, "gpu_folders", list)
    assert not uses_card(PC("CPU", 8, 16 * GB, (RTX,)))


def test_the_preview_quality_suits_the_pc():
    assert preview_for(PC("CPU", 8, 16 * GB, (RTX,))) == "1080"
    assert preview_for(PC("CPU", 8, 16 * GB, ())) == "720"
    assert preview_for(PC("CPU", 2, 4 * GB, ())) == "540"


def test_this_pc_can_be_read():
    pc = check_pc()
    assert pc.cores >= 1 and pc.memory > GB and pc.cpu


def test_a_full_windows_drive_is_mentioned(monkeypatch):
    space = {}
    monkeypatch.setattr(pc_check.shutil, "disk_usage", lambda place: space["C" if str(place) == "C:\\" else "D"])
    monkeypatch.setenv("SystemDrive", "C:")
    space |= {"C": SimpleNamespace(free=100 * GB), "D": SimpleNamespace(free=300 * GB)}
    assert "full" not in pc_check.free_space() and "300.0 GB" in pc_check.free_space()
    space["C"] = SimpleNamespace(free=GB)
    assert "1.0 GB on C:, which is almost full" in pc_check.free_space()


# Keeping the results

FOUND = Analysis(
    sound=Sound(silences=(Span(start=1, end=2),), loudness=-18.5, peak=-1), cuts=(3.2,), motion=(1.5, 0), black=(), faces=(),
    transcript=Transcript(language="tl", asked="auto", model="base", lines=(Line(words=(word(" Kumusta", 0, 1),)),)),
)  # fmt: skip


def test_results_follow_the_file_when_it_is_moved(clips, tmp_path):
    file = clips / "silent.mp4"
    result.save(result.file_key(file), FOUND)
    moved = shutil.copy(file, tmp_path / "another name.mp4")
    assert result.load(result.file_key(moved)) == FOUND
    assert result.load(result.file_key(clips / "song.mp3")) == Analysis()


def test_damaged_or_old_results_are_made_again(clips):
    key = result.file_key(clips / "silent.mp4")
    result.save(key, FOUND.model_copy(update={"version": 0}))
    assert result.load(key) == Analysis()
    (result.analysis_dir() / f"{key}.json").write_text('{"version": 1, "sound": 5}')
    assert result.load(key) == Analysis()


def test_only_what_is_missing_is_done(clips, monkeypatch):
    def parts(name, found, model="base", language="auto"):
        return needed(Job(item=probe(clips / name), model=model, language=language, card=False), found)

    monkeypatch.setattr(models.SpeechModel, "ready", True)
    video, music, silent = "normal's [1].mp4", "song.mp3", "silent.mp4"
    assert parts(video, Analysis()) == ["sound", "scenes", "faces", "speech", "beats"]
    assert parts(video, FOUND) == []
    assert parts(video, FOUND, model="small") == parts(video, FOUND, language="en") == ["sound", "speech"]
    assert parts(music, Analysis()) == parts(music, Analysis(motion=(1,))) == ["sound", "speech", "beats"]
    assert parts(music, FOUND) == ["sound", "beats"] and parts(music, FOUND.model_copy(update={"beats": ()})) == []
    assert parts(video, FOUND.model_copy(update={"motion": None})) == parts(video, FOUND.model_copy(update={"black": None})) == ["scenes"]
    no_words = FOUND.transcript.model_copy(update={"lines": ()})
    assert parts(video, FOUND.model_copy(update={"transcript": no_words})) == ["sound", "beats"]
    assert parts(silent, Analysis()) == ["scenes", "faces"] and parts(video, FOUND.model_copy(update={"faces": None})) == ["faces"]
    song = Job(item=probe(clips / music), model="", language="", card=False, music=True)
    assert needed(song, Analysis()) == ["sound", "beats"] and needed(song, Analysis(sound=FOUND.sound, beats=())) == []
    monkeypatch.setattr(models.SpeechModel, "ready", False)
    assert parts(music, Analysis()) == ["sound", "model", "speech", "beats"]


# The queue and the window


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Choose what the stand-in does with `fake.mode`; `fake.jobs()` tells what it was asked."""
    class Fake:
        mode = "good"
        note = tmp_path / "note"

        def jobs(self):
            return self.note.read_text(encoding="utf-8").splitlines() if self.note.exists() else []

    fake = Fake()
    monkeypatch.setattr(analyzer_module, "worker_command", lambda job: [python_exe(), "-X", "utf8", FAKE, fake.mode, str(fake.note), job.model_dump_json()])
    monkeypatch.setenv("PYTHONPATH", str(analyzer_module.app_dir()))
    return fake


@pytest.fixture
def analyzer(app, fake):  # noqa: F811
    analyzer = Analyzer()
    analyzer.errors = []
    analyzer.failed.connect(lambda media_id, message: analyzer.errors.append(message))
    yield analyzer
    analyzer.close()


def test_files_are_analyzed_one_after_another(analyzer, fake, clips):
    items = [probe(clips / name) for name in ("silent.mp4", "song.mp3")]
    for item in items:
        analyzer.analyze(item, "base", "auto", False)
    analyzer.analyze(items[0], "base", "auto", False)  # a second click changes nothing
    assert analyzer.work(items[0].id).run and not analyzer.work(items[1].id).run
    wait(lambda: not analyzer.queue)
    assert [analyzer.result(i.id).transcript.lines[0].text for i in items] == ["Hello there."] * 2
    assert len(fake.jobs()) == 2 and analyzer.errors == []


def test_cancel_keeps_the_parts_that_were_done(analyzer, fake, clips):
    fake.mode = "slow"
    item = probe(clips / "silent.mp4")
    analyzer.analyze(item, "base", "auto", False)
    wait(lambda: analyzer.work(item.id).step == "scenes" and list(result.analysis_dir().glob("*.json")))
    assert analyzer.work(item.id).done == 0.5
    analyzer.cancel(item.id)
    assert not analyzer.queue
    wait(lambda: analyzer.result(item.id))
    assert analyzer.result(item.id).cuts == (1.0,) and analyzer.result(item.id).transcript is None and analyzer.errors == []


def test_a_problem_is_explained(analyzer, fake, clips):
    fake.mode = "error"
    analyzer.analyze(probe(clips / "silent.mp4"), "base", "auto", True)
    wait(lambda: not analyzer.queue)
    assert analyzer.errors == ["The speech model could not be downloaded."] and len(fake.jobs()) == 1


def test_a_crash_is_tried_again_without_the_graphics_card(analyzer, fake, clips):
    fake.mode = "crash"
    item = probe(clips / "silent.mp4")
    analyzer.analyze(item, "base", "auto", True)
    wait(lambda: not analyzer.queue)
    assert [job[-4:] for job in fake.jobs()] == ["True", "alse"] and analyzer.errors == [] and analyzer.result(item.id).transcript
    fake.mode = "always crash"
    analyzer.analyze(item, "base", "auto", True)
    wait(lambda: not analyzer.queue)
    assert len(analyzer.errors) == 1 and "log" in analyzer.errors[0] and len(fake.jobs()) == 4


def test_results_of_a_replaced_file_are_ignored(analyzer, clips):
    old, new = probe(clips / "silent.mp4"), probe(clips / "song.mp3")
    new = new.model_copy(update={"id": old.id})
    analyzer.look(old)
    analyzer.forget(old.id)
    analyzer._results_arrived(old, FOUND)
    assert analyzer.result(old.id) is None
    analyzer.look(new)
    analyzer._results_arrived(old, FOUND)
    wait(lambda: analyzer.result(new.id) is not None)
    assert analyzer.result(new.id) == Analysis()


def test_the_real_worker_reads_a_silent_video(app, clips):  # noqa: F811
    """No speech, so no model is needed."""
    analyzer, item = Analyzer(), probe(clips / "silent.mp4")
    analyzer.analyze(item, "base", "auto", False)
    wait(lambda: not analyzer.queue, 30)
    assert analyzer.result(item.id).cuts == () and len(analyzer.result(item.id).motion) == 9
    analyzer.close()


def test_analyze_and_click_the_results(window, fake, clips):  # noqa: F811
    add(window, clips / "normal's [1].mp4")
    panel = window.side.analysis
    window.side.tabs.setCurrentWidget(panel)
    wait(lambda: panel.currentIndex() == panel.START)
    panel.start_language.choose("tl")
    QTest.mouseClick(panel.start_button, Qt.MouseButton.LeftButton)
    assert panel.currentIndex() == panel.BUSY and window.library.current().note
    wait(lambda: panel.currentIndex() == panel.RESULTS)
    assert fake.jobs() == [f"normal's [1].mp4|{window.choices.model.id}|tl|{window.choices.card}"]
    assert not window.library.current().note and window.settings.get("speech_language") == "tl"
    assert [text for _, text in panel.list.rows.rows] == ["Hello there.", "Bye"]
    assert window.preview.seek_bar._cuts == [1.0] and window.preview.seek_bar._silences == [(0.5, 1.1)]
    wait(lambda: window.preview._loaded)
    panel.list.clicked.emit(panel.list.rows.index(1))
    assert window.preview.seek_bar.value() == 1200 and panel.list.rows.playing == 1
    panel.segments.button(1).click()
    assert [text for _, text in panel.list.rows.rows] == ["Scene 1, 1.0 s", "Scene 2, 1.0 s"]
    panel.segments.button(2).click()
    assert [text for _, text in panel.list.rows.rows] == ["0.6 s of silence"]


def test_listening_again_needs_another_language_or_model(window, fake, clips):  # noqa: F811
    add(window, clips / "normal's [1].mp4")
    panel = window.side.analysis
    window.analyze_selected()
    wait(lambda: panel.currentIndex() == panel.RESULTS)
    assert not panel.again_button.isEnabled()
    panel.again_language.choose("en")
    assert panel.again_button.isEnabled()
    panel.again_button.click()
    wait(lambda: not window.analyzer.queue)
    assert not panel.again_button.isEnabled() and len(fake.jobs()) == 2
    window.open_pc_check()
    other = next(m.id for m in models.MODELS if m is not window.choices.model)
    window.pc_check.models.setCurrentIndex(window.pc_check.models.findData(other))
    assert panel.again_button.isEnabled() and window.choices.model.id == other
    window.pc_check.accept()


def test_results_are_there_when_the_file_is_added_again(window, fake, clips):  # noqa: F811
    result.save(result.file_key(clips / "normal's [1].mp4"), FOUND)
    add(window, clips / "normal's [1].mp4")
    panel = window.side.analysis
    wait(lambda: panel.currentIndex() == panel.RESULTS)
    assert "Tagalog" in panel._summary.text() and fake.jobs() == []


def test_a_failed_analysis_shows_why_and_what_was_found(window, fake, clips):  # noqa: F811
    fake.mode = "error"
    add(window, clips / "normal's [1].mp4")
    panel = window.side.analysis
    window.analyze_selected()
    wait(lambda: not window.analyzer.queue)
    assert "downloaded" in panel.notice.text() and not panel.notice.isHidden()
    assert panel.currentIndex() == panel.RESULTS and panel.again_button.text() == "Finish" and panel.again_button.isEnabled()


def test_removing_a_file_stops_its_analysis(window, fake, clips):  # noqa: F811
    fake.mode = "slow"
    add(window, clips / "normal's [1].mp4")
    window.analyze_selected()
    wait(lambda: window.analyzer.queue[0].step)
    window.remove_media(window.project.media[0])
    assert not window.analyzer.queue
    pause(0.1)
    assert window.side.analysis.currentIndex() == window.side.analysis.EMPTY


def test_the_pc_check_opens_once_and_remembers_only_changes(window):  # noqa: F811
    window.first_run_check()
    assert window.pc_check.isVisible()
    window.pc_check.previews.setCurrentIndex(window.pc_check.previews.findData("540"))
    assert window.choices.preview == "540" and window.settings.get("speech_model") is None
    window.pc_check.previews.setCurrentIndex(window.pc_check.previews.findData(window.choices.best_preview))
    assert window.settings.get("preview_quality") is None
    window.pc_check.accept()
    window.first_run_check()
    assert not window.pc_check.isVisible()
