"""Templates of documentaries: the ones of the app, the user's own, files of others, and getting the natural voices."""

import hashlib
import io
import json
import threading
import zipfile
from dataclasses import fields, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
from PySide6.QtWidgets import QFileDialog

from forgecut.core.paths import documentaries_dir
from forgecut.documentary import getting, sample, template as templates, voice
from forgecut.documentary.director import KINDS, LOOKS, Design, beats_of, parts_of, seen_on, storyboard
from forgecut.documentary.facts import facts_of
from forgecut.documentary.make import Wishes, design_of
from forgecut.documentary.template import FINE, OWN, PRESETS, STYLE, Template, TemplateError, all_templates, bring, delete_own, read, save_own, write
from forgecut.documentary.voice import KNOWN, VoiceError
from forgecut.plan.schema import Format
from forgecut.ui import documentary as documentary_module
from forgecut.ui.templates import FREE

from .test_window import pause, wait, window  # noqa: F401

TALL = Format(width=1080, height=1920, fps=30)
READY = sorted(PRESETS.glob("*.json"))


@pytest.fixture(autouse=True)
def nothing_of_mine():
    yield
    for file in documentaries_dir().glob("*"):
        file.unlink()


# --- the ones that come with the app ---


def test_every_template_of_the_app_can_be_used(app):
    found = {t.id: t for t in all_templates()}
    assert len(READY) >= 8 and set(found) == {f.stem for f in READY} and len({t.name for t in found.values()}) == len(found)
    for one in found.values():
        raw = json.loads((PRESETS / f"{one.id}.json").read_text(encoding="utf-8"))
        assert set(raw) <= set(Template.model_fields), one.id  # no word is written wrong
        assert one.about and one.text and one.look and (one.voice in KNOWN or one.voice == "silent"), one.id


@pytest.mark.parametrize("file", READY, ids=lambda f: f.stem)
def test_the_example_shows_what_the_template_is_good_at(app, file):
    one = read(file)
    beats, length = sample.beats_in(one.text)
    scenes = storyboard(beats, length, 3, often=one.often, never=one.never)
    kinds = [s.kind for s in scenes]
    assert kinds[0] == "chapter" and len(set(kinds)) >= 4 and set(kinds) & set(one.often) and not set(kinds) & set(one.never)


def test_every_card_has_a_picture_of_its_own(app):
    small = {t.id: sample.card(t, 160, 90) for t in (FREE, *all_templates())}
    assert all(p.shape == (90, 160, 3) and p.std() > 8 for p in small.values())
    names = list(small)
    for n, a in enumerate(names):
        for b in names[n + 1 :]:
            assert np.abs(small[a].astype(int) - small[b]).mean() > 6, (a, b)
    assert np.array_equal(small["history"], sample.card(read(PRESETS / "history.json"), 160, 90))


def test_a_template_says_everything_that_wishes_can_say():
    assert set(STYLE) == {f.name for f in fields(Wishes)} - {"seed", "title", "source"} and set(FINE) < set(STYLE)
    one = Template(name="x", look="old", page="#112233", font="Georgia", often=("map",), captions=False)
    wishes = one.wishes(7, "T", "S")
    assert (wishes.seed, wishes.title, wishes.source, wishes.look, wishes.page, wishes.font, wishes.often, wishes.captions) == (7, "T", "S", "old", "#112233", "Georgia", ("map",), False)


# --- what it changes ---


def test_colors_letters_and_maps_of_a_template_are_seen(app):
    wishes = Wishes(3, look="paper", page="#102040", other="#F0E0D0", land="#00FF80", map="blue", font="Georgia", pattern="dots", print="two")
    design = design_of(wishes, TALL)
    assert design.of.page == "#102040" and design.of.dark and design.of.map == "blue" and (design.pattern, design.print) == ("dots", "two")
    beats, length = sample.beats_in("The islands\n\nThe Philippines has many islands. In 1950 there were 20 ships, in 2000 there were 50, and in 2020 there were 90.")
    parts = [p for s in storyboard(beats, length, 3) for p in parts_of(s, design)]
    of = {p.kind: p.settings for p in parts}
    assert of["doc_map"]["color"] == "#00FF80" and of["doc_map"]["skin"] == "blue" and all(p.settings["font"] == "Georgia" for p in parts if p.kind == "doc_chapter")
    assert {p.settings["color"] for p in parts if p.kind == "doc_page"} <= {"#102040", "#F0E0D0"}
    assert "font" not in of.get("doc_headline", {})  # this looks like print, always


def test_scenes_that_are_wanted_come_more_often_and_others_never():
    text = "In 1903, Marie Curie won a prize in Paris. In 1911, Marie Curie won it again in Stockholm. About 20% of the people came by train to Lyon."
    beats, length = sample.beats_in(text)
    kinds = lambda **k: [s.kind for s in storyboard(beats, length, 1, **k)]  # noqa: E731
    assert "map" in kinds() and "map" not in kinds(never=("map",)) and kinds(often=("year",)).count("year") > kinds().count("year")
    assert set(kinds(never=tuple(k for k in KINDS if k != "speaker"))) == {"words"}


@pytest.mark.parametrize("ground", ("#FFFFFF", "#000000", "#EFE6D8", "#1B1620", "#808080"))
def test_the_strong_color_can_always_be_seen(ground):
    from forgecut.documentary.director import _light

    for color in ("#FFFFFF", "#000000", "#E9C15A", "#1F6FEB", "#777777", ground):
        a, b = sorted((_light(seen_on(color, ground)), _light(ground)))
        assert (b + 0.05) / (a + 0.05) >= 1.9
    assert seen_on("#E0342B", "#F1ECE2") == "#E0342B" and Design().strong == LOOKS["paper"].accent


def test_mountains_and_prizes_are_no_people():
    for text in ("Mount Fuji is very high.", "She won the Nobel Prize in 1903.", "Lake Victoria is large.", "They closed the Brooklyn Bridge."):
        assert not facts_of(beats_of([sample.beats_in(text)[0][0].words], [0.0])[0].words).people, text
    assert facts_of(sample.beats_in("Later, Marie Curie moved.")[0][0].words).people


# --- the user's own ---


def test_an_own_template_is_kept_replaced_and_deleted():
    one = save_own(Template(name="x", look="blue", text="Hello."), "  My   stories ", "About us")
    assert one.id == "my_my_stories" and one.name == "My stories" and all_templates()[-1] == one and one.text == "Hello."
    again = save_own(one.model_copy(update={"look": "old"}), "My stories")
    assert again.id == one.id and [t.look for t in all_templates() if t.id == one.id] == ["old"]
    assert save_own(one, "Kwento ñ").id.startswith(OWN) and save_own(one, "日本").id.startswith(OWN + "template_")
    with pytest.raises(TemplateError):
        save_own(one, "   ")
    delete_own(one.id)
    delete_own("explainer")
    delete_own("my_../../x")
    assert one.id not in {t.id for t in all_templates()} and "explainer" in {t.id for t in all_templates()}


def test_a_file_can_be_shared_and_never_replaces_another(tmp_path):
    mine = save_own(read(PRESETS / "life.json"), "Heroes", "From my town")
    write(mine, tmp_path / "Heroes.json")
    shared = json.loads((tmp_path / "Heroes.json").read_text(encoding="utf-8"))
    assert set(shared) <= set(Template.model_fields) and not any("\\" in str(v) or ":/" in str(v) for v in shared.values())  # no folders of the user
    theirs = bring(tmp_path / "Heroes.json")
    assert theirs.name == "Heroes 2" and theirs.about == "From my town" and theirs.id != mine.id and theirs.wishes() == mine.wishes()
    write(read(PRESETS / "life.json"), tmp_path / "x.json")
    assert bring(tmp_path / "x.json").id.startswith(OWN)  # one of the app becomes an own one too


@pytest.mark.parametrize("content", (
    b"", b"not json", b"[1, 2]", b"{}", b'{"name": ""}', b'{"name": "a", "look": "nothing"}', b'{"name": "a", "page": "red"}', b'{"name": "a", "page": "#FF00000; }"}', b'{"name": "a", "speed": 90}',
    b'{"name": "a", "speed": NaN}', b'{"name": "a", "often": ["../x"]}', b'{"name": "a", "id": "../../x"}', b'{"name": "a", "shape": "1:1000"}', b'{"name": "a", "map": "C:/x.png"}', b"\xff\xfe\x00", b'{"name": "' + b"a" * 300_000 + b'"}',
    b'{"name": "a", "text": "' + b"a" * 30_000 + b'"}', b"[" * 5000,
), ids=range(18))  # fmt: skip
def test_a_file_that_is_no_template_is_refused(tmp_path, content):
    file = tmp_path / "other.json"
    file.write_bytes(content)
    with pytest.raises(TemplateError) as told:
        bring(file)
    assert "template" in str(told.value) and not list(documentaries_dir().glob("*"))
    file.replace(documentaries_dir() / "my_other.json")
    assert "my_other" not in {t.id for t in all_templates()}  # and it stops nothing


def test_what_a_newer_app_added_is_left_out(tmp_path):
    (tmp_path / "a.json").write_text('{"name": "New", "look": "old", "smell": "roses"}', encoding="utf-8")
    assert bring(tmp_path / "a.json").look == "old"
    with pytest.raises(TemplateError):
        bring(tmp_path / "gone.json")


# --- the natural voices ---


@pytest.fixture
def web(monkeypatch, tmp_path):
    """The files of the voices, much smaller, on a server on this PC."""
    pack = io.BytesIO()
    with zipfile.ZipFile(pack, "w") as z:
        for name, data in (("espeakng_loader/__init__.py", b"print(1)"), ("espeakng_loader/espeak-ng.dll", b"program"), ("espeakng_loader/espeak-ng-data/en_dict", b"words"), ("espeakng_loader/espeak-ng-data/lang/en", b"en"), ("espeakng_loader/espeak-ng-data/../../bad.txt", b"bad")):
            z.writestr(name, data)
    files = {p.name: d for p, d in zip(getting.PIECES, (pack.getvalue(), bytes(range(256)) * 9000, b"model" * 700_000))}

    class Site(BaseHTTPRequestHandler):
        asked, breaks, status = [], 0, 0

        def do_GET(self):
            data, start = files[self.path[1:]], int((self.headers.get("Range") or "bytes=0-")[6:-1])
            Site.asked.append((self.path[1:], start))
            if Site.status:
                self.send_error(Site.status)
                return
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            part = data[start:]
            self.wfile.write(part[: Site.breaks] if Site.breaks else part)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(getting, "PIECES", tuple(replace(p, url=f"http://127.0.0.1:{server.server_port}/{p.name}", size=len(files[p.name]), sha256=hashlib.sha256(files[p.name]).hexdigest()) for p in getting.PIECES))
    for module in (voice, getting):
        monkeypatch.setattr(module, "voice_dir", lambda: tmp_path / "voice")
    yield Site
    server.shutdown()


def test_the_voices_are_downloaded_once(web, tmp_path):
    heard, folder = [], tmp_path / "voice"
    assert not voice.ready()
    getting.get_voices(heard.append, threading.Event())
    assert voice.ready() and heard == sorted(heard) and heard[-1] == 1.0 and len(web.asked) == 3
    assert {str(f.relative_to(folder)).replace("\\", "/") for f in folder.rglob("*") if f.is_file()} == {voice.MODEL, voice.VOICES, "espeak-ng.dll", "espeak-ng-data/en_dict", "espeak-ng-data/lang/en"}
    getting.get_voices(heard.append, threading.Event())
    assert len(web.asked) == 3 and not list(tmp_path.rglob("bad.txt"))


def test_a_stopped_download_of_the_voices_goes_on(web, tmp_path):
    stop = threading.Event()
    with pytest.raises(getting.Stopped):
        getting.get_voices(lambda share: share > 0.5 and stop.set(), stop)
    assert not voice.ready() and list((tmp_path / "voice").glob("*.part"))
    getting.get_voices(lambda _: None, threading.Event())
    assert voice.ready() and any(start for _, start in web.asked) and len(web.asked) <= 4


def test_problems_with_the_voices_are_told_in_plain_words(web, tmp_path, monkeypatch):
    def told():
        with pytest.raises(VoiceError) as e:
            getting.get_voices(lambda _: None, threading.Event())
        assert not voice.ready()
        return str(e.value)

    web.status = 503
    assert "refused" in told()
    web.status, web.breaks = 0, 100
    assert "internet" in told()
    web.breaks, good = 0, getting.PIECES
    monkeypatch.setattr(getting, "PIECES", tuple(replace(p, sha256="0" * 64) for p in good))
    assert "damaged" in told() and not list((tmp_path / "voice").glob("*.part"))
    monkeypatch.setattr(getting, "PIECES", tuple(replace(p, size=10**15) for p in good))
    assert "free space" in told()


def test_the_real_files_are_pinned():
    assert 120_000_000 < getting.whole_size() < 135_000_000 and all(p.url.startswith(("https://github.com/", "https://files.pythonhosted.org/")) and len(p.sha256) == 64 for p in getting.PIECES)


# --- the window ---


@pytest.fixture
def opened(window, monkeypatch):  # noqa: F811
    monkeypatch.setattr(documentary_module, "windows_voices", lambda: ["Microsoft Zira Desktop"])
    window.open_documentary()
    wait(lambda: window.documentary._windows)
    yield window.documentary
    window.documentary.reject()


def use(opened, template_id, with_text=True):
    opened.choose_template.click()
    gallery = opened.gallery
    gallery.cards[template_id].click()
    gallery.with_text.setChecked(with_text)
    gallery.use.click()
    return next(t for t in all_templates() if t.id == template_id) if template_id else FREE


def test_a_template_fills_the_window_and_makes_a_video(opened):
    assert opened.template == FREE and not opened.back.isVisibleTo(opened) and opened._is_example()
    used = use(opened, "kasaysayan")
    assert opened.as_template() == used and opened.text.toPlainText() == used.text and opened.template_name.text() == "Kasaysayan" and not opened.gallery.isVisible()
    opened.read.click()
    wait(lambda: opened.now is not None, 30)
    opened.player.pause()
    assert opened.now.wishes.font == used.font and opened.design.of.page == used.page and opened.now.scenes[0].kind == "chapter"
    first = opened.now
    use(opened, "history", with_text=False)
    wait(lambda: not opened._arranging)
    assert opened.now.wishes.look == "old" and opened.ground.plan.format.width == 1920 and opened.text.toPlainText() == used.text and [s.beat.text for s in opened.now.scenes] == [s.beat.text for s in first.scenes]


def test_the_users_text_is_never_lost(opened):
    opened.text.setPlainText("My own words about Cebu.")
    opened.choose_template.click()
    assert not opened.gallery.with_text.isChecked()  # only wanted when nothing was written
    opened.gallery.cards["explainer"].click()
    opened.gallery.use.click()
    assert opened.text.toPlainText() == "My own words about Cebu." and opened.example.isVisibleTo(opened)
    opened.example.click()
    assert opened.text.toPlainText().startswith("How coffee") and not opened.example.isVisibleTo(opened)
    opened.text.undo()
    assert opened.text.toPlainText() == "My own words about Cebu."


def test_everything_can_be_changed_and_put_back(opened):
    used = use(opened, "place")
    opened.pages.show_page("look")
    opened.more_look.click()
    assert opened.kinds.isVisibleTo(opened)
    opened.kinds.buttons["map"].click()  # it was wanted often, so now never
    opened.kinds.buttons["quote"].click()
    opened.colors["page"][0].picked.emit("#441122")
    opened.pattern.setCurrentIndex(opened.pattern.findData("dots"))
    opened.pattern.activated.emit(0)
    now = opened.as_template()
    assert "map" in now.never and "map" not in now.often and "quote" in now.often and now.page == "#441122" and now.pattern == "dots" and opened.template_name.text() == "A place, changed"
    opened.colors["page"][1].click()
    assert opened.as_template().page == "" and not opened.colors["page"][1].isEnabled()
    opened.back.click()
    assert opened.as_template() == used and not opened.back.isVisibleTo(opened)


def test_changes_of_the_look_are_seen_at_once(opened):
    use(opened, "kasaysayan")
    opened.read.click()
    wait(lambda: opened.now is not None, 30)
    opened.player.pause()
    opened._wish(page="#0A3040")
    opened._wish(never=("map", "route"), often=("words",))
    assert opened.design.of.page == "#0A3040" and not {s.kind for s in opened.now.scenes} & {"map", "route"}
    opened.another()
    opened.player.pause()
    opened._wish(page="#FFFFFF")
    opened._go_to(0)
    assert opened._fine["page"] == "#0A3040" and opened.colors["page"][0].color == "#0A3040" and opened.as_template().never == ("map", "route")


def test_an_own_template_is_saved_shared_and_deleted_in_the_window(window, opened, tmp_path, monkeypatch):  # noqa: F811
    use(opened, "life")
    opened._wish(accent="#22CC88")
    opened.text.setPlainText("My hero\n\nJose Rizal was born in Calamba in 1861.")
    opened.pages.show_page("look")
    opened.save_template.click()
    assert opened._naming.isVisibleTo(opened)
    opened.own_name.setText("Bayani")
    opened.own_name.returnPressed.emit()
    mine = all_templates()[-1]
    assert mine.name == "Bayani" and mine.accent == "#22CC88" and mine.text.startswith("My hero") and mine.about == "Made from A life" and opened.template == mine and not opened._naming.isVisibleTo(opened)
    opened.choose_template.click()
    gallery, file = opened.gallery, tmp_path / "Bayani.json"
    assert gallery.now.id == mine.id and gallery.remove.isVisibleTo(gallery)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(file), ""))
    gallery.share.click()
    assert read(file) == mine and "Bayani.json" in gallery.notice.text()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(file), ""))
    gallery.bring.click()
    assert gallery.now.name == "Bayani 2" and len(gallery.cards) == len(READY) + 3
    (tmp_path / "bad.json").write_text("{}", encoding="utf-8")
    gallery.take(tmp_path / "bad.json")
    assert "not a template" in gallery.notice.text() and gallery.now.name == "Bayani 2"
    gallery.cards[mine.id].click()
    gallery.remove.click()
    assert gallery.now.id == "" and mine.id not in gallery.cards and not gallery.remove.isVisibleTo(gallery) and not gallery.share.isEnabled()
    gallery.reject()
    assert opened.template == FREE and opened.as_template().accent == "#22CC88"  # what was chosen stays


def test_a_template_can_be_dropped_on_the_window(opened, tmp_path):
    write(read(PRESETS / "numbers.json").model_copy(update={"name": "From a friend"}), tmp_path / "friend.json")
    opened.take_path(tmp_path / "friend.json")
    assert opened.gallery.isVisible() and opened.gallery.now.name == "From a friend"
    opened.gallery.reject()


def test_the_window_begins_as_it_was_left(window, opened):  # noqa: F811
    used = use(opened, "local_news")
    opened._wish(font="Verdana")
    opened.reject()
    again = documentary_module.DocumentaryWindow(window.settings, window.analyzer, lambda: None, lambda: False, lambda: [], window)
    assert again.template == used and again.as_template().font == "Verdana" and again.as_template().voice == used.voice and again.template_name.text() == "Local news, changed"
    again.close_player()
    for broken in ({"chosen": {"look": 5}, "template": ["x"]}, {"chosen": "x"}, {"voice": "silent", "look": "night"}, []):
        window.settings.set("documentary_window", broken)
        again = documentary_module.DocumentaryWindow(window.settings, window.analyzer, lambda: None, lambda: False, lambda: [], window)
        assert again.template == FREE
        again.close_player()


def test_the_natural_voices_can_be_downloaded_in_the_window(opened, web):
    use(opened, "place")
    assert opened.voice.currentText().startswith("Zira") and opened.get.isVisibleTo(opened) and opened.as_template().voice == "af_bella"
    opened.get.click()
    assert not opened.get.isVisibleTo(opened) and opened._getting_line.isVisibleTo(opened)
    wait(lambda: opened._stop_getting is None)
    assert opened.voice.currentData() == "af_bella" and not opened.get.isVisibleTo(opened) and not opened._getting_line.isVisibleTo(opened) and not opened.notice.isVisibleTo(opened)


def test_a_failed_download_is_told_and_can_be_tried_again(opened, web):
    web.status = 404
    opened._fill_voices("af_heart")
    opened.get.click()
    wait(lambda: opened._stop_getting is None)
    assert "refused" in opened.notice.text() and opened.get.isVisibleTo(opened) and opened.voice.currentText().startswith("Zira")
    web.status = 0
    opened.get.click()
    wait(lambda: voice.ready() and opened._stop_getting is None)
    assert opened.voice.currentData() == "af_heart"


def test_a_voice_of_windows_is_found_before_the_natural_ones_are_there(window, monkeypatch, web):  # noqa: F811
    """Windows needs some seconds to say its voices. Until then, nobody can speak, but that is not what the user wants."""
    go = threading.Event()
    monkeypatch.setattr(documentary_module, "windows_voices", lambda: go.wait(20) and ["Microsoft Zira Desktop"])
    window.open_documentary()
    pause(0.1)
    assert window.documentary.voice.currentData() == "silent"
    go.set()
    wait(lambda: window.documentary._windows)
    assert window.documentary.voice.currentText().startswith("Zira")
    window.documentary.reject()
