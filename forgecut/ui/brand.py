"""The brand of the user: logo, intro, outro, letters and colors. Saved once, and used for every video."""

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QFileDialog, QFormLayout, QGridLayout, QWidget

from ..captions.layout import lay_out, paint
from ..captions.look import look_for
from ..extras import brand as store
from ..extras.brand import FILES, PLACES, place_of, take_in
from ..genres.sample import scene
from ..media.probe import MediaError
from ..plan.schema import CaptionSettings, Format
from .effects import as_image
from .extra import Extra, Shown, column_of, line_of
from .subtitles import ColorButton, FontBox, Slide
from .widgets import Button, Notice, OneLine, label

NAMES = {"logo": "Logo", "intro": "Intro", "outro": "Outro"}
TIPS = {"logo": "A picture. A PNG without a background looks best", "intro": "A clip that plays before every video", "outro": "A clip that plays after every video"}
ORDER = tuple(PLACES)
NO_FONT = "The font of the subtitles"
SHAPES = {"wide": Format(width=640, height=360, fps=30), "tall": Format(width=360, height=640, fps=30)}


class BrandWindow(Extra):
    put_on = Signal()
    taken_off = Signal()
    changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__("My brand", parent)
        self.brand = store.load()
        self._logo, self._showing = QImage(), False
        self.notice = Notice()
        self.files: dict[str, OneLine] = {}
        self.choose: dict[str, Button] = {}
        self.clear: dict[str, Button] = {}
        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(14)
        for what, name in NAMES.items():
            self.files[what] = OneLine("muted")
            self.choose[what] = Button("Choose…", tip=TIPS[what])
            self.choose[what].clicked.connect(lambda _=False, w=what: self._choose(w))
            self.clear[what] = Button(icon_name="close", tip=f"No {name.lower()}")
            self.clear[what].clicked.connect(lambda _=False, w=what: self.change(**{w: ""}))
            form.addRow(label(name, "muted"), line_of((self.files[what], 1), self.choose[what], self.clear[what]))
        self.watermark = QCheckBox("Show the logo on the video")
        self.watermark.toggled.connect(lambda on: self.change(watermark=on))
        grid, self.places = QGridLayout(), QButtonGroup(self)
        grid.setSpacing(3)
        for number, place in enumerate(PLACES):
            button = Button("", tip=PLACES[place])
            button.setProperty("flat", False)
            button.setProperty("segment", True)
            button.setCheckable(True)
            button.setFixedSize(38, 30)
            self.places.addButton(button, number)
            grid.addWidget(button, number // 3, number % 3)
        self.places.idClicked.connect(lambda n: self.change(place=ORDER[n]))
        self.size = Slide("Size of the logo", 5, 60)
        self.size.valueChanged.connect(lambda v: self.change(size=v / 100))
        self.solid = Slide("How solid the logo is", 10, 100)
        self.solid.valueChanged.connect(lambda v: self.change(opacity=v / 100))
        form.addRow(label(), self.watermark)
        form.addRow(label("Place", "muted"), line_of(grid, None))
        form.addRow(label("Size", "muted"), self.size)
        form.addRow(label("Solid", "muted"), self.solid)
        self.font = FontBox("Font of your brand")
        self.font.activated.connect(lambda _: self.change(font=self.font.currentText()))
        self.no_font = Button(icon_name="reset", tip=NO_FONT)
        self.no_font.clicked.connect(lambda: self.change(font=""))
        form.addRow(label("Font", "muted"), line_of((self.font, 1), self.no_font))
        self.colors = {"color": ColorButton("Letters"), "accent": ColorButton("Strong color")}
        self.no_color = Button(icon_name="reset", tip="The colors of the subtitles")
        self.no_color.clicked.connect(lambda: self.change(color="", accent=""))
        for name, button in self.colors.items():
            button.picked.connect(lambda color, n=name: self.change(**{n: color}))
        form.addRow(label("Colors", "muted"), line_of("Letters", self.colors["color"], "Strong", self.colors["accent"], self.no_color, None))
        self.sample = Shown("How it looks", QSize(330, 330))
        self.tall = QCheckBox("Vertical")
        self.tall.toggled.connect(lambda _: self._paint())
        side = QWidget()
        column_of(side, (self.sample, 1), line_of(None, self.tall, None), edge=(0, 0, 0, 0))
        self.off = Button("Take it off this edit", "close")
        self.off.clicked.connect(self.taken_off)
        self.on = Button("Put it on this edit", "check", primary=True, tip="The intro, the outro and the logo, and your font and colors on the subtitles. You can undo it")
        self.on.clicked.connect(self.put_on)
        close = Button("Close")
        close.clicked.connect(self.reject)
        left = QWidget()
        left.setLayout(form)
        left.setMaximumWidth(400)
        column_of(
            self, label("Saved once, for all of your projects. Auto Edit, shorts and many videos at once can use it too.", "muted", wrap=True), self.notice,
            (line_of((left, 0), (side, 1), space=18), 1), line_of(self.off, None, close, self.on),
        )  # fmt: skip
        self.tidy()

    def open_for(self, tall: bool, has_edit: bool, has_brand: bool) -> None:
        self.notice.hide()
        self.brand = store.load()
        self.tall.setChecked(tall)
        self._has_edit = has_edit
        self.off.setVisible(has_brand)
        self.on.setText("Put it on again" if has_brand else "Put it on this edit")
        self.fit(860, 560)
        self._show_brand()
        self.show()
        self.raise_()

    _has_edit = False

    def change(self, **changes) -> None:
        if self._showing or all(getattr(self.brand, name) == value for name, value in changes.items()):
            return
        self.brand = self.brand.model_copy(update=changes)
        try:
            store.save(self.brand)
        except OSError:
            self.notice.show_text("Your brand could not be saved. Check that the drive has free space.")
        self._show_brand()
        self.changed.emit()

    def _show_brand(self) -> None:
        self._showing = True
        brand = self.brand
        for what in FILES:
            there = brand.file(what) is not None
            self.files[what].setText({"logo": "Your logo", "intro": "Your intro", "outro": "Your outro"}[what] if there else "None")
            self.clear[what].setVisible(there)
        self.watermark.setChecked(brand.watermark)
        self.places.button(ORDER.index(brand.place)).setChecked(True)
        self.size.setValue(round(brand.size * 100))
        self.solid.setValue(round(brand.opacity * 100))
        for part in (self.watermark, self.size, self.solid, *self.places.buttons()):
            part.setEnabled(brand.file("logo") is not None and (part is self.watermark or brand.watermark))
        self.font.show_font(brand.font or "Arial")
        self.no_font.setVisible(bool(brand.font))
        usual = look_for("highlight", False)
        self.colors["color"].set_color(brand.color or usual["color"])
        self.colors["accent"].set_color(brand.accent or usual["highlight"])
        self.no_color.setVisible(bool(brand.color or brand.accent))
        self.on.setEnabled(bool(brand) and self._has_edit)
        self._logo = QImage(str(file)) if (file := brand.file("logo")) else QImage()
        self._showing = False
        self._paint()

    def _paint(self) -> None:
        shape = SHAPES["tall" if self.tall.isChecked() else "wide"]
        base = as_image(scene("hills", 1.0))
        done = QImage(shape.width, shape.height, QImage.Format.Format_RGB32)
        painter = QPainter(done)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        size = base.size().scaled(shape.width, shape.height, Qt.AspectRatioMode.KeepAspectRatioByExpanding)
        painter.drawImage(QRectF((shape.width - size.width()) / 2, (shape.height - size.height()) / 2, size.width(), size.height()), base)
        if not self._logo.isNull() and self.brand.watermark:
            ratio, unit = self._logo.width() / self._logo.height(), self.brand.size * min(shape.width, shape.height)
            wide, high = unit * min(1, ratio), unit * min(1, 1 / ratio)
            x, y = place_of(self.brand, ratio, shape)
            painter.setOpacity(self.brand.opacity)
            painter.drawImage(QRectF(x * shape.width - wide / 2, y * shape.height - high / 2, wide, high), self._logo)
            painter.setOpacity(1)
        look = CaptionSettings.model_construct(**look_for("highlight", shape.height > shape.width) | self.brand.look, words=(), joined=False)
        paint(painter, lay_out(["This", "is", "your", "brand"], look, shape.width, shape.height), look, shape.height, 3)
        painter.end()
        self.sample.show_picture(done)

    def _choose(self, what: str) -> None:
        kinds = " ".join(f"*{e}" for e in FILES[what])
        path, _ = QFileDialog.getOpenFileName(self, f"Choose your {NAMES[what].lower()}", "", f"{'Pictures' if what == 'logo' else 'Videos'} ({kinds})")
        if path:
            self.take(what, Path(path))

    def take(self, what: str, path: Path) -> None:
        self.notice.hide()
        self.choose[what].setEnabled(False)

        def then(name: str | None, problem: str) -> None:
            self.choose[what].setEnabled(True)
            if problem:
                self.notice.show_text(problem)
            else:
                self.change(**{what: name})

        self.run(lambda *_: take_in(what, path), then, (MediaError,))

    def reject(self) -> None:
        for button in self.choose.values():
            button.setEnabled(True)
        super().reject()

