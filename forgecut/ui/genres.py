"""The genre gallery: cards with little films, ideas for this video, mixing, and a try on the user's own video."""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QDialog, QFormLayout, QGridLayout, QHBoxLayout, QLineEdit, QProgressBar, QScrollArea, QStackedWidget, QVBoxLayout, QWidget
from shiboken6 import isValid

from ..analysis.analyzer import Analyzer
from ..captions.layout import fits
from ..core.settings import Settings
from ..genres.describe import told
from ..genres.genre import CLEAN, Genre, mix, used, with_level
from ..genres.learn import from_plan
from ..genres.sample import HIGH, LENGTH, WIDE, picture, still
from ..genres.store import all_genres, delete_own, is_own, resolve, save_own
from ..genres.suggest import Suggestion, suggest, traits
from ..genres.tryout import FPS, MOST, Video, shaped, try_on
from ..plan.schema import GenreUse
from ..plan.timing import format_of
from ..render.colors import Grader
from . import theme
from .analysis import STEPS, ready
from .fields import Field
from .icons import icon
from .subtitles import Choice
from .widgets import Button, Empty, Notice, OneLine, label

log = logging.getLogger(__name__)
LEVEL_NAMES = (("light", "Light"), ("normal", "Normal"), ("strong", "Strong"))
GROUPS = (("social", "Social"), ("film", "Film"), ("topic", "Topics"), ("work", "Work and school"))
RECENT = 6
COLUMNS = 3


@dataclass(frozen=True)
class Chosen:
    """`use` is what the edit remembers, None for Clean. `genre` is mixed, and has its intensity."""

    genre: Genre
    use: GenreUse | None


def chosen_of(use: GenreUse | None, genres: list[Genre] | None = None) -> Chosen:
    """A genre that was deleted counts as Clean."""
    genres = all_genres() if genres is None else genres
    if use is None or use.id not in {g.id for g in genres}:
        return Chosen(CLEAN, None)
    return Chosen(resolve(use, genres), use)


def as_image(pixels) -> QImage:
    return QImage(pixels.tobytes(), WIDE, HIGH, WIDE * 4, QImage.Format.Format_RGB32).copy()


def remember(settings: Settings, genre_id: str) -> None:
    before = [i for i in settings.get("genres_recent", []) if i != genre_id]
    settings.set("genres_recent", [genre_id, *before][:RECENT])


class Film(QWidget):
    """The little film of a genre, computed while it plays."""

    def __init__(self):
        super().__init__()
        self._genre, self._grader, self._t = CLEAN, Grader(), 0.0
        self._image = QImage()
        self._timer = QTimer(self, interval=42)
        self._timer.timeout.connect(self._next)

    def show_genre(self, genre: Genre) -> None:
        self._genre = genre
        self._paint_now()

    def heightForWidth(self, width: int) -> int:
        return round(width * HIGH / WIDE)

    def showEvent(self, _event):
        self._timer.start()

    def hideEvent(self, _event):
        self._timer.stop()

    def _next(self) -> None:
        self._t = (self._t + 0.042) % LENGTH
        self._paint_now()

    def _paint_now(self) -> None:
        self._image = as_image(picture(self._genre, self._t, self._grader))
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 6, 6)
        painter.setClipPath(shape)
        painter.drawImage(QRectF(self.rect()), self._image)


class Still(QWidget):
    """One picture of a genre."""

    def __init__(self):
        super().__init__()
        self._image = QImage()
        self.setFixedSize(96, 54)

    def show_genre(self, genre: Genre) -> None:
        self._image = as_image(still(genre, Grader()))
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 4, 4)
        painter.setClipPath(shape)
        painter.drawImage(QRectF(self.rect()), self._image)


class _Stills:
    """Makes the pictures of the cards that are seen, one after the other, so the window never waits for them."""

    def __init__(self):
        self._cards: list[GenreCard] = []

    def want(self, card: "GenreCard") -> None:
        if card not in self._cards:
            self._cards.append(card)
            if len(self._cards) == 1:
                QTimer.singleShot(0, self._next)

    def _next(self) -> None:
        card = self._cards[0]
        try:
            if isValid(card) and card.isVisible():
                card.make_still()
        except Exception:  # such as no memory. The card stays without its picture, the others go on
            log.exception("The picture of a genre could not be made")
            card.make_plain()
        del self._cards[0]
        if self._cards:
            QTimer.singleShot(5, self._next)


_stills = _Stills()


class GenreCard(QAbstractButton):
    """It plays while the mouse is on it, or the keyboard."""

    starred = Signal(str)
    opened = Signal()  # double click

    def __init__(self, genre: Genre, grader: Grader):
        super().__init__()
        self.genre, self._grader, self._t = genre, grader, 0.0
        self.reason, self.favorite = "", False
        self._still = self._image = QImage()  # comes when the card is seen for the first time
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMouseTracking(True)
        self.setAccessibleName(f"{genre.name}: {genre.about}")
        self._timer = QTimer(self, interval=42)
        self._timer.timeout.connect(self._next)
        self._star_hot = False

    def make_still(self) -> None:
        if self._still.isNull():
            self._still = as_image(still(self.genre, self._grader))
            if not self.playing:
                self._image = self._still
                self.update()

    def make_plain(self) -> None:
        self._still = QImage(1, 1, QImage.Format.Format_RGB32)
        self._still.fill(QColor(theme.HOVER))
        self._image = self._still

    def set_reason(self, reason: str) -> None:
        self.reason = reason
        self.setToolTip(reason or self.genre.about)
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(238, 134 + 78)

    minimumSizeHint = sizeHint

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
        self._t = (self._t + 0.042) % LENGTH
        self._image = as_image(picture(self.genre, self._t, self._grader))
        self.update()

    def enterEvent(self, event):
        self.play(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._star_hot = False
        self.play(self.hasFocus() and self.focusReason_)
        super().leaveEvent(event)

    focusReason_ = False  # whether the keyboard brought the focus here

    def focusInEvent(self, event):
        self.focusReason_ = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        if self.focusReason_:
            self.play(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.focusReason_ = False
        if not self.underMouse():
            self.play(False)
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self.play(False)
        super().hideEvent(event)

    def _film(self) -> QRectF:
        return QRectF(5, 5, self.width() - 10, (self.width() - 10) * HIGH / WIDE)

    def star_box(self) -> QRectF:
        return QRectF(self._film().right() - 32, self._film().top() + 4, 28, 28)

    def mouseMoveEvent(self, event):
        hot = self.star_box().contains(event.position())
        if hot != self._star_hot:
            self._star_hot = hot
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if self.star_box().contains(event.position()) and self.genre.id != CLEAN.id:
            self.starred.emit(self.genre.id)
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not self.star_box().contains(event.position()):
            self.opened.emit()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        lit = self.isChecked() or self.hasFocus()
        painter.setPen(QColor(theme.ACCENT if lit else theme.BORDER))
        painter.setBrush(QColor(theme.ACCENT_SOFT if self.isChecked() else theme.HOVER if self.underMouse() else theme.RAISED))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        film, shape = self._film(), QPainterPath()
        shape.addRoundedRect(film, 5, 5)
        painter.save()
        painter.setClipPath(shape)
        if self._still.isNull():
            painter.fillRect(film, QColor(theme.HOVER))
            _stills.want(self)
        painter.drawImage(film, self._image)
        painter.restore()
        if self.genre.id != CLEAN.id and (self.favorite or self.underMouse()):
            box = self.star_box()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 190 if self._star_hot else 130))
            painter.drawEllipse(box)
            star = icon("star_full" if self.favorite else "star", theme.ACCENT if self.favorite else theme.TEXT).pixmap(QSize(18, 18), self.devicePixelRatioF())
            painter.drawPixmap(QPointF(box.center().x() - 9, box.center().y() - 9), star)
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        top = film.bottom() + 6
        painter.drawText(QRectF(10, top, self.width() - 20, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.genre.name)
        font = QFont(self.font())
        font.setPixelSize(theme.SMALL)
        painter.setFont(font)
        painter.setPen(QColor(theme.ACCENT if self.reason else theme.MUTED))
        painter.drawText(QRectF(10, top + 21, self.width() - 20, self.height() - top - 25), Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self.reason or self.genre.about)


class Loop(QWidget):
    """A few seconds of the user's video, again and again."""

    def __init__(self):
        super().__init__()
        self.images: list[QImage] = []
        self.text = ""
        self.at = 0
        self.setSizePolicy(self.sizePolicy().Policy.Expanding, self.sizePolicy().Policy.Expanding)
        self.setMinimumSize(200, 200)

    def show_images(self, images: list[QImage], text: str = "") -> None:
        self.images, self.text = images, text
        self.update()

    def show_at(self, number: int) -> None:
        self.at = number
        if self.images:
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor(theme.STAGE))
        if self.images:
            image = self.images[min(self.at, len(self.images) - 1)]
            size = image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            box = QRectF(0, 0, size.width(), size.height())
            box.moveCenter(QRectF(self.rect()).center())
            painter.drawImage(box, image)
        elif self.text:
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(self.rect().adjusted(12, 0, -12, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.text)


class GenreGallery(QDialog):
    chosen = Signal(object)  # Chosen

    _made = Signal(int, int, object)  # try, number, pictures
    _tried = Signal(int, str)  # try, problem

    CARDS, TRY = range(2)

    def __init__(self, settings: Settings, analyzer: Analyzer, model: Callable, card: Callable, parent: QWidget | None = None):
        """`model` and `card` are asked when an analysis starts."""
        super().__init__(parent)
        self.setWindowTitle("Choose a genre")
        self.resize(1100, 700)
        self._settings, self._analyzer, self._model, self._card = settings, analyzer, model, card
        self._video: Video | None = None  # what is suggested for and tried on
        self._now: GenreUse | None = None  # what was chosen before
        self._id = CLEAN.id
        self._grader, self._round = Grader(), 0
        self._after: Callable | None = None  # what waits for the analysis
        self._asked: set[str] = set()
        self._suggested: list[Suggestion] = []
        self.cards: dict[str, GenreCard] = {}
        self._group = QButtonGroup(self)
        self._made.connect(self._show_loop)
        self._tried.connect(self._try_ended)
        analyzer.changed.connect(self._analysis_changed)
        analyzer.failed.connect(self._analysis_failed)
        self._clock = QTimer(self, interval=round(1000 / FPS))
        self._clock.timeout.connect(self._tick)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._make_cards())
        self.pages.addWidget(self._make_try())
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 14, 18, 16)
        column.setSpacing(10)
        self._top = QWidget()
        self._top.setLayout(self._make_top())
        column.addWidget(self._top)
        self.notice = Notice()
        column.addWidget(self.notice)
        self._waiting = QWidget()
        row = QHBoxLayout(self._waiting)
        row.setContentsMargins(0, 0, 0, 0)
        self._step, self._bar = OneLine("muted"), QProgressBar(textVisible=False, maximum=1000)
        self._stop = Button("Cancel")
        self._stop.clicked.connect(self._cancel)
        row.addWidget(self._step, 1)
        row.addWidget(self._bar, 1)
        row.addWidget(self._stop)
        self._waiting.hide()
        column.addWidget(self._waiting)
        column.addWidget(self.pages, 1)

    def open_for(self, video: Video | None, now: GenreUse | None) -> None:
        self._video, self._suggested = video, []
        for button in (self.ideas, self.trying):
            button.setVisible(video is not None)
        self.notice.hide()
        self._save_row.hide()
        self.save_own.show()
        self.search.clear()
        self.views.button(0).setChecked(True)
        self._load(now)
        self._scroll.verticalScrollBar().setValue(0)
        self.open()

    # Building the window

    def _make_top(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search genres")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search genres")
        self.search.setMaximumWidth(240)
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.search, 1)
        self.views = QButtonGroup(self)
        for number, name in ((0, "All"), *((3 + n, name) for n, (_, name) in enumerate(GROUPS)), (1, "Favorites"), (2, "Recent")):
            button = Button(name, tip="The genres you used last" if number == 2 else "")
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.views.addButton(button, number)
            row.addWidget(button)
        self.views.button(0).setChecked(True)
        self.views.idClicked.connect(self._filter)
        self.views.idClicked.connect(lambda _: self._scroll.verticalScrollBar().setValue(0))
        row.addStretch()
        self.ideas = Button("Suggest a genre", "magic", tip="The three genres that fit this video best, and why")
        self.ideas.clicked.connect(self.suggest)
        row.addWidget(self.ideas)
        return row

    def _make_cards(self) -> QWidget:
        page = QWidget()
        sides = QHBoxLayout(page)
        sides.setContentsMargins(0, 0, 0, 0)
        sides.setSpacing(14)
        inside = QWidget()
        self._grid = QGridLayout(inside)
        self._grid.setContentsMargins(0, 0, 6, 0)
        self._grid.setSpacing(10)
        self._scroll = QScrollArea(widgetResizable=True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setWidget(inside)
        self._none = Empty("genre", "No genres here", "")
        self._list = QStackedWidget()
        self._list.addWidget(self._scroll)
        self._list.addWidget(self._none)
        sides.addWidget(self._list, 1)

        side = QWidget()
        side.setFixedWidth(300)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.film = Film()
        self.film.setFixedHeight(round(300 * HIGH / WIDE))
        self._name = OneLine("emptyTitle", Qt.TextElideMode.ElideRight)
        column.addWidget(self.film)
        column.addWidget(self._name)
        facts = QWidget()
        self._facts = QFormLayout(facts)
        self._facts.setContentsMargins(0, 0, 6, 0)
        self._facts.setHorizontalSpacing(10)
        self._facts.setVerticalSpacing(3)
        self._facts.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(facts)
        column.addWidget(scroll, 1)
        self._more = QWidget()
        more = QVBoxLayout(self._more)
        more.setContentsMargins(0, 0, 0, 0)
        more.setSpacing(6)
        self.levels = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(label("Intensity", "muted"))
        for number, (_, name) in enumerate(LEVEL_NAMES):
            button = Button(name)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.levels.addButton(button, number)
            row.addWidget(button, 1)
        self.levels.button(1).setChecked(True)
        self.levels.idClicked.connect(self._changed)
        more.addLayout(row)
        self.other = Choice("Mix with")
        self.other.activated.connect(self._changed)
        self.share = Field("Share", 0.1, 0.9, 0.7, show_as=100, unit=" %")
        self.share.changed.connect(self._changed)
        more.addWidget(self.other)
        more.addWidget(self.share)
        column.addWidget(self._more)
        self._save_row = QWidget()
        row = QHBoxLayout(self._save_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.own_name = QLineEdit()
        self.own_name.setMaxLength(40)
        self.own_name.setPlaceholderText("Name of my genre")
        self.own_name.setAccessibleName("Name of my genre")
        self.own_name.returnPressed.connect(self._save)
        self._save_now = Button("Save")
        self._save_now.clicked.connect(self._save)
        row.addWidget(self.own_name, 1)
        row.addWidget(self._save_now)
        self._save_row.hide()
        self.save_own = Button("Save as my genre…", "save")
        self.save_own.clicked.connect(self._ask_name)
        self.remove = Button(icon_name="trash", tip="Delete this genre of mine")
        self.remove.clicked.connect(self._delete)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.save_own, 1)
        row.addWidget(self.remove)
        column.addWidget(self._save_row)
        column.addLayout(row)
        self.trying = Button("Try on my video", "play", tip="See a few seconds of your own video in up to three genres")
        self.trying.clicked.connect(self.try_now)
        self.use = Button("Use this genre", "check", primary=True)
        self.use.setMinimumHeight(38)
        self.use.clicked.connect(self._use)
        column.addWidget(self.trying)
        column.addWidget(self.use)
        sides.addWidget(side)
        return page

    def _make_try(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.loops, self.tried, self._takes = [], [], []
        for number in range(MOST):
            place = QVBoxLayout()
            place.setSpacing(8)
            which, loop = Choice(f"Genre {number + 1}"), Loop()
            which.activated.connect(lambda _: self._render())
            take = Button("Use this genre", "check", primary=True)
            take.clicked.connect(lambda _=False, n=number: self._take(n))
            for part in (which, loop, take):
                place.addWidget(part, 1000 if part is loop else 0)
            place.addStretch(1)
            self.loops.append(loop)
            self.tried.append(which)
            self._takes.append(take)
            row.addLayout(place, 1)
        column.addLayout(row, 1)
        under = QHBoxLayout()
        back = Button("Back to the genres", "back")
        back.clicked.connect(self._back)
        under.addWidget(back)
        under.addWidget(label("The same moment of your video in every genre, without sound.", "hint"), 1)
        column.addLayout(under)
        return page

    # The cards

    def _load(self, now: GenreUse | None) -> None:
        self.genres = all_genres()
        before, self.cards = self.cards, {}
        for genre in (CLEAN, *self.genres):
            if genre.id in before and before[genre.id].genre == genre:
                self.cards[genre.id] = before.pop(genre.id)
                continue
            card = GenreCard(genre, self._grader)
            card.clicked.connect(lambda _=False, i=genre.id: self.choose(i))
            card.opened.connect(self._use)
            card.starred.connect(self._star)
            self._group.addButton(card)
            self.cards[genre.id] = card
        for card in before.values():  # deleted, or replaced by a newer one
            self._group.removeButton(card)
            self._grid.removeWidget(card)
            card.setParent(None)
        self._now = chosen_of(now, self.genres).use
        self.levels.button([i for i, _ in LEVEL_NAMES].index(self._now.level if self._now else "normal")).setChecked(True)
        self.share.show_value(self._now.share if self._now and self._now.other else 0.7)
        self.choose(self._now.id if self._now else CLEAN.id, self._now.other if self._now else "")
        self._filter()

    @property
    def _favorites(self) -> list[str]:
        return self._settings.get("genres_favorite", [])

    def _star(self, genre_id: str) -> None:
        now = self._favorites
        self._settings.set("genres_favorite", [i for i in now if i != genre_id] if genre_id in now else [*now, genre_id])
        self._filter()

    def _filter(self, *_) -> None:
        """Which cards are seen, and in what order."""
        view, text = self.views.checkedId(), self.search.text().lower().strip()
        favorites, recent = self._favorites, self._settings.get("genres_recent", [])
        reasons = {s.genre.id: s.reason for s in self._suggested}
        order = [CLEAN.id, *(g.id for g in self.genres)]
        if view == 1:
            order = [i for i in order if i in favorites]
        elif view == 2:
            order = [i for i in recent if i in self.cards]
        elif view > 2:
            order = [g.id for g in self.genres if g.group == GROUPS[view - 3][0]]
        elif reasons and not text:
            order = [*reasons, *(i for i in order if i not in reasons)]

        def fits_search(genre: Genre) -> bool:
            words = " ".join([genre.name, genre.about, genre.suits.why, *genre.music.moods, *genre.suits.words]).lower()
            return all(part in words for part in text.split())

        shown = [i for i in order if not text or fits_search(self.cards[i].genre)]
        for genre_id, card in self.cards.items():
            self._grid.removeWidget(card)
            card.favorite = genre_id in favorites
            card.set_reason(reasons.get(genre_id, ""))
            card.setVisible(genre_id in shown)
        for number, genre_id in enumerate(shown):
            self._grid.addWidget(self.cards[genre_id], number // COLUMNS, number % COLUMNS)
        for column in range(COLUMNS):
            self._grid.setColumnStretch(column, 1)
        for number in range(self._grid.rowCount()):
            self._grid.setRowStretch(number, 0)
        self._grid.setRowStretch(len(shown) // COLUMNS + 1, 1)
        self.shown = shown
        self._list.setCurrentIndex(0 if shown else 1)

    def choose(self, genre_id: str, other: str | None = None) -> None:
        self._id = genre_id if genre_id in self.cards else CLEAN.id
        self.cards[self._id].setChecked(True)
        wanted = self.other.currentData() if other is None else other
        self.other.clear()
        self.other.addItem("Don't mix it", "")
        for genre in self.genres:
            if genre.id != self._id:
                self.other.addItem(f"Mix with {genre.name}", genre.id)
        self.other.setCurrentIndex(max(0, self.other.findData(wanted)))
        self._changed()

    def _changed(self, *_) -> None:
        now = self.now()
        clean = now.use is None
        self._more.setVisible(not clean)
        self.share.setVisible(bool(self.other.currentData()))
        self.remove.setVisible(is_own(self._id))
        self._name.setText(now.use.name if now.use else CLEAN.name)
        self.film.show_genre(now.genre)
        while self._facts.rowCount():
            self._facts.removeRow(0)
        for name, text in told(now.genre):
            shown = label(text, wrap=True)
            shown.setStyleSheet(f"font-size: {theme.SMALL}px;")
            part = label(name, "muted")
            part.setAlignment(Qt.AlignmentFlag.AlignTop)
            self._facts.addRow(part, shown)
        self.save_own.setText("Save my edit as a genre…" if self._saves_edit(now) else "Save as my genre…")
        self.save_own.setToolTip("The colors, transitions, zooms and subtitles of your edit become a new card" if self._saves_edit(now) else "This choice, with its mix and intensity, becomes a new card")
        self.save_own.setEnabled(not clean or self._has_edit)

    @property
    def _has_edit(self) -> bool:
        return self._video is not None and self._video.edited

    def _saves_edit(self, now: Chosen) -> bool:
        """Nothing else was chosen here, so the style of the edit is what the user has in mind."""
        return self._has_edit and now.use == self._now

    def now(self) -> Chosen:
        genre = self.cards[self._id].genre
        if genre.id == CLEAN.id:
            return Chosen(CLEAN, None)
        other = next((g for g in self.genres if g.id == self.other.currentData()), None)
        level, share = LEVEL_NAMES[self.levels.checkedId()][0], round(self.share.box.value() / 100, 2)
        return Chosen(with_level(mix(genre, other, share) if other else genre, level), used(genre, level, other, share if other else 1.0))

    def _use(self) -> None:
        self._finish(self.now())

    def _finish(self, now: Chosen) -> None:
        if self._has_edit:
            self._need(lambda: self._done_with(now))
        else:
            self._done_with(now)

    def _done_with(self, now: Chosen) -> None:
        if now.use:
            for genre_id in filter(None, (now.use.other, now.use.id)):
                remember(self._settings, genre_id)
        self.accept()
        self.chosen.emit(now)

    # The user's own genres

    def _ask_name(self) -> None:
        self._save_row.show()
        self.save_own.hide()
        if is_own(self._id):
            self.own_name.setText(self.cards[self._id].genre.name)
        self.own_name.setFocus()

    def _save(self) -> None:
        """The style of the edit that is there, or else what is chosen here."""
        name = self.own_name.text().strip()
        if not name:
            self.own_name.setFocus()
            return
        now = self.now()
        if self._saves_edit(now):
            media = self._video.media
            genre = from_plan(self._video.plan, now.genre, format_of(self._video.plan, media.get))
            about = "The style of my own edit"
        else:
            genre, about = now.genre, f"Made from {now.use.name if now.use else CLEAN.name}"
        try:
            made = save_own(genre, name, about)
        except OSError as e:
            log.warning("Can't save the genre: %s", e)
            self.notice.show_text("Your genre could not be saved. Is there enough room on this drive?")
            return
        self._save_row.hide()
        self.save_own.show()
        self.own_name.clear()
        self.search.clear()
        self.views.button(0).setChecked(True)
        before = self._now
        self._load(used(made))
        self._now = before
        self._changed()
        self._scroll.ensureWidgetVisible(self.cards[made.id])

    def _delete(self) -> None:
        delete_own(self._id)
        self._load(None)

    # Ideas, and trying it. Both need the analysis of the video.

    def _need(self, then: Callable) -> None:
        self.notice.hide()
        self._after, self._asked = then, set()
        self._go_on()

    def _go_on(self) -> None:
        if self._after is None or self._video is None:
            return
        language = self._settings.get("speech_language", "auto")
        for media_id, item in self._video.shown.items():
            if ready(item, self._analyzer.result(media_id), language):
                continue
            self._waiting.show()
            if self._analyzer.work(media_id):
                return
            if media_id in self._asked:
                if self._analyzer.result(media_id) is not None:
                    self._fail(f"{item.path.name} could not be analyzed.")
                return
            self._asked.add(media_id)
            self._step.setText(f"Analyzing {item.path.name}")
            self._analyzer.analyze(item, self._model().id, language, self._card())
            return
        then, self._after = self._after, None
        self._waiting.hide()
        then()

    def _analysis_changed(self, media_id: str) -> None:
        if self._after is None or media_id not in self._video.shown:
            return
        work = self._analyzer.work(media_id)
        if not work:
            self._go_on()
        elif work.step:
            self._step.setText(f"{STEPS[work.step]}. Step {work.steps.index(work.step) + 1} of {len(work.steps)}")
            self._bar.setValue(round(work.done * 1000))

    def _analysis_failed(self, media_id: str, message: str) -> None:
        if self._after is not None and media_id in self._video.shown:
            self._fail(message)

    def _fail(self, text: str) -> None:
        self._after = None
        self._waiting.hide()
        self.notice.show_text(text)

    def _cancel(self) -> None:
        self._after = None
        self._waiting.hide()
        for media_id in self._asked:
            self._analyzer.cancel(media_id)

    def suggest(self) -> None:
        self._need(self._suggest_now)

    def _found(self) -> dict:
        return {m: self._analyzer.result(m) for m in self._video.shown}

    def _suggest_now(self) -> None:
        found = self._found()
        self._suggested = suggest(self.genres, traits([(item.duration, found[m]) for m, item in self._video.shown.items()]))
        self.views.button(0).setChecked(True)
        self.search.clear()
        self._filter()
        self._scroll.verticalScrollBar().setValue(0)
        if self._suggested:
            self.levels.button([i for i, _ in LEVEL_NAMES].index("normal")).setChecked(True)
            self.choose(self._suggested[0].genre.id, "")

    def try_now(self) -> None:
        self._need(self._open_try)

    def _open_try(self) -> None:
        """The chosen genre first, and then the ones that fit the video best."""
        now = self.now()
        found = self._found()
        best = suggest(self.genres, traits([(item.duration, found[m]) for m, item in self._video.shown.items()]), len(self.genres))
        first = [now.use.id if now.use else CLEAN.id]
        ids = first + [i for i in dict.fromkeys([*self._settings.get("genres_favorite", []), *(s.genre.id for s in best)]) if i in self.cards and i not in first]
        self._first = now
        for number, which in enumerate(self.tried):
            which.clear()
            which.addItem("Nothing", None)
            which.addItem(CLEAN.name, CLEAN.id)
            for genre in self.genres:
                which.addItem(genre.name, genre.id)
            if now.use and (now.use.other or now.use.level != "normal"):
                level = "" if now.use.level == "normal" else f", {now.use.level}"
                which.insertItem(1, now.use.name + level, "now")
            wanted = "now" if number == 0 and which.findData("now") > 0 else ids[number] if number < len(ids) else None
            which.setCurrentIndex(max(0, which.findData(wanted)))
        self._top.hide()
        self.pages.setCurrentIndex(self.TRY)
        self._render()

    def _of(self, number: int) -> Chosen | None:
        """What the column shows. The intensity of a single genre is the one that was chosen."""
        which = self.tried[number].currentData()
        if which is None:
            return None
        if which == "now":
            return self._first
        genre = self.cards[which].genre
        return Chosen(genre, used(genre) if which != CLEAN.id else None)

    def _render(self) -> None:
        self._round += 1
        this, wanted = self._round, [(n, c.genre) for n in range(MOST) if (c := self._of(n))]
        shape, wide = format_of(shaped(self._video), self._video.media.get), max(200, (self.pages.width() - 24) // MOST)
        for number, loop in enumerate(self.loops):
            loop.setMaximumHeight(round(wide * shape.height / shape.width))
            loop.show_images([], "Making it…" if self._of(number) else "")
            self._takes[number].setEnabled(self._of(number) is not None)
        scale = self.devicePixelRatioF()
        size = round(wide * scale), round(max(300, self.pages.height() - 140) * scale)
        threading.Thread(target=self._work, args=(this, wanted, self._found(), dict(self._settings.get("dictionary", {})), size), daemon=True, name="try genres").start()

    def _work(self, this: int, wanted: list[tuple[int, Genre]], found: dict, dictionary: dict[str, str], size: tuple[int, int]) -> None:
        problem = ""
        try:
            try_on(self._video, found, [g for _, g in wanted], size, fits, dictionary, lambda n, images: self._made.emit(this, wanted[n][0], images), lambda: this != self._round)
        except Exception:
            log.exception("Could not try the genres")
            problem = "This could not be shown. The log has details (Help > Open log folder)."
        self._tried.emit(this, problem)

    def _show_loop(self, this: int, number: int, images: list[QImage]) -> None:
        if this == self._round and self.pages.currentIndex() == self.TRY:
            self.loops[number].show_images(images, "" if images else "Nothing would be left of this video.")
            if not self._clock.isActive():
                self._frame = 0
                self._clock.start()

    def _try_ended(self, this: int, problem: str) -> None:
        if this == self._round and problem:
            for loop in self.loops:
                if not loop.images:
                    loop.show_images([], problem if loop.text else "")

    def _tick(self) -> None:
        """All of them show the same moment."""
        most = max((len(loop.images) for loop in self.loops), default=0)
        self._frame = (self._frame + 1) % max(1, most)
        for loop in self.loops:
            loop.show_at(self._frame)

    def _take(self, number: int) -> None:
        if chosen := self._of(number):
            self._finish(chosen)

    def _back(self) -> None:
        self._round += 1
        self._clock.stop()
        for loop in self.loops:
            loop.show_images([])
        self._top.show()
        self.pages.setCurrentIndex(self.CARDS)

    def done(self, result: int) -> None:
        """However it closes: nothing goes on, and the pictures are let go."""
        if self._after is not None:
            self._cancel()
        self._back()
        super().done(result)
