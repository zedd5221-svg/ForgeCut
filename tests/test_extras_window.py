"""The Extras menu, the sizes and parts of an export, and templates and the brand in Auto Edit, in the real window."""

import json

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtTest import QTest

from forgecut.ai.provider import AIError
from forgecut.analysis import result
from forgecut.analysis.result import Analysis, Line, Seen, Sound, Transcript, Word
from forgecut.captions.shown import shown_captions
from forgecut.extras import brand as brands
from forgecut.extras.brand import Brand
from forgecut.extras.making import DONE
from forgecut.extras.style import STYLES
from forgecut.media.probe import probe
from forgecut.plan.brand import INTRO, LOGO, OUTRO, has_brand
from forgecut.plan.describe import edit_rows
from forgecut.plan.timing import Arrangement
from forgecut.project.store import open_project

from .test_analysis import fake  # noqa: F401
from .test_auto_window import auto, export, ready  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401


@pytest.fixture
def branded(ready, clips, tmp_path):  # noqa: F811
    """The user has a brand: a logo, an intro, a font and colors."""
    logo = QImage(200, 100, QImage.Format.Format_ARGB32)
    logo.fill(QColor("#22AA66"))
    assert logo.save(str(tmp_path / "logo.png"))
    names = {what: brands.take_in(what, file) for what, file in (("logo", tmp_path / "logo.png"), ("intro", clips / "silent.mp4"))}
    brands.save(Brand(**names, font="Georgia", color="#112233", accent="#FF0000"))
    return ready


def words_known(item, *lines):
    """What the analysis would find in this file."""
    at, made = 0.1, []
    for text in lines:
        words = []
        for word in text.split():
            words.append(Word(text=f" {word}", start=round(at, 3), end=round(at + 0.12, 3), sure=0.9))
            at += 0.13
        made.append(Line(words=tuple(words)))
    known = Analysis(sound=Sound(silences=(), loudness=-20, peak=-3), cuts=(), faces=(), motion=(1.0,) * 8, transcript=Transcript(language="en", asked="auto", model="turbo", lines=tuple(made)))
    result.save(result.file_key(item.path), known)
    return known


def test_everything_in_the_menu_opens(ready):  # noqa: F811
    menu = next(a.menu() for a in ready._menus.actions() if "xtras" in a.text())
    names = [a.text().replace("&", "") for a in menu.actions() if not a.isSeparator()]
    assert len(names) == 7
    ready.extras.open_post()  # there is no edit yet
    assert ready.extras.post is None and "Make an edit first" in ready.library.notice.text()
    auto(ready)
    ready.auto.hide()
    for action in [a for a in menu.actions() if not a.isSeparator()]:
        action.trigger()
    extras = ready.extras
    for one in (extras.shorts, extras.batch, extras.styles, extras.reference, extras.brand, extras.post, extras.thumbnail):
        assert one.isVisible()
        one.grab()
        one.reject()
        assert not one.isVisible()


# The brand


def test_make_a_brand_and_put_it_on(ready, clips, tmp_path):  # noqa: F811
    auto(ready)
    ready.auto.hide()
    plain = ready.project.plan
    logo = QImage(120, 120, QImage.Format.Format_ARGB32)
    logo.fill(QColor("#22AA66"))
    logo.save(str(tmp_path / "logo.png"))
    ready.extras.open_brand()
    shop = ready.extras.brand
    assert not shop.on.isEnabled() and shop.off.isHidden()
    shop.take("logo", tmp_path / "logo.png")
    wait(lambda: shop.brand.logo)
    shop.take("outro", clips / "silent.mp4")
    wait(lambda: shop.brand.outro)
    shop.take("intro", clips / "broken.mp4")
    wait(lambda: not shop.notice.isHidden())
    assert not shop.brand.intro
    shop.places.button(0).click()
    shop.change(font="Georgia", accent="#FF0000")
    assert brands.load() == shop.brand and shop.brand.place == "top_left" and brands.load().file("logo").is_file()
    shop.on.click()
    wait(lambda: has_brand(ready.project.plan))
    plan = ready.project.plan
    assert plan.video[-1].reason == OUTRO and any(l.reason == LOGO for l in plan.layers) and not shop.isVisible()
    assert {c.settings.font for c in plan.layers if c.type == "caption"} == {"Georgia"}
    assert "Your brand" in ready._undo.text()
    assert any(row.text == "Your outro" for row in edit_rows(plan, {}))
    ready.extras.open_brand()
    assert not shop.off.isHidden()
    shop.off.click()
    assert not has_brand(ready.project.plan) and [e.id for e in ready.project.plan.video] == [e.id for e in plain.video] and ready.project.plan.format == plain.format
    ready.editor.undo()
    assert has_brand(ready.project.plan)


def test_the_logo_can_be_changed_like_every_overlay(branded):
    auto(branded)
    branded.auto.hide()
    branded.extras.open_brand()
    branded.extras.put_brand_on()
    wait(lambda: has_brand(branded.project.plan))
    logo = next(l for l in branded.project.plan.layers if l.reason == LOGO)
    branded.editor.select({logo.id})
    pause(0.1)
    branded.side.inspector.grab()
    branded.timeline.canvas.viewport().grab()
    intro = next(e for e in branded.project.plan.video if e.reason == INTRO)
    branded.editor.select({intro.id})
    pause(0.1)
    branded.side.inspector.grab()


def test_auto_edit_puts_the_brand_on(branded):
    dialog = auto(branded, my_brand=True)
    plan = branded.project.plan
    assert dialog.notice.isHidden() and plan.video[0].reason == INTRO and any(l.reason == LOGO for l in plan.layers)
    assert plan.media_ids() <= {i.id for i in branded.project.media}
    assert {c.settings.color for c in plan.layers if c.type == "caption"} == {"#112233"}
    dialog.hide()
    auto(branded, my_brand=True)  # again: there is still only one intro
    assert sum(e.reason == INTRO for e in branded.project.plan.video) == 1
    from forgecut.ui.main_window import original

    assert [e.media_id for e in original(branded.project.plan, branded._media()).video] == [branded.item.id]


def test_a_second_file_goes_between_the_intro_and_the_outro(branded, clips):
    auto(branded, my_brand=True).hide()
    add(branded, clips / "variable.mp4")
    second = branded.project.media[-1]
    branded.library.select(second.id)
    auto(branded, my_brand=False)
    video = branded.project.plan.video
    assert video[0].reason == INTRO and sum(e.reason == INTRO for e in video) == 1 and {branded.item.id, second.id} <= {e.media_id for e in video}


# Templates


def test_save_a_style_and_use_it(ready, clips):  # noqa: F811
    auto(ready, cut=True).hide()
    plan = ready.project.plan
    lines = {l.id for l in plan.layers if l.type == "caption"}
    ready.editor.apply(plan.changed(layers=tuple(l.model_copy(update={"settings": l.settings.model_copy(update={"font": "Georgia", "y": 0.3, "color": "#00FF00"})}) if l.id in lines else l for l in plan.layers)), "look")
    ready.extras.open_styles()
    shop = ready.extras.styles
    assert not shop.cards and not shop.use.isEnabled() and shop._pages.currentIndex() == 1
    shop.name.setText("Green words")
    shop.keep.click()
    assert [s.name for s in STYLES.all()] == ["Green words"] and shop.chosen.words.font == "Georgia"
    ready.editor.undo()
    ready.settings.set("auto_edit", {"effects": True, "subtitles": False})
    shop.use.click()
    assert not shop.isVisible() and ready.auto.isVisible() and ready.auto._from.isVisible() and "Green words" in ready.auto._from_name.text()
    assert ready.auto.subtitles.isChecked()
    ready.auto.start.click()
    wait(lambda: ready.auto.pages.currentIndex() != ready.auto.WORKING)
    looks = {(c.settings.font, c.settings.color, c.settings.y) for c in ready.project.plan.layers if c.type == "caption"}
    assert looks == {("Georgia", "#00FF00", 0.3)}
    ready.auto.hide()
    ready.open_auto_edit()  # the next time, the template is not used by itself
    assert ready.auto._template is None and ready.auto._from.isHidden()


def test_share_a_template_and_delete_it(ready, tmp_path):  # noqa: F811
    auto(ready).hide()
    ready.extras.open_styles()
    shop = ready.extras.styles
    shop.name.setText("Mine")
    shop.save_edit()
    shop.write(tmp_path / "mine.forgestyle")
    assert "Saved" in shop.notice.text() and str(ready.item.path.stem) not in (tmp_path / "mine.forgestyle").read_text(encoding="utf-8")
    shop.remove.click()
    assert not shop.cards and not STYLES.all()
    shop.take(tmp_path / "mine.forgestyle")
    assert len(shop.cards) == 1
    (tmp_path / "bad.forgestyle").write_text('{"name": "x", "genre": 5}', encoding="utf-8")
    shop.take(tmp_path / "bad.forgestyle")
    assert len(shop.cards) == 1 and not shop.notice.isHidden()


def test_the_style_of_a_reel(ready, clips):  # noqa: F811
    seen = Seen(punches=20, punch=1.15, slow=0.2, slow_strength=0.05, soft={}, light=0.5, contrast=0.4, saturation=0.6, warm=0.1, grain=0, bars=None, writing=None)
    path = clips / "silent.mp4"
    known = words_known(probe(path), "hello there")
    result.save(result.file_key(path), known.model_copy(update={"cuts": (0.5, 1.0, 1.5), "seen": seen}))
    ready.extras.open_reference()
    shop = ready.extras.reference
    shop.take(clips / "song.mp3")
    wait(lambda: not shop.notice.isHidden())
    assert "not a video" in shop.notice.text() and not shop.keep.isEnabled()
    shop.take(path)
    wait(lambda: shop.style_ is not None)
    assert shop._form.rowCount() >= 3 and shop.keep.isEnabled() and shop.use.isEnabled()
    shop.name.setText("Like that")
    shop.keep.click()
    assert [s.name for s in STYLES.all()] == ["Like that"] and ready.extras.styles.isVisible() and not shop.isVisible()
    assert not any(i.path == path for i in ready.project.media)  # the reel itself never gets into the project


# The post and the thumbnail


def test_the_post_helper_without_an_ai(ready):  # noqa: F811
    auto(ready).hide()
    ready.extras.open_post()
    shop = ready.extras.post
    assert shop.ask.isHidden() and not shop.connect_ai.isHidden()
    shop.note.setText("My trip to Baguio")
    shop.here.click()
    assert shop.titles[0].text.text() and shop.tags.text().startswith("#")
    shop.titles[1].choose.setChecked(True)
    shop.titles[1].text.setText("My own title")
    shop.titles[1].text.textEdited.emit("My own title")
    shop.everything.click()
    assert QGuiApplication.clipboard().text().startswith("My own title")
    shop.reject()
    ready.extras.open_post()
    assert shop.titles[1].text.text() == "My own title" and ready.project.extra["post"]["titles"][1] == "My own title"


def test_the_post_helper_with_an_ai(ready, monkeypatch):  # noqa: F811
    from forgecut.extras import post

    class Choice:
        name = "Fake"
        provider = type("P", (), {"id": "fake"})

    auto(ready).hide()
    ready.assistant.choice = Choice()
    monkeypatch.setattr(post, "by_ai", lambda *a, **k: (post.Post(titles=("A", "B", "C"), caption="Hi", hashtags=("one",), by_ai=True), 321))
    ready.extras.open_post()
    shop = ready.extras.post
    assert "about" in shop._sends.text() and "No video" in shop._sends.text()
    shop.ask.click()
    assert not shop.ask.isEnabled()
    wait(lambda: shop.ask.isEnabled())
    assert shop.caption.toPlainText() == "Hi" and ready.assistant.project_tokens == 321

    def fails(*_a, **_k):
        raise AIError("limit", "You reached your limit.")

    monkeypatch.setattr(post, "by_ai", fails)
    shop.ask.click()
    wait(lambda: shop.ask.isEnabled())
    assert shop.notice.text() == "You reached your limit." and shop.caption.toPlainText() == "Hi"


def test_make_a_thumbnail(ready, tmp_path):  # noqa: F811
    auto(ready).hide()
    ready.extras.open_thumbnail()
    shop = ready.extras.thumbnail
    wait(lambda: shop.save.isEnabled() and not shop._bar.isVisible())
    assert sum(t.frame is not None for t in shop.tiles) >= 2 and shop.tiles[-1].frame
    shop.text.setPlainText("LOOK")
    before = shop.stage.image.copy()
    at = shop.stage.place()
    start = QPointF(at.x() + shop.design.x * at.width(), at.y() + shop.design.y * at.height()).toPoint()
    QTest.mousePress(shop.stage, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(shop.stage, QPointF(at.center().x(), at.y() + at.height() * 0.3).toPoint())
    QTest.mouseRelease(shop.stage, Qt.MouseButton.LeftButton, pos=start)
    assert shop.design.y == pytest.approx(0.3, abs=0.03) and shop.stage.image != before
    shop.write(tmp_path / "made.jpg")
    assert QImage(str(tmp_path / "made.jpg")).width() == 320 and ready.project.extra["thumbnail"]["text"] == "LOOK"
    shop.write(tmp_path / "no" / "such" / "folder.png")
    assert not shop.notice.isHidden()


# Many videos


def test_many_videos_with_one_template(ready, clips, tmp_path):  # noqa: F811
    words_known(probe(clips / "normal's [1].mp4"), "Hello there everyone.")
    words_known(probe(clips / "variable.mp4"), "Bye bye.")
    ready.settings.set("batch", {"folder": str(tmp_path)})
    ready.settings.set("export_card", False)
    ready.extras.open_batch()
    shop = ready.extras.batch
    assert not shop.start.isEnabled()
    shop.take([clips / "normal's [1].mp4", clips / "variable.mp4", clips / "variable.mp4", clips / "notes.txt"])
    shop.take([clips / "variable.mp4"])
    assert len(shop.tasks) == 2 and not shop.notice.isHidden() and shop.start.text() == "Make 2 videos"
    assert shop.options.template.count() >= 8
    shop.start.click()
    assert not shop.start.isVisible() and shop.stop.isVisible() and not shop.options.isEnabled()
    shop.reject()  # it goes on
    wait(lambda: not ready.extras.maker.busy, 60)
    assert [t.stage for t in shop.tasks] == [DONE, DONE], [t.error for t in shop.tasks]
    ready.extras.open_batch()
    shop.list.setCurrentRow(1)
    assert "2 of 2 are done" in shop._told.text() and shop.open_project.isEnabled()
    made = probe(shop.tasks[0].out)
    assert (made.width, made.height) == (320, 180) and shop.tasks[0].out.parent == tmp_path
    assert open_project(shop.tasks[1].project).plan.video


def test_shorts_from_a_video(ready, tmp_path):  # noqa: F811
    talk = ["Why do most people never save any money?", "The secret is one simple mistake.", "Never wait until the end of the month."]
    words_known(ready.item, *(" ".join(line.split()[:4]) + "." for line in talk))
    ready.settings.set("shorts", {"folder": str(tmp_path), "videos": False})
    ready.extras.open_shorts()
    shop = ready.extras.shorts
    assert shop.item.id == ready.item.id and shop.start.isHidden()
    shop.find_button.click()
    wait(lambda: not shop._finding, 20)
    if not shop.rows:  # the test video is only two seconds long, so these are made by hand
        from forgecut.extras.shorts import Moment

        shop._fill([Moment(ready.item.id, 0.1, 1.0, "First", "It asks a question"), Moment(ready.item.id, 1.1, 1.9, "Second", "It is short")])
        shop._show_buttons()
    assert shop.start.isVisible() and shop.rows[0].title.text()
    shop.rows[0].title.setText("My: title")
    count = len(shop.rows)
    assert shop.start.text().startswith("Make")
    shop.begin()
    wait(lambda: not ready.extras.maker.busy, 40)
    assert f"{count} of {count} are done" in shop._told.text() and (tmp_path / "My title.forgecut").is_file()
    made = open_project(tmp_path / "My title.forgecut").plan
    assert made.format.height > made.format.width and {e.media_id for e in made.video} == {ready.item.id}
    shop.rows[0].edit.emit()
    assert ready.auto.isVisible() and ready.auto.reel and not shop.isVisible()
    assert Arrangement(ready.project.plan).length == pytest.approx(shop.rows[0].moment.length)
    ready.auto.hide()


def test_playing_a_moment_stops_at_its_end(ready):  # noqa: F811
    ready.library.select(ready.item.id)
    ready.preview.play_file(0.2, 0.6)
    wait(lambda: ready.preview._loaded, 10)
    assert ready.preview._part == (0.2, 0.6)
    ready.preview._position_changed(400)
    assert ready.preview._part == (0.2, 0.6)
    ready.preview.pause()
    ready.preview.seek(1000)
    assert ready.preview._part is None


# The export


def test_the_formats_of_the_export(ready):  # noqa: F811
    auto(ready, effects=False).hide()
    export(ready)
    dialog = ready.exports
    dialog.preset.setCurrentIndex(dialog.preset.findData("reels"))
    dialog.preset.activated.emit(dialog.preset.currentIndex())
    assert dialog.makes_upright and not dialog.upright.isHidden()
    dialog.card.setChecked(False)
    dialog.start.click()
    wait(lambda: dialog.pages.currentIndex() != dialog.OPTIONS or not dialog.notice.isHidden())
    wait(lambda: dialog.pages.currentIndex() != dialog.WORKING, 60)
    assert dialog.pages.currentIndex() == dialog.DONE, dialog.notice.text()
    made = probe(next(dialog._folder.glob("*.mp4")))
    assert (made.width, made.height) == (1080, 1920)
    assert ready.project.plan.format is None  # the edit itself stays as it is


def test_only_a_part_is_exported(ready):  # noqa: F811
    auto(ready, cut=False, subtitles=True).hide()
    export(ready)
    dialog = ready.exports
    dialog.preset.setCurrentIndex(dialog.preset.findData("same"))
    dialog.whole.setCurrentIndex(1)
    dialog.whole.activated.emit(1)
    dialog.begins.setText("0:00.5")
    dialog.ends.setText("0:01.5")
    dialog.begins.textEdited.emit("0:00.5")
    dialog.card.setChecked(False)
    assert dialog.part == pytest.approx((0.5, 1.5))
    dialog.start.click()
    wait(lambda: dialog.pages.currentIndex() == dialog.DONE, 60)
    made = probe(next(dialog._folder.glob("*.mp4")))
    assert made.duration == pytest.approx(1.0, abs=0.1)
    assert shown_captions(Arrangement(ready.project.plan))


def test_the_selected_clips_are_offered_for_the_export(ready):  # noqa: F811
    auto(ready).hide()
    clips_ = Arrangement(ready.project.plan).clips
    assert len(clips_) >= 2
    ready.editor.select({clips_[1].id})
    assert ready._chosen_part(ready.project.plan) == pytest.approx((clips_[1].at, clips_[1].until))
    ready.editor.select({c.id for c in clips_})
    assert ready._chosen_part(ready.project.plan) is None
    assert json.dumps(ready.settings.get("export_preset", "same"))
