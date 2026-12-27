"""Effects in the real window: the browser with the sliders, the timeline, the Inspector, and Auto Edit."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu

from forgecut.fusion.ready import ready as ready_ones
from forgecut.fx import KINDS, defaults, passing, store
from forgecut.fx.kinds import DRAWN
from forgecut.fx.shapes import READY as SHAPES, settings_of
from forgecut.plan.schema import WHOLE, GenreUse, MadeBy
from forgecut.plan.timing import Arrangement, span
from forgecut.ui.genres import chosen_of
from forgecut.ui.knobs import Knobs
from forgecut.ui.timeline import fill_drawn, fill_effects, fill_transitions

from .test_analysis import fake  # noqa: F401
from .test_auto_window import ready  # noqa: F401
from .test_genres_window import auto_now, dialog  # noqa: F401
from .test_timeline import edit  # noqa: F401
from .test_window import wait, window  # noqa: F401

LEFT = Qt.MouseButton.LeftButton


def all_of(window, kind="effect"):  # noqa: F811
    return [l for l in window.project.plan.layers if l.type == kind]


def place_of(window, layer):  # noqa: F811
    return pytest.approx(span(layer, Arrangement(window.project.plan)), abs=0.02)


@pytest.fixture
def browser(edit):  # noqa: F811
    edit.preview.show_edit_at(0.2)
    edit.commands.browse.emit("effect", ())
    found = edit.browsers["effect"]
    yield found
    found.reject()


def visible(browser):
    return [i for i, card in browser.cards.items() if not card.isHidden()]


def view(browser, name):
    browser.views.button(browser._views.index(name)).click()


def test_find_try_and_add_one(edit, browser):  # noqa: F811
    assert browser.isVisible() and len(visible(browser)) == len(KINDS) - 1 + len(SHAPES) + len(ready_ones()) and browser.trial._timer.isActive()
    wait(lambda: len(browser.trial.takes) > 10)
    browser.search.setText("OLD film")
    assert "old_film" in visible(browser) and len(visible(browser)) < 12
    browser.search.setText("qwerty")
    assert not visible(browser) and browser._list.currentIndex() == 1
    browser.search.clear()
    view(browser, "weather")
    assert set(visible(browser)) == {k.id for k in KINDS.values() if k.group == "weather"}
    browser.cards["snow"].click()
    assert browser._name.text() == "Snow" and browser.whole.isChecked() and browser.trial.settings.kind == "snow"
    before = browser.trial._image.copy()
    field = browser.knobs.fields["amount"]
    field.box.setValue(100)
    assert browser.trial.settings.amount == 1 and browser.trial._image != before
    browser.whole.setChecked(False)
    browser.use.click()
    layer, = all_of(edit)
    assert not browser.isVisible() and not browser.trial._timer.isActive()
    assert layer.settings.kind == "snow" and layer.settings.amount == 1 and layer.locked and layer.made_by == MadeBy.MANUAL and edit.editor.selected == {layer.id}
    assert edit.side.inspector.currentIndex() == edit.side.inspector.EFFECT and edit.settings.get("effects_recent") == ["snow"]
    edit.editor.undo()
    assert not all_of(edit)


def test_every_card_can_be_chosen(browser):
    for kind in KINDS.keys() - {"shape"}:  # that one has a card for every form
        browser.choose(kind)
        assert browser.trial.settings.model_dump() == defaults(kind)
        used = {n for n in KINDS[kind].knobs if KINDS[kind].uses(n, defaults(kind))}
        assert {n for n in KINDS[kind].knobs if browser.knobs.part(n).isVisibleTo(browser.knobs)} == used, kind
        assert not any(f.isVisibleTo(browser.knobs) for n, f in browser.knobs.fields.items() if n not in used), kind
        assert not browser.knobs.reset.isEnabled() and browser.trial.needs_person == (KINDS[kind].person or KINDS[kind].where != "all")
        assert not browser.warning.isVisibleTo(browser), kind  # as it comes, nothing flashes too fast
    for ready in SHAPES:
        browser.choose(f"{store.SHAPE}{ready.id}")
        now = browser.trial.settings.model_dump()
        assert now == settings_of(ready) and not browser.warning.isVisibleTo(browser) and browser._name.text() == ready.name
        used = {n for n in KINDS["shape"].knobs if KINDS["shape"].uses(n, now)}
        assert {n for n in KINDS["shape"].knobs if browser.knobs.part(n).isVisibleTo(browser.knobs)} == used, ready.id
    browser.choose("strobe")
    browser.knobs.fields["speed"].box.setValue(100)
    assert browser.warning.isVisibleTo(browser)


def test_favorites_and_my_own(edit, browser):  # noqa: F811
    card = browser.cards["vhs"]
    wait(lambda: card.ready)
    QTest.mouseClick(card, LEFT, pos=card.star_box().center().toPoint())
    view(browser, browser.FAVORITES)
    assert visible(browser) == ["vhs"] and edit.settings.get("effects_favorite") == ["vhs"]
    browser.choose("rgb")
    browser.knobs.fields["strength"].box.setValue(33)
    browser.own.ask.click()
    browser.own.name.setText("Mine ñ!")  # QTest can only type plain letters
    QTest.keyClick(browser.own.name, Qt.Key.Key_Return)
    mine, = store.own("effect")
    assert mine.name == "Mine ñ!" and mine.settings["strength"] == 0.33 and visible(browser) == [mine.id] and browser.isVisible()
    browser.use.click()
    assert all_of(edit)[0].settings.strength == 0.33
    edit.commands.browse.emit("effect", ())
    assert browser._id == mine.id  # the last one that was used
    browser.remove.click()
    assert not store.own("effect") and browser._id == "rgb" and mine.id not in browser.cards
    view(browser, browser.OWN)
    assert not visible(browser)


def test_by_chance_and_without_the_effect(browser):
    view(browser, "light")
    browser.by_chance()
    assert KINDS[browser._id].group == "light"
    wait(lambda: len(browser.trial.takes) >= 5)
    browser.choose("negative")
    now = browser.trial._image.copy()
    QTest.mousePress(browser.trial, LEFT)
    assert browser.trial._image != now
    QTest.mouseRelease(browser.trial, LEFT)
    assert not browser.trial._bare


def test_change_one_that_is_there(edit):  # noqa: F811
    edit.commands.add_effect("glitch")
    first, = all_of(edit)
    edit.commands.set_layers([first.id], {"strength": 0.9}, "test")
    edit.side.inspector.effect.change.click()
    browser = edit.browsers["effect"]
    assert browser._id == "glitch" and browser._now["strength"] == 0.9 and not browser.whole.isVisibleTo(browser) and browser.use.text() == "Use this"
    browser.choose("shake")
    browser.use.click()
    now, = all_of(edit)
    assert now.id == first.id and now.settings.kind == "shake" and (now.start, now.end) == (first.start, first.end)


def test_transitions_in_the_browser(edit):  # noqa: F811
    edit.preview.show_edit_at(0.6)
    edit.commands.browse.emit("transition", ())
    browser = edit.browsers["transition"]
    assert set(visible(browser)) == set(passing.KINDS) and not browser.whole.isVisibleTo(browser)
    wait(lambda: any(t.share is not None for t in browser.trial.takes))
    browser.choose("cube")
    browser.knobs.way.setCurrentIndex(browser.knobs.way.findData("up"))
    browser.knobs.way.activated.emit(0)
    browser.long.box.setValue(0.3)
    browser.trial._t = 0.65
    browser.trial._paint_now()
    browser.use.click()
    layer, = all_of(edit, "transition")
    assert (layer.settings.kind, layer.settings.way, layer.clip_id) == ("cube", "up", "b") and layer.end - layer.start == pytest.approx(0.3)
    page = edit.side.inspector.transition
    assert edit.side.inspector.currentIndex() == edit.side.inspector.TRANSITION and page.knobs.way.currentData() == "up"
    page.all.click()
    assert browser._id == "cube" and browser.long.box.value() == 0.3
    browser.choose("heart")
    browser.use.click()
    changed, = all_of(edit, "transition")
    assert changed.id == layer.id and changed.settings.kind == "heart"


def test_the_settings_in_the_inspector(edit):  # noqa: F811
    edit.preview.show_edit_at(0.2)
    edit.commands.add_effect("spotlight")
    layer, page = all_of(edit)[0], edit.side.inspector.effect
    assert page.point.isVisibleTo(page) and not page.warning.isVisibleTo(page) and not page.whole.isChecked()
    page.knobs.fields["size"].box.setValue(20)
    assert all_of(edit)[0].settings.size == 0.2 and all_of(edit)[0].locked
    page.knobs.where.setCurrentIndex(page.knobs.where.findData("behind"))
    page.knobs.where.activated.emit(0)
    page.knobs.fades["fade_in"].box.setValue(0.5)
    now = all_of(edit)[0].settings
    assert now.where == "behind" and now.fade_in == 0.5 and page.knobs.reset.isEnabled()
    page.knobs.reset.click()
    assert all_of(edit)[0].settings.model_dump() == defaults("spotlight") | {"seed": layer.settings.seed}
    seed = layer.settings.seed
    page.knobs.other.click()
    assert all_of(edit)[0].settings.seed != seed
    page.whole.click()
    assert all_of(edit)[0].clip_id is None and all_of(edit)[0].end == WHOLE and page.whole.isChecked()
    page.whole.click()
    assert all_of(edit)[0].clip_id and all_of(edit)[0].end < 5
    edit.commands.add_effect("strobe", {"speed": 1})
    assert page.warning.isVisibleTo(page)
    edit.editor.select([l.id for l in all_of(edit)])
    assert not page.knobs.isVisibleTo(page) and edit.side.inspector.currentIndex() == edit.side.inspector.EFFECT
    edit.commands.add_effect("ticker", whole=True)
    page.knobs.text.setText("")
    QTest.keyClicks(page.knobs.text, "BREAKING 5!")
    assert next(l for l in all_of(edit) if l.settings.kind == "ticker").settings.text == "BREAKING 5!"


def test_on_the_timeline(edit):  # noqa: F811
    canvas = edit.timeline.canvas
    assert "fx" not in canvas.rows
    edit.preview.show_edit_at(0.1)
    edit.commands.add_effect("flash")
    edit.commands.add_effect("vhs", whole=True)
    edit.commands.add_effect("rgb")
    assert canvas.rows["fx"].height() > canvas.rows["video"].height() * 0.4 and len(all_of(edit)) == 3
    assert canvas._lanes["fx"] == 3 and len({canvas._lane[l.id] for l in all_of(edit)}) == 3
    edit.editor.select([])
    edit.side.tabs.setCurrentWidget(edit.side.edits)
    names = [r.text for r in edit.side.edits.edits.rows if r.kind == "effect"]
    assert len(names) == 3 and any("VHS" in n for n in names)
    edit.commands.set_track("fx", locked=True)
    edit.commands.add_effect("shake")
    edit.commands.browse.emit("effect", ())
    assert len(all_of(edit)) == 3 and not (edit.browsers.get("effect") and edit.browsers["effect"].isVisible())


def test_the_menus(edit):  # noqa: F811
    asked = []
    edit.commands.browse.disconnect()
    edit.commands.browse.connect(lambda what, ids: asked.append((what, ids)))
    grouped = {k: v for k, v in KINDS.items() if v.group not in DRAWN}
    for fill, groups, kinds, what in ((fill_effects, 9, grouped, "effect"), (fill_transitions, 5, passing.KINDS, "transition")):
        menu = QMenu()
        fill(menu, edit.commands)
        menu.actions()[0].trigger()
        assert asked.pop() == (what, ())
        inside = [a.text() for m in menu.actions() if m.menu() for a in m.menu().actions()]
        assert len([m for m in menu.actions() if m.menu()]) >= groups and sorted(inside) == sorted(k.name for k in kinds.values())
        next(a for m in menu.actions() if m.menu() for a in m.menu().actions() if a.text() == next(iter(kinds.values())).name).trigger()
        assert len(all_of(edit, what)) == 1
    edit.commands.browse_group.connect(asked.append)
    edit.commands.model_wanted.disconnect()
    edit.commands.model_wanted.connect(lambda: asked.append("model"))
    for group in DRAWN:
        menu = QMenu()
        fill_drawn(menu, edit.commands, group)
        menu.actions()[0].trigger()
        assert asked.pop() == group and {k.name for k in KINDS.values() if k.group == group} <= {a.text() for a in menu.actions()}
    menu = QMenu()
    fill_drawn(menu, edit.commands, "space")
    menu.actions()[1].trigger()
    assert asked.pop() == "model"
    QTest.keyClick(edit.timeline.canvas, Qt.Key.Key_F)
    wait(lambda: edit.browsers)
    assert edit.browsers["effect"].isVisible()
    edit.browsers["effect"].reject()


def test_drag_the_point_on_the_preview(edit):  # noqa: F811
    edit.preview.show_edit_at(0.2)
    edit.commands.add_effect("spotlight")
    wait(lambda: not edit.preview.screen_view.video_rect().isNull())
    edit.handles.refresh()
    assert edit.handles.isVisible()
    box = edit.preview.screen_view.video_rect()
    at = lambda x, y: QPoint(round(box.left() + x * box.width()), round(box.top() + y * box.height()))  # noqa: E731
    now = all_of(edit)[0].settings
    edit.handles.grab()
    QTest.mousePress(edit.handles, LEFT, pos=at(now.x, now.y))
    QTest.mouseMove(edit.handles, at(0.4, 0.4))
    QTest.mouseMove(edit.handles, at(0.25, 0.7))
    QTest.mouseRelease(edit.handles, LEFT, pos=at(0.25, 0.7))
    now = all_of(edit)[0].settings
    assert (now.x, now.y) == (pytest.approx(0.25, abs=0.02), pytest.approx(0.7, abs=0.02))
    edit.commands.add_effect("vhs", whole=True)  # nothing to point at
    edit.handles.refresh()
    assert not edit.handles.isVisible()


def test_every_effect_has_its_own_sliders(app):
    for what in ("effect", "transition"):
        knobs, said = Knobs(what), []
        knobs.changed.connect(lambda changes, name: said.append((changes, name)))
        for kind, known in store.kinds(what).items():
            knobs.show_settings(store.normal(what, kind))
            names = [f.name for n, f in knobs.fields.items() if n in known.knobs]
            assert len(names) == len(set(names)), kind
            assert not said, f"{kind}: showing it changed something"


def test_auto_edit_with_and_without(ready, dialog, fake):  # noqa: F811
    box = dialog.video_effects
    assert box.text() == "Video effects" and not box.isEnabled()  # without a genre there are none
    dialog.set_genre(chosen_of(GenreUse(id="tutorial", name="Tutorial")))
    dialog.cut.setChecked(False)
    assert box.isEnabled() and box.isChecked()
    auto_now(ready)
    layer, = (l for l in all_of(ready) if l.clip_id is None)
    assert layer.settings.kind == "progress" and "effect" in dialog._details.text()
    dialog.try_again_clicked.emit()
    dialog.set_genre(chosen_of(GenreUse(id="tutorial", name="Tutorial")))
    box.setChecked(False)
    auto_now(ready)
    assert not all_of(ready) and ready.settings.get("auto_edit")["video_effects"] is False
