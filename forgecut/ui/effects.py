"""The browser of the effects and transitions: cards that play, sliders with a preview on the user's own video, and
the user's own ones."""

import logging
import threading
import time
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QCheckBox, QDialog, QGridLayout, QHBoxLayout, QLineEdit, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from ..core.settings import Settings
from ..fusion.draw import wanted
from ..fx.kinds import KINDS, SAFE_FLASHES, flashes
from ..fx.passing import KINDS as PASSINGS
from ..fx.sample import length, picture, still
from ..fx.store import MODELS, Preset, What, delete_own, groups, id_of, kinds, presets, save_own
from ..fx.draw import needs_motion
from ..fx.tryout import FPS, HOLD, LONG, Place, Take, for_effect, for_transition, moved, people, shown
from ..graphics.overlays import Overlays
from ..plan.schema import EffectSettings
from ..plan.stack import needs_person
from . import theme
from .fields import Field
from .icons import icon
from .knobs import Knobs
from .widgets import Button, Empty, OneLine, label

log = logging.getLogger(__name__)
CARD = 146  # pixels wide
RECENT = 16
STAGE = (300, 260)  # the largest preview
FLASHES = f"This flashes more than {SAFE_FLASHES} times in a second. That can be dangerous for people with epilepsy, so make it slower or weaker."


@dataclass(frozen=True)
class Picked:
    """What the user wants."""

    what: What
    settings: dict
    whole: bool = False  # over the whole video
    long: float | None = None  # seconds of a transition


def as_image(pixels: np.ndarray) -> QImage:
    high, wide = pixels.shape[:2]
    return QImage(np.ascontiguousarray(pixels).tobytes(), wide, high, wide * 4, QImage.Format.Format_RGB32).copy()


def as_jpeg(picture: QImage, wide: int = 240) -> str:
    """A small copy, as base64."""
    small = picture.scaledToWidth(wide, Qt.TransformationMode.SmoothTransformation) if picture.width() > wide else picture
    data = QByteArray()
    out = QBuffer(data)
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    small.convertToFormat(QImage.Format.Format_RGB888).save(out, "JPG", 80)
    out.close()
    return bytes(data.toBase64()).decode()


def used_now(settings: Settings, what: What, preset_id: str) -> None:
    before = [i for i in settings.get(f"{what}s_recent", []) if i != preset_id]
    settings.set(f"{what}s_recent", [preset_id, *before][:RECENT])


class Card(QAbstractButton):
    """It plays while the mouse is on it, or the keyboard."""

    starred = Signal(str)
    opened = Signal()  # double click

    def __init__(self, preset: Preset):
        super().__init__()
        self.preset, self.favorite = preset, False
        self._settings = MODELS[preset.what].model_validate(preset.settings)
        self._still, self._image, self._t, self._star_hot = QImage(), QImage(), 0.0, False
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMouseTracking(True)
        self.setAccessibleName(f"{preset.name}: {preset.about}")
        self.setToolTip(preset.about)
        self.setFixedSize(CARD, self._film().height().__ceil__() + 32)
        self._timer = QTimer(self, interval=42)
        self._timer.timeout.connect(self._next)

    @property
    def ready(self) -> bool:
        return not self._still.isNull()

    def make_still(self) -> None:
        if not self.ready:
            self._still = as_image(still(self._settings, 176))
            if not self.playing:
                self._image = self._still
                self.update()

    @property
    def playing(self) -> bool:
        return self._timer.isActive()

    def play(self, on: bool) -> None:
        if on and not self.playing:
            self._t = 0.0
            self._timer.start()
        elif not on:
            self._timer.stop()
            self._image = self._still
            self.update()

    def _next(self) -> None:
        self._t = (self._t + 0.042) % length(self._settings)
        self._image = as_image(picture(self._settings, self._t, 176))
        self.update()

    def enterEvent(self, event):
        self.play(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._star_hot = False
        self.play(self.hasFocus() and self._by_keyboard)
        super().leaveEvent(event)

    _by_keyboard = False

    def focusInEvent(self, event):
        self._by_keyboard = event.reason() != Qt.FocusReason.MouseFocusReason
        if self._by_keyboard:
            self.play(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        if not self.underMouse():
            self.play(False)
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self.play(False)
        super().hideEvent(event)

    def _film(self) -> QRectF:
        return QRectF(4, 4, CARD - 8, (CARD - 8) * 9 / 16)

    def star_box(self) -> QRectF:
        return QRectF(self._film().right() - 27, self._film().top() + 3, 24, 24)

    def mouseMoveEvent(self, event):
        hot = self.star_box().contains(event.position())
        if hot != self._star_hot:
            self._star_hot = hot
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if self.star_box().contains(event.position()):
            self.starred.emit(self.preset.id)
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not self.star_box().contains(event.position()):
            self.opened.emit()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(QColor(theme.ACCENT if self.isChecked() or self.hasFocus() else theme.BORDER))
        painter.setBrush(QColor(theme.ACCENT_SOFT if self.isChecked() else theme.HOVER if self.underMouse() else theme.RAISED))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 7, 7)
        film, shape = self._film(), QPainterPath()
        shape.addRoundedRect(film, 4, 4)
        painter.save()
        painter.setClipPath(shape)
        if self._image.isNull():
            painter.fillRect(film, QColor(theme.STAGE))
        else:
            painter.drawImage(film, self._image)
        painter.restore()
        if self.favorite or self.underMouse():
            box = self.star_box()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 190 if self._star_hot else 130))
            painter.drawEllipse(box)
            star = icon("star_full" if self.favorite else "star", theme.ACCENT if self.favorite else theme.TEXT).pixmap(QSize(16, 16), self.devicePixelRatioF())
            painter.drawPixmap(QPointF(box.center().x() - 8, box.center().y() - 8), star)
        font = self.font()
        font.setPixelSize(theme.SMALL)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        room = QRectF(8, film.bottom() + 3, CARD - 16, 22)
        name = painter.fontMetrics().elidedText(self.preset.name, Qt.TextElideMode.ElideRight, int(room.width()))
        painter.drawText(room, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)


class Trial(QWidget):
    """The effect on the user's own video, or on a painted scene. It plays again and again."""

    failed = Signal()
    _got = Signal(int, object)  # which video, Take
    _known = Signal(int, object)  # which video, where the person is

    def __init__(self):
        super().__init__()
        self.setFixedHeight(STAGE[1])
        self.setAccessibleName("The effect on your video")
        self.setToolTip("Hold the mouse on it to see the video without the effect")
        self.settings = None
        self.long: float | None = None  # seconds of the transition
        self.takes: list[Take] = []
        self.masks: list[np.ndarray] = []
        self._image, self._bare = QImage(), False
        self._t, self._last, self._round, self._place, self._asked = 0.0, 0.0, 0, None, False
        self._files: Overlays | None = None  # the user's own files in the effect
        self._got.connect(self._add)
        self._known.connect(self._add_mask)
        self._timer = QTimer(self, interval=round(1000 / FPS))
        self._timer.timeout.connect(self._next)

    def open_at(self, place: Place | None, what: What) -> None:
        """`place` is None when there is no video yet."""
        self.close_all()
        self._place = place
        if place:
            self._files = Overlays(place.media.get, place.files)
            threading.Thread(target=self._read, args=(self._round, place, what, self.devicePixelRatioF()), daemon=True, name="effect").start()

    def close_all(self) -> None:
        self._round += 1
        self.takes, self.masks, self._asked, self._t = [], [], False, 0.0
        if self._files:
            self._files.close()
        self._files = None

    @property
    def media(self) -> dict:
        return self._place.media if self._place else {}

    def _films(self, t: float) -> dict[str, np.ndarray] | None:
        there = list(wanted(self.settings, t, "")) if self._files else []
        high, wide = self.takes[0].main.shape[:2]
        return self._files.films(there, wide, high, FPS) if there else None

    def _read(self, number: int, place: Place, what: What, sharp: float) -> None:
        try:
            for take in (for_effect if what == "effect" else for_transition)(place, tuple(round(n * sharp) for n in STAGE), lambda: number != self._round):
                self._got.emit(number, take)
        except Exception:
            log.exception("The video for the effect could not be read")

    def _look_for_person(self, number: int, takes: list[Take]) -> None:
        try:
            for mask in people(takes, lambda: number != self._round):
                self._known.emit(number, mask)
        except Exception:
            log.exception("The person could not be found")

    def _add(self, number: int, take: Take) -> None:
        if number == self._round:
            self.takes.append(take)
            self._paint_now()

    def _add_mask(self, number: int, mask: np.ndarray) -> None:
        if number == self._round:
            self.masks.append(mask)

    def show_settings(self, settings, again: bool = False) -> None:
        self.settings = settings
        if again:
            self._t = 0.0
        self._paint_now()

    def showEvent(self, _event):
        self._last = time.perf_counter()
        self._timer.start()

    def hideEvent(self, _event):
        self._timer.stop()

    def mousePressEvent(self, _event):
        self._bare = True
        self._paint_now()

    def mouseReleaseEvent(self, _event):
        self._bare = False
        self._paint_now()

    def _next(self) -> None:
        now = time.perf_counter()
        self._t, self._last = self._t + min(0.2, now - self._last), now
        self._paint_now()

    def _paint_now(self) -> None:
        if self.settings is None:
            return
        effect = isinstance(self.settings, EffectSettings)
        if not self.takes or not effect and not any(t.share is not None for t in self.takes):
            self._image = as_image(picture(self.settings, self._t, plain=self._bare and effect))
        elif effect:
            long = min(LONG, max(1.0, KINDS[self.settings.kind].long if self.settings.kind in KINDS else LONG))
            t = self._t % long
            number = min(len(self.takes) - 1, int(t * FPS))
            if not self._asked and self.needs_person and len(self.takes) >= round(LONG * FPS) - 1:
                self._asked = True
                threading.Thread(target=self._look_for_person, args=(self._round, list(self.takes)), daemon=True, name="person").start()
            mask = self.masks[number] if number < len(self.masks) else None
            motion = moved(self.takes[max(0, number - 1)], self.takes[number]) if needs_motion(self.settings) and not self._bare else None
            self._image = as_image(self.takes[number].main if self._bare else shown(self.takes[number], self.settings, t, long - t, mask, motion, self._films(t)))
        else:
            self._image = as_image(self._in_transition())
        self.update()

    @property
    def needs_person(self) -> bool:
        return isinstance(self.settings, EffectSettings) and needs_person(self.settings)

    def _in_transition(self) -> np.ndarray:
        inside = [t for t in self.takes if t.share is not None]
        first = self.takes.index(inside[0])
        before, after = self.takes[:first], self.takes[first + len(inside) :]
        long = self.long or PASSINGS[self.settings.kind].long
        t = self._t % (long + 2 * HOLD + 0.25)
        if t < HOLD and before:
            return before[min(len(before) - 1, int(t * FPS))].main
        if t < HOLD + long:
            return shown(inside[min(len(inside) - 1, max(0, int((t - HOLD) / long * len(inside))))], self.settings)
        return (after or inside)[min(len(after or inside) - 1, int((t - HOLD - long) * FPS))].main if after else np.zeros_like(inside[0].main)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor(theme.STAGE))
        if not self._image.isNull():
            size = self._image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            box = QRectF(0, 0, size.width(), size.height())
            box.moveCenter(QRectF(self.rect()).center())
            painter.drawImage(box, self._image)


class EffectBrowser(QDialog):
    picked = Signal(object)  # Picked

    ALL, FAVORITES, LAST, OWN = "", "*favorites", "*recent", "*own"
    TITLES = {"effect": "Effects", "transition": "Transitions"}

    def __init__(self, settings: Settings, what: What, parent: QWidget | None = None):
        super().__init__(parent)
        self._settings, self.what = settings, what
        self.setWindowTitle(self.TITLES[what])
        self.resize(1130, 720)
        self.cards: dict[str, Card] = {}
        self._id, self._now = "", {}
        self._group = QButtonGroup(self)
        self._lazy = QTimer(self, interval=0)
        self._lazy.timeout.connect(self._make_stills)
        sides = QHBoxLayout(self)
        sides.setContentsMargins(16, 14, 16, 16)
        sides.setSpacing(14)
        sides.addLayout(self._make_views())
        sides.addLayout(self._make_cards(), 1)
        sides.addWidget(self._make_side())

    # Building the window

    def _make_views(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(3)
        self.views = QButtonGroup(self)
        self._views: list[str] = []
        self._counts: dict[str, OneLine] = {}
        for view, name in ((self.ALL, f"All {self.TITLES[self.what].lower()}"), (self.FAVORITES, "Favorites"), (self.LAST, "Recently used"), (self.OWN, "My own"), *groups(self.what).items()):
            button = Button(name)
            button.setCheckable(True)
            button.setProperty("segment", True)
            button.setStyleSheet("text-align: left;")
            button.setFixedWidth(158)
            self.views.addButton(button, len(self._views))
            self._views.append(view)
            column.addWidget(button)
            if view == self.OWN:
                column.addSpacing(8)
        self.views.button(0).setChecked(True)
        self.views.idClicked.connect(self._filter)
        column.addStretch()
        return column

    def _make_cards(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Search {self.TITLES[self.what].lower()}, such as {'old film' if self.what == 'effect' else 'zoom'}")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName(f"Search {self.TITLES[self.what].lower()}")
        self.search.textChanged.connect(self._filter)
        chance = Button("Surprise me", "dice", tip="Picks one by chance")
        chance.clicked.connect(self.by_chance)
        row = QHBoxLayout()
        row.addWidget(self.search, 1)
        row.addWidget(chance)
        column.addLayout(row)
        self._inside = QWidget()
        self._grid = QGridLayout(self._inside)
        self._grid.setContentsMargins(0, 0, 6, 0)
        self._grid.setSpacing(8)
        self._titles: list[QWidget] = []
        self._scroll = QScrollArea(widgetResizable=True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setWidget(self._inside)
        self._none = Empty("fx", "Nothing here", "")
        self._list = QStackedWidget()
        self._list.addWidget(self._scroll)
        self._list.addWidget(self._none)
        self._list.setMinimumWidth(4 * CARD + 3 * 8 + 24)
        column.addWidget(self._list, 1)
        return column

    def _make_side(self) -> QWidget:
        side = QWidget()
        side.setFixedWidth(STAGE[0])
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.trial = Trial()
        column.addWidget(self.trial)
        self._name = OneLine("emptyTitle", Qt.TextElideMode.ElideRight)
        self._about = label(name="muted", wrap=True)
        column.addWidget(self._name)
        column.addWidget(self._about)
        inside = QWidget()
        under = QVBoxLayout(inside)
        under.setContentsMargins(0, 0, 4, 0)
        under.setSpacing(6)
        self.knobs = Knobs(self.what, media=lambda: self.trial.media, other=False)
        self.knobs.changed.connect(self._changed)
        under.addWidget(self.knobs)
        self.long = Field("Length", 0.1, 5, 0.6, unit=" s", decimals=1, far=2, long_name=True, tip="At most as long as the clips beside it")
        self.long.changed.connect(self._longer)
        self.long.setVisible(self.what == "transition")
        under.addWidget(self.long)
        self.whole = QCheckBox("Over the whole video")
        under.addWidget(self.whole)
        self.warning = label(FLASHES, "alert", wrap=True)
        under.addWidget(self.warning)
        under.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(inside)
        column.addWidget(scroll, 1)
        self.own = SaveOwn(self.what)
        self.own.saved.connect(self._saved)
        self.remove = Button(icon_name="trash", tip="Delete this one of mine")
        self.remove.clicked.connect(self._delete)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.own, 1)
        row.addWidget(self.remove, 0, Qt.AlignmentFlag.AlignBottom)
        column.addLayout(row)
        self.use = Button("Add at the playhead", "check", primary=True)
        self.use.setMinimumHeight(38)
        self.use.clicked.connect(self._use)
        column.addWidget(self.use)
        return side

    # Opening it

    def open_for(self, place: Place | None, now: dict | None = None, long: float | None = None, group: str = "") -> None:
        """`now` are the settings of the one that is changed, or None for a new one. With a `group`, only that one is shown first."""
        self._changes, self._before = now is not None, now
        self.use.setText("Use this" if self._changes else "Add at the playhead" if self.what == "effect" else "Add at the nearest cut")
        self.whole.setVisible(self.what == "effect" and not self._changes)
        self.search.clear()
        self.views.button(self._views.index(group) if group in self._views else 0).setChecked(True)
        self.own.back()
        self._load()
        self.trial.open_at(place, self.what)
        start = next((i for i, c in self.cards.items() if c.preset.settings.get("text") == now.get("text") and c.preset.kind == now["kind"]), now["kind"]) if now and now.get("comp") else id_of(now) if now else next((i for i in self._recent if i in self.cards), "glitch" if self.what == "effect" else "crossfade")
        if group and not now:
            start = next((i for i, c in self.cards.items() if c.preset.group == group and not c.preset.own), start)
        self.choose(start, now)
        if long:
            self.trial.long = long
            self.long.show_value(long)
        self._filter()
        self.open()
        self.search.setFocus()
        QTimer.singleShot(0, self, self._show_chosen)

    def _show_chosen(self) -> None:
        if self._id in self.cards:
            self._scroll.ensureWidgetVisible(self.cards[self._id], 0, 120)

    def done(self, result: int) -> None:
        self.trial.close_all()
        self._lazy.stop()
        super().done(result)

    def _load(self) -> None:
        before, self.cards = self.cards, {}
        for preset in presets(self.what):
            if preset.id in before and before[preset.id].preset == preset and before[preset.id].preset.settings == preset.settings:
                self.cards[preset.id] = before.pop(preset.id)
                continue
            card = Card(preset)
            card.clicked.connect(lambda _=False, i=preset.id: self.choose(i))
            card.opened.connect(self._use)
            card.starred.connect(self._star)
            self._group.addButton(card)
            self.cards[preset.id] = card
        for card in before.values():
            self._group.removeButton(card)
            self._grid.removeWidget(card)
            card.setParent(None)

    # Which cards are seen

    @property
    def _favorites(self) -> list[str]:
        return self._settings.get(f"{self.what}s_favorite", [])

    @property
    def _recent(self) -> list[str]:
        return self._settings.get(f"{self.what}s_recent", [])

    def _star(self, preset_id: str) -> None:
        now = self._favorites
        self._settings.set(f"{self.what}s_favorite", [i for i in now if i != preset_id] if preset_id in now else [*now, preset_id])
        self._filter()

    def _filter(self, *_) -> None:
        view, text, favorites = self._views[self.views.checkedId()], self.search.text().strip(), self._favorites
        order = [i for i in self._recent if i in self.cards] if view == self.LAST else list(self.cards)
        if view == self.FAVORITES:
            order = [i for i in order if i in favorites]
        elif view == self.OWN:
            order = [i for i in order if self.cards[i].preset.own]
        elif view not in (self.ALL, self.LAST):
            order = [i for i in order if self.cards[i].preset.group == view]
        order = [i for i in order if self.cards[i].preset.matches(text)]
        for title in self._titles:
            self._grid.removeWidget(title)
            title.setParent(None)
        self._titles = []
        for card in self.cards.values():
            self._grid.removeWidget(card)
            card.favorite = card.preset.id in favorites
        shown, row, column, last = set(order), 0, 0, None
        columns = max(1, (self._list.width() - 18) // (CARD + 8)) if self.isVisible() else 4
        for preset_id in order:
            card = self.cards[preset_id]
            part = "My own" if card.preset.own else card.preset.group_name
            if view == self.ALL and part != last:  # a title above every group
                row, column, last = row + 1 if column else row, 0, part
                title = label(part, "cardTitle")
                self._titles.append(title)
                self._grid.addWidget(title, row, 0, 1, columns)
                row += 1
            self._grid.addWidget(card, row, column)
            card.show()
            card.update()
            column += 1
            if column == columns:
                row, column = row + 1, 0
        for preset_id, card in self.cards.items():
            if preset_id not in shown:
                card.hide()
        self._grid.setRowStretch(self._grid.rowCount(), 0)
        for number in range(self._grid.rowCount()):
            self._grid.setRowStretch(number, 0)
        self._grid.setRowStretch(row + 1, 1)
        self._grid.setColumnStretch(columns, 1)
        self._list.setCurrentIndex(0 if order else 1)
        why = "Nothing is called like that. Try another word." if text else {
            self.FAVORITES: "Click the star on a card to keep it here.", self.LAST: "What you use comes here.",
            self.OWN: "Change the sliders of one, and press Save as my own. Then it is here for every video.",
        }.get(view, "")  # fmt: skip
        self._none.set_text(why)
        self._lazy.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.cards and self.isVisible():
            self._filter()

    def _make_stills(self) -> None:
        """A few at a time, first those that can be seen."""
        waiting = [c for c in self.cards.values() if not c.ready and not c.isHidden()]
        if not waiting:
            self._lazy.stop()
            return
        view = self._scroll.viewport().rect()
        seen = [c for c in waiting if view.intersects(c.rect().translated(c.mapTo(self._scroll.viewport(), c.rect().topLeft())))]
        until = time.perf_counter() + 0.012
        for card in seen or waiting:
            card.make_still()
            if time.perf_counter() > until:
                break

    # The one that is chosen

    def choose(self, preset_id: str, settings: dict | None = None) -> None:
        if preset_id not in self.cards:
            return
        preset = self.cards[preset_id].preset
        for card in self.cards.values():
            card.setFocusPolicy(Qt.FocusPolicy.StrongFocus if card.preset.id == preset_id else Qt.FocusPolicy.ClickFocus)
        self.cards[preset_id].setChecked(True)
        self._id, self._now = preset_id, dict(settings or preset.settings) | ({} if settings else self._kept(preset))
        self._name.setText(preset.name)
        self._about.setText(preset.about)
        self.remove.setVisible(preset.own)
        self.own.suggest(preset.name if preset.own else "")
        if self.what == "effect":
            self.whole.setChecked(preset.kind in KINDS and KINDS[preset.kind].whole)
        else:
            self.trial.long = self.long.normal = PASSINGS[preset.kind].long
            self.long.show_value(self.long.normal)
        self.knobs.show_settings(self._now)
        self._show(again=True)

    def _kept(self, preset) -> dict:
        """What the user wrote and chose stays when a title becomes another title."""
        old, new = (KINDS.get(k) for k in ((self._before or {}).get("kind"), preset.kind))
        if self.what != "effect" or preset.own or old is None or new is None or old.group != new.group:
            return {}
        if preset.kind == "shape":
            return {name: self._before[name] for name in ("move_x", "move_y", "media_id")}
        return {name: self._before[name] for name in ("text", "media_id") if name in old.knobs and name in new.knobs and self._before[name] not in ("", old.knobs[name].normal)}

    _before: dict | None = None

    def by_chance(self) -> None:
        shown = [i for i, card in self.cards.items() if not card.isHidden() and i != self._id]
        if shown:
            self.choose(shown[int(np.random.default_rng().integers(len(shown)))])
            self._show_chosen()

    def _changed(self, changes: dict, _what: str) -> None:
        self._now |= changes
        self._show()

    def _longer(self, seconds: float) -> None:
        self.trial.long = seconds

    def _show(self, again: bool = False) -> None:
        settings = MODELS[self.what].model_validate(self._now)
        self.trial.show_settings(settings, again)
        self.warning.setVisible(self.what == "effect" and flashes(settings) > SAFE_FLASHES)

    def _use(self) -> None:
        if not self._id:
            return
        used_now(self._settings, self.what, self._id)
        done = Picked(self.what, dict(self._now), self.what == "effect" and self.whole.isChecked(), self.long.box.value() if self.what == "transition" else None)
        self.accept()
        self.picked.emit(done)

    def _saved(self, name: str) -> None:
        preset = save_own(self.what, name, self._now)
        self._load()
        self.choose(preset.id)
        self.search.clear()
        self.views.button(self._views.index(self.OWN)).setChecked(True)
        self._filter()

    def _delete(self) -> None:
        preset = self.cards[self._id].preset
        if preset.own:
            delete_own(preset.id)
            self._load()
            self.choose(preset.kind if preset.kind in self.cards else next(iter(self.cards)))
            self._filter()


class SaveOwn(QStackedWidget):
    """A button, and after a click the place for the name."""

    saved = Signal(str)

    def __init__(self, what: What):
        super().__init__()
        self._what, self._suggested = what, ""
        self.ask = Button("Save as my own…", "save", tip="Keeps these settings for all videos")
        self.ask.clicked.connect(self._open)
        self.name = QLineEdit(maxLength=40)
        self.name.setPlaceholderText("Name")
        self.name.setAccessibleName(f"Name of my {what}")
        self.name.returnPressed.connect(self._save)
        done = Button("Save")
        done.clicked.connect(self._save)
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.name, 1)
        row.addWidget(done)
        self.addWidget(self.ask)
        self.addWidget(line)
        self.setSizePolicy(self.sizePolicy().Policy.Preferred, self.sizePolicy().Policy.Fixed)

    def suggest(self, name: str) -> None:
        self._suggested = name
        self.back()

    def back(self) -> None:
        self.setCurrentIndex(0)

    def _open(self) -> None:
        self.name.setText(self._suggested)
        self.setCurrentIndex(1)
        self.name.setFocus()
        self.name.selectAll()

    def _save(self) -> None:
        if name := " ".join(self.name.text().split()):
            self.back()
            self.saved.emit(name)


def name_for(what: What, settings: dict) -> str:
    known = kinds(what).get(settings["kind"])
    return known.name if known else settings.get("text") or "Fusion effect" if settings.get("comp") else "Unknown"
