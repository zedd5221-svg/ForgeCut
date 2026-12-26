"""The lower part of the window: the timeline, the layers and Fusion take turns, and the graph is beside them."""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QHBoxLayout, QSizePolicy, QSplitter, QStackedWidget, QVBoxLayout, QWidget

from . import theme
from .commands import Commands
from .fusion import FusionPanel
from .graph import Graph
from .icons import icon
from .layers import LayersPanel
from .timeline import Timeline


class PageButton(QAbstractButton):
    """A picture with its name below."""

    def __init__(self, text: str, icon_name: str, tip: str):
        super().__init__()
        self.setText(text)
        self._icon, self.dot = icon_name, False
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.setFixedWidth(62)
        self.setMinimumHeight(40)
        self.setMaximumHeight(54)

    def sizeHint(self) -> QSize:
        return QSize(62, 50)

    def show_dot(self, on: bool) -> None:
        if on != self.dot:
            self.dot = on
            self.update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box, on = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), self.isChecked()
        painter.setPen(QColor(theme.ACCENT if on or self.hasFocus() else theme.PANEL if not self.underMouse() else theme.BORDER))
        painter.setBrush(QColor(theme.ACCENT_SOFT if on else theme.HOVER if self.underMouse() else theme.PANEL))
        painter.drawRoundedRect(box, 6, 6)
        sign = icon(self._icon, theme.TEXT if on else theme.MUTED).pixmap(QSize(20, 20), self.devicePixelRatioF())
        top = box.center().y() - 18
        painter.drawPixmap(QPointF(box.center().x() - 10, top), sign)
        font = self.font()
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT if on else theme.MUTED))
        painter.drawText(QRectF(box.left(), top + 20, box.width(), 16), Qt.AlignmentFlag.AlignCenter, self.text())
        if self.dot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.ACCENT))
            painter.drawEllipse(QPointF(box.right() - 9, box.top() + 9), 3.2, 3.2)


class Bottom(QWidget):
    shown = Signal(str)  # another page

    TIMELINE, LAYERS, FUSION = "timeline", "layers", "fusion"

    def __init__(self, commands: Commands, timeline: Timeline, layers: LayersPanel, fusion: FusionPanel, graph: Graph):
        super().__init__()
        self._do, self.graph = commands, graph
        self.panels = {self.TIMELINE: timeline, self.LAYERS: layers, self.FUSION: fusion}
        self._wanted = False  # the user opened the graph, so it stays
        self._closed_for: tuple | None = None  # and here they closed it
        self.buttons = {
            self.TIMELINE: PageButton("Timeline", "timeline", "When everything happens (Ctrl+1)"),
            self.LAYERS: PageButton("Layers", "layers", "What lies on what: effects, pictures, music and sounds as one stack (Ctrl+2)"),
            self.FUSION: PageButton("Fusion", "fusion", "Build your own effect from boxes with lines between them (Ctrl+3)"),
        }
        self.graph_button = PageButton("Graph", "graph", "How settings change over time. It opens by itself when a setting has two marks (Ctrl+4)")
        group = QButtonGroup(self)
        strip = QVBoxLayout()
        strip.setContentsMargins(0, 0, 0, 0)
        strip.setSpacing(3)
        for name, button in self.buttons.items():
            group.addButton(button)
            button.clicked.connect(lambda _=False, n=name: self.show_page(n))
            strip.addWidget(button)
        strip.addStretch()
        self.graph_button.clicked.connect(self._graph_clicked)
        strip.addWidget(self.graph_button)
        self.buttons[self.TIMELINE].setChecked(True)
        self.pages = QStackedWidget()
        for panel in self.panels.values():
            self.pages.addWidget(panel)
        self.sides = QSplitter(Qt.Orientation.Horizontal)
        self.sides.setHandleWidth(8)
        self.sides.setChildrenCollapsible(False)
        self.sides.addWidget(self.pages)
        self.sides.addWidget(graph)
        self.sides.setStretchFactor(0, 1)
        self.sides.setSizes([800, 430])
        graph.hide()
        graph.closed.connect(self._graph_clicked)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addLayout(strip)
        row.addWidget(self.sides, 1)

    @property
    def page(self) -> str:
        return next(name for name, panel in self.panels.items() if panel is self.pages.currentWidget())

    def show_page(self, name: str) -> None:
        self.pages.setCurrentWidget(self.panels[name])
        self.buttons[name].setChecked(True)
        self.shown.emit(name)

    # The graph comes by itself when something moves

    def _now(self) -> tuple | None:
        """What is selected, and how many marks it has. Another mark brings a closed graph back."""
        return (self._do.target, self.graph.count) if self._do.target else None

    def _graph_clicked(self) -> None:
        if self.graph.isVisible():
            self._wanted, self._closed_for = False, self._now()
        else:
            self._wanted, self._closed_for = True, None
        self.show_graph()

    def show_graph(self) -> None:
        """After every change of the plan and of the selection."""
        moves = self.graph.moves
        there = self._wanted or moves and self._now() != self._closed_for
        self.graph_button.show_dot(moves)
        self.graph_button.setChecked(there)
        self.graph.setVisible(there)
        if there:
            self.graph.refresh()

    def refresh(self) -> None:
        """The plan or the selection changed."""
        self.show_graph()
        self.panels[self.LAYERS].refresh()
        self.panels[self.FUSION].refresh()

    def set_playhead(self, playing: bool) -> None:
        self.graph.set_playhead()
        self.panels[self.LAYERS].set_playhead()
        if not playing:
            self.panels[self.FUSION].ask_soon()

    def say(self, text: str) -> None:
        self.panels[self.page].say(text)
