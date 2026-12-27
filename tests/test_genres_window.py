"""The genre gallery in the real window: choosing, mixing, ideas, trying it on the video, and changing the genre later."""

import json

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QFocusEvent
from PySide6.QtTest import QTest

from forgecut.core.paths import genres_dir
from forgecut.genres.genre import CLEAN, used
from forgecut.genres.sample import LENGTH, SCENES, picture, still
from forgecut.genres.store import all_genres
from forgecut.plan.effects import bars_of, color_of
from forgecut.plan.schema import ColorSettings, MadeBy
from forgecut.render.colors import Grader
from forgecut.ui.genres import GROUPS, LEVEL_NAMES

from .test_analysis import fake  # noqa: F401
from .test_auto_window import auto, ready  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401


@pytest.fixture
def dialog(ready):  # noqa: F811
    """The Auto Edit window, with every step on."""
    ready.settings.set("auto_edit", {})
    ready.auto._load()
    ready.open_auto_edit()
    return ready.auto


def gallery(window):  # noqa: F811
    window.auto.genre.click()
    assert window.gallery.isVisible()
    return window.gallery


def level(gallery, name):
    gallery.levels.button([i for i, _ in LEVEL_NAMES].index(name)).click()


# The little films


def test_every_genre_has_its_own_film(app):
    grader, seen = Grader(), []
    for genre in (CLEAN, *all_genres()):
        assert set(genre.sample) <= set(SCENES)
        pictures = [picture(genre, t, grader) for t in np.linspace(0.8, LENGTH - 0.8, 5)]
        assert all(p.shape == (180, 320, 4) for p in pictures)
        assert np.abs(pictures[0].astype(int) - pictures[3]).mean() > 0.4  # something moves
        seen.append(np.stack(pictures)[..., :3])
    for number, one in enumerate(seen):
        assert all(np.abs(one.astype(int) - other).mean() > 2 for other in seen[number + 1 :])


# The gallery


def test_choose_a_genre_for_auto_edit(ready, dialog):  # noqa: F811
    assert dialog.genre_now.use is None and not dialog.transitions.isEnabled() and not dialog.colors.isEnabled()
    window = gallery(ready)
    assert list(window.cards) == ["clean", *(g.id for g in all_genres())] and window.shown == list(window.cards) and len(window.cards) == 25
    window.views.button(3 + [name for name, _ in GROUPS].index("work")).click()
    assert window.shown == ["podcast", "product_ad", "school_project", "tutorial"]
    window.views.button(0).click()
    card = window.cards["comedy"]
    card.click()
    assert window._name.text() == "Comedy" and window._facts.rowCount() == 9
    window.use.click()
    assert not window.isVisible() and dialog.genre_now.use.id == "comedy" and dialog._genre_name.text() == "Comedy"
    options = dialog.options()  # the genre chooses these two
    assert options.strength == "aggressive" and options.style == "bold_reel"
    dialog.strengths.button(0).click()  # and what the user changes after that wins
    dialog._choose_style("simple")
    auto_now(ready)
    plan = ready.project.plan
    assert plan.genre.id == "comedy" and {l.settings.style for l in plan.layers if l.type == "caption"} == {"simple"}
    assert color_of(plan).settings.saturation == 0.15 and "Comedy" in dialog._details.text()
    saved = ready.settings.get("auto_edit")
    assert saved["genre"]["id"] == "comedy" and saved["strength"] == "light" and ready.settings.get("genres_recent") == ["comedy"]
    dialog._load()
    assert dialog.genre_now.use.id == "comedy" and dialog.options().strength == "light"


def auto_now(window):  # noqa: F811
    window.auto.start.click()
    wait(lambda: window.auto.pages.currentIndex() != window.auto.WORKING)
    assert window.auto.pages.currentIndex() == window.auto.DONE, window.auto.notice.text()


def test_search_favorites_and_recently_used(ready, dialog):  # noqa: F811
    window = gallery(ready)
    window.search.setText("scare")
    assert window.shown == ["horror"] and window.cards["horror"].isVisibleTo(window) and not window.cards["vlog"].isVisibleTo(window)
    window.search.setText("nothing like this")
    assert not window.shown and window._list.currentIndex() == 1
    window.search.clear()
    card = window.cards["vlog"]
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=card.star_box().center().toPoint())
    assert card.favorite and not card.isChecked()
    window.views.button(1).click()
    assert window.shown == ["vlog"]
    window.choose("horror")
    window.use.click()
    window = gallery(ready)
    window.choose("vlog")
    window.use.click()
    window = gallery(ready)
    window.views.button(2).click()
    assert window.shown == ["vlog", "horror"] and window.cards["vlog"].favorite
    window.views.button(0).click()
    QTest.mouseClick(window.cards["vlog"], Qt.MouseButton.LeftButton, pos=window.cards["vlog"].star_box().center().toPoint())
    assert ready.settings.get("genres_favorite") == []


def test_a_card_plays_while_the_mouse_is_on_it(ready, dialog):  # noqa: F811
    window = gallery(ready)
    card = window.cards["hype_reel"]
    assert card._still.isNull()  # it is further down, and nobody has seen it yet
    window._scroll.ensureWidgetVisible(card)
    wait(lambda: not card._still.isNull(), 5)
    before = card._image.copy()
    middle = QPointF(40, 40)
    card.enterEvent(QEnterEvent(middle, middle, card.mapToGlobal(middle)))
    wait(lambda: card.playing and card._image != before, 3)
    card.leaveEvent(QEvent(QEvent.Type.Leave))
    assert not card.playing and card._image == before
    card.setFocus(Qt.FocusReason.TabFocusReason)
    card.focusInEvent(QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
    assert card.playing
    window.reject()
    assert not card.playing


def test_mix_and_intensity(ready, dialog):  # noqa: F811
    window = gallery(ready)
    window.choose("vlog", "cinematic")
    assert window.share.isVisibleTo(window) and window._name.text() == "Vlog 70% + Cinematic 30%"
    window.share.box.setValue(40)
    level(window, "strong")
    now = window.now()
    assert now.use.model_dump() == dict(id="vlog", name="Vlog 40% + Cinematic 60%", level="strong", other="cinematic", share=0.4)
    assert now.genre.colors.look == "teal_orange"  # the larger part
    window.use.click()
    assert "strong" in dialog._genre_name.text()
    window = gallery(ready)  # it opens as it was left
    assert window._id == "vlog" and window.other.currentData() == "cinematic" and window.now().use == now.use
    window.choose("clean")
    assert not window._more.isVisibleTo(window)
    window.use.click()
    assert dialog.genre_now.use is None


def test_ideas_for_this_video(ready, dialog, fake):  # noqa: F811
    window = gallery(ready)
    window.choose("horror", "vlog")
    level(window, "strong")
    window.ideas.click()  # analyzes first
    assert window._waiting.isVisibleTo(window)
    wait(lambda: window._after is None)
    assert len(window._suggested) == 3 and window.shown[:3] == [s.genre.id for s in window._suggested]
    assert all(window.cards[s.genre.id].reason.endswith(".") for s in window._suggested) and window._id == window._suggested[0].genre.id
    assert not window._waiting.isVisibleTo(window) and (window.now().use.level, window.now().use.other) == ("normal", "")  # not what was tried before
    fake.mode = "slow"
    ready.analyzer._results.clear()
    window.ideas.click()
    window._stop.click()
    assert window._after is None and not window._waiting.isVisibleTo(window)


def test_an_analysis_that_fails_is_told(ready, dialog, fake):  # noqa: F811
    fake.mode = "bad"
    window = gallery(ready)
    window.ideas.click()
    wait(lambda: window._after is None)
    assert window.notice.isVisibleTo(window) or window._suggested


def test_a_picture_that_fails_does_not_stop_the_others(ready, dialog, monkeypatch):  # noqa: F811
    from forgecut.ui import genres as module

    def broken(genre, grader):
        if genre.id == "action":
            raise MemoryError
        return still(genre, grader)

    monkeypatch.setattr(module, "still", broken)
    window = gallery(ready)
    seen = [c for c in window.cards.values() if not c.visibleRegion().isEmpty()]
    assert window.cards["action"] in seen and len(seen) > 3
    wait(lambda: not any(c._still.isNull() for c in seen), 5)
    assert window.cards["action"]._still.width() == 1 and window.cards["cinematic"]._still.width() > 1


def test_try_on_my_video(ready, dialog):  # noqa: F811
    dialog.shapes.button(1).click()  # a reel
    window = gallery(ready)
    window.choose("horror")
    level(window, "light")
    window.trying.click()
    wait(lambda: all(loop.images for loop in window.loops))
    assert window.pages.currentIndex() == window.TRY and window.tried[0].currentText() == "Horror, light"
    assert len({which.currentData() for which in window.tried}) == 3
    size = window.loops[0].images[0].size()
    assert size.height() > size.width()
    different = [np.frombuffer(l.images[len(l.images) // 2].constBits(), np.uint8).astype(int) for l in window.loops]
    assert np.abs(different[0] - different[1]).mean() > 3
    at = window.loops[1].at
    wait(lambda: window.loops[1].at != at, 3)
    window.tried[1].setCurrentIndex(0)  # only two
    window.tried[1].activated.emit(0)
    assert not window._takes[1].isEnabled()
    window.tried[2].setCurrentIndex(window.tried[2].findData("comedy"))
    window.tried[2].activated.emit(0)
    wait(lambda: window.loops[2].images)
    assert not window.loops[1].images
    window._takes[2].click()
    assert dialog.genre_now.use == used(next(g for g in all_genres() if g.id == "comedy")) and not window.isVisible() and not window.loops[0].images


def test_a_film_shape_brings_the_cinematic_genre(ready, dialog):  # noqa: F811
    dialog.shapes.button(3).click()
    assert dialog.genre_now.use.id == "cinematic" and dialog.transitions.isEnabled() and dialog.colors.isEnabled()
    auto_now(ready)
    plan = ready.project.plan
    assert bars_of(plan).settings.ratio == 2.39 and plan.format.width * 9 == plan.format.height * 16 and color_of(plan).settings.look == "teal_orange"
    assert any(l.type == "transition" and l.settings.at == "end" for l in plan.layers) and "transition" in dialog._details.text()
    dialog.try_again_clicked.emit()
    dialog.shapes.button(0).click()
    assert dialog.genre_now.use is None or dialog.genre_now.use.id == "cinematic"


def test_the_choices_of_an_older_version_are_still_read(ready, dialog):  # noqa: F811
    ready.settings.set("auto_edit", {"reel": True, "style": "simple", "strength": "light"})
    dialog._load()
    assert dialog.options().shape == "reel" and dialog.options().style == "simple" and dialog.genre_now.use is None


def test_effects_can_be_switched_off(ready, dialog):  # noqa: F811
    window = gallery(ready)
    window.choose("cinematic")
    window.use.click()
    dialog.transitions.setChecked(False)
    dialog.colors.setChecked(False)
    auto_now(ready)
    plan = ready.project.plan
    assert plan.genre.id == "cinematic" and not any(l.type in ("transition", "color") for l in plan.layers)


# Later


def test_another_genre_for_the_edit(ready, dialog):  # noqa: F811
    window = gallery(ready)
    window.choose("vlog")
    window.use.click()
    auto_now(ready)
    dialog.accept()
    plan = ready.project.plan
    mine = next(l for l in plan.layers if l.type == "caption")
    ready.commands.restyle({"color": "#00FF00"}, "color", [mine.id])
    ready.commands.color({"brightness": 0.5}, [next(e.id for e in plan.video if e.type == "clip")])
    before = ready.project.plan
    ready.open_genres()
    window = ready.gallery
    assert window._id == "vlog" and window.parent() is ready
    window.choose("horror")
    window.use.click()
    wait(lambda: ready.project.plan.genre and ready.project.plan.genre.id == "horror")
    after = ready.project.plan
    assert color_of(after).settings.look == "moody" and any(l.id == mine.id and l.settings.color == "#00FF00" and l.locked for l in after.layers)
    assert [l for l in after.layers if l.type == "color" and l.clip_id] and ready.project.versions[-1].name == "Before the new genre" and ready.project.versions[-1].plan == before
    ready.editor.undo()
    assert ready.project.plan == before
    ready.open_genres()
    ready.gallery.use.click()  # the same genre: nothing to do
    pause(0.1)
    assert ready.project.plan == before


def test_save_as_my_genre(ready, dialog):  # noqa: F811
    window = gallery(ready)
    window.choose("tutorial", "horror")
    window.save_own.click()
    window.own_name.setText("  Calm / dark ")
    window._save_now.click()
    assert window._id == "my_calm_dark" and window.cards["my_calm_dark"].genre.name == "Calm / dark" and "Tutorial 70%" in window.cards["my_calm_dark"].genre.about
    assert json.loads((genres_dir() / "my_calm_dark.json").read_text(encoding="utf-8"))["sample"] and window.remove.isVisibleTo(window)
    window.use.click()
    auto_now(ready)
    dialog.accept()
    ready.commands.color({"look": "black_white", "contrast": 0.3})
    ready.open_genres()
    window = ready.gallery
    assert "my edit" in window.save_own.text()
    window.save_own.click()
    assert window.own_name.text() == "Calm / dark"
    window.own_name.setText("Old film")
    window.own_name.returnPressed.emit()
    made = window.cards["my_old_film"].genre
    assert made.colors == ColorSettings(**color_of(ready.project.plan).settings.model_dump()) and made.colors.look == "black_white"
    window.choose("my_calm_dark")
    window.remove.click()
    assert "my_calm_dark" not in window.cards and not (genres_dir() / "my_calm_dark.json").exists() and window._id == "clean"
    window.reject()
    dialog._load()  # the genre of the last time is gone
    assert dialog.genre_now.use is None and ready.project.plan.genre.id == "my_calm_dark"


def test_the_genre_menu_without_an_edit(ready):  # noqa: F811
    ready.open_genres()
    assert ready.auto.isVisible() and ready.gallery.parent() is ready.auto
    ready.gallery.reject()
    assert all(e.made_by != MadeBy.MANUAL for e in ready.project.plan.video)
