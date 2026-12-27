"""Colors, sizes and the stylesheet. The greys are neutral on purpose: a tinted
window would change how the user judges the colors of their video."""

from contextlib import contextmanager

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

WINDOW = "#141413"
PANEL = "#1C1C1B"
RAISED = "#282726"
HOVER = "#333230"
BORDER = "#363533"
BORDER_STRONG = "#6E6B66"
STAGE = "#0B0B0B"
TEXT = "#EFEDEA"
MUTED = "#ABA7A1"
DISABLED = "#6B6863"
ACCENT = "#FF8A3D"
ACCENT_HOVER = "#FFA061"
ACCENT_SOFT = "#3A2A1F"
ON_ACCENT = "#1B0E04"
WARNING = "#F2B84B"
DANGER = "#FF7B6E"
QUIET = "#8FB8A8"  # silences
AI = "#B7A6FF"  # what the AI just changed

# The agents of the live view. Their names are always there too, so the color is never the only sign.
AGENTS = {
    "director": "#B7A6FF",
    "cutter": "#FF8577",
    "subtitle": "#D7A3FF",
    "effects": "#F2B35E",
    "color": "#8BD67F",
    "sound": "#5FC6D6",
    "checker": "#8FB8FF",
}

# The tracks of the timeline: a clear color for the edge, and a dark one behind the text.
TRACKS = {
    "video": ("#6FA3F2", "#24374F"),
    "subtitles": ("#C79BF2", "#3D2D4F"),
    "voice": ("#6CC79B", "#1F3D31"),
    "effects": ("#F2B35E", "#4A3517"),
    "fx": ("#E07BE0", "#452045"),
    "transitions": ("#F08A72", "#4A261E"),
    "graphics": ("#E9DD6A", "#45411B"),
    "overlays": ("#D5DCE8", "#39414F"),
    "look": ("#8BD67F", "#28411F"),
    "room": ("#C3D552", "#383F16"),
    "music": ("#5FC6D6", "#17393F"),
    "sounds": ("#E58CB4", "#472536"),
}

# Labels that the user gives to folders and files.
LABELS = {"red": "#FF7B6E", "orange": "#FF9F4A", "yellow": "#F2CF4B", "green": "#7FCB72", "blue": "#6FA3F2", "purple": "#C08BF2"}
NOTE, ON_NOTE = "#E9DD9A", "#2B2710"

BODY = 14
SMALL = 12

STYLE = f"""
* {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: {BODY}px; color: {TEXT}; outline: none; }}
QMainWindow, QDialog, QMessageBox {{ background: {WINDOW}; }}
QToolTip {{ background: {RAISED}; border: 1px solid {BORDER_STRONG}; padding: 4px 6px; font-size: {SMALL}px; }}

#header {{ background: {WINDOW}; border-bottom: 1px solid {BORDER}; }}
#brand {{ font-size: 15px; font-weight: 600; }}
#projectName {{ font-weight: 600; }}
#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
#panel[dropping="true"] {{ border: 2px dashed {ACCENT}; background: {ACCENT_SOFT}; }}
#panelTitle {{ font-weight: 600; }}
#alert {{ color: {ACCENT}; font-size: {SMALL}px; }}
#muted, #hint {{ color: {MUTED}; font-size: {SMALL}px; }}
#emptyTitle {{ font-size: 15px; font-weight: 600; }}
#emptyText {{ color: {MUTED}; }}
#bigNumber {{ font-size: 28px; font-weight: 600; }}
#time {{ font-size: 13px; }}
#notice {{ background: {ACCENT_SOFT}; border: 1px solid {WARNING}; border-radius: 6px; }}
#notice QLabel {{ font-size: {SMALL}px; }}

QPushButton {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 6px; padding: 0 12px; min-height: 32px; }}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:focus {{ border: 2px solid {ACCENT}; padding: 0 11px; min-height: 30px; }}
QPushButton:disabled {{ color: {DISABLED}; background: {PANEL}; }}
QPushButton[primary="true"] {{ background: {ACCENT}; border-color: {ACCENT}; color: {ON_ACCENT}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[primary="true"]:focus {{ border-color: {TEXT}; }}
QPushButton[primary="true"]:disabled {{ background: {RAISED}; border-color: {BORDER}; color: {DISABLED}; }}
QPushButton[flat="true"] {{ background: transparent; border: 1px solid transparent; padding: 0; min-width: 34px; min-height: 34px; }}
QPushButton[flat="true"]:hover {{ background: {HOVER}; }}
QPushButton[flat="true"]:pressed {{ background: {BORDER}; }}
QPushButton[flat="true"]:focus {{ border: 2px solid {ACCENT}; min-width: 32px; min-height: 32px; }}

QPushButton[flat="true"]:checked {{ background: {ACCENT_SOFT}; }}
QPushButton[small="true"] {{ min-width: 24px; min-height: 24px; }}
QPushButton[small="true"]:focus {{ min-width: 22px; min-height: 22px; }}

QPushButton[mark="true"] {{ min-width: 0; min-height: 0; border-radius: 4px; }}
QPushButton[mark="true"]:focus {{ min-width: 0; min-height: 0; }}

QPushButton[segment="true"] {{ background: transparent; border: 1px solid {BORDER}; padding: 0 8px; min-height: 28px; font-size: {SMALL}px; color: {MUTED}; }}
QPushButton[segment="true"]:hover {{ background: {HOVER}; color: {TEXT}; }}
QPushButton[segment="true"]:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; color: {TEXT}; }}
QPushButton[segment="true"]:focus {{ border: 2px solid {ACCENT}; padding: 0 7px; min-height: 26px; }}

QPushButton[page="true"] {{ background: {PANEL}; padding: 0 6px; color: {MUTED}; }}
QPushButton[page="true"]:hover {{ background: {HOVER}; color: {TEXT}; }}
QPushButton[page="true"]:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; color: {TEXT}; font-weight: 600; }}
QPushButton[page="true"]:focus {{ border: 2px solid {ACCENT}; padding: 0 5px; min-height: 30px; }}

QLineEdit {{ background: {WINDOW}; border: 1px solid {BORDER_STRONG}; border-radius: 6px; padding: 0 8px; min-height: 32px;
  selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QLineEdit:focus {{ border: 2px solid {ACCENT}; padding: 0 7px; min-height: 30px; }}

QDoubleSpinBox {{ background: {WINDOW}; border: 1px solid {BORDER_STRONG}; border-radius: 6px; padding: 0 8px; min-height: 28px;
  selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QDoubleSpinBox:focus {{ border: 2px solid {ACCENT}; padding: 0 7px; min-height: 26px; }}
QLineEdit:disabled, QPlainTextEdit:disabled, QDoubleSpinBox:disabled {{ color: {DISABLED}; border-color: {BORDER}; }}
QPlainTextEdit {{ background: {WINDOW}; border: 1px solid {BORDER_STRONG}; border-radius: 6px; padding: 4px;
  selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QPlainTextEdit:focus {{ border: 2px solid {ACCENT}; padding: 3px; }}
QTextEdit {{ background: {WINDOW}; border: 1px solid {BORDER_STRONG}; border-radius: 6px; padding: 6px;
  selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QTextEdit:focus {{ border: 2px solid {ACCENT}; padding: 5px; }}
#agent {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 6px; }}
#reviewBar {{ background: {RAISED}; border: 1px solid {BORDER_STRONG}; border-radius: 8px; }}
QComboBox {{ background: {RAISED}; border: 1px solid {BORDER_STRONG}; border-radius: 6px; padding: 0 10px; min-height: 32px; }}
QComboBox:hover {{ background: {HOVER}; }}
QComboBox:focus {{ border: 2px solid {ACCENT}; padding: 0 9px; min-height: 30px; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{{arrow}}"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {RAISED}; border: 1px solid {BORDER_STRONG}; padding: 4px;
  selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
QCheckBox {{ spacing: 8px; min-height: 28px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {BORDER_STRONG}; border-radius: 4px; background: {WINDOW}; }}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {{ border: 2px solid {ACCENT}; width: 14px; height: 14px; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{{check}}"); }}
QRadioButton {{ spacing: 8px; min-height: 26px; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {BORDER_STRONG}; border-radius: 8px; background: {WINDOW}; }}
QRadioButton::indicator:hover, QRadioButton::indicator:focus {{ border-color: {ACCENT}; }}
QRadioButton::indicator:checked {{ width: 6px; height: 6px; border: 5px solid {ACCENT}; background: {ON_ACCENT}; }}
QCheckBox:disabled, QRadioButton:disabled, QComboBox:disabled {{ color: {DISABLED}; }}
QPushButton[segment="true"]:checked:disabled {{ background: {RAISED}; border-color: {BORDER}; color: {DISABLED}; }}
QProgressBar {{ background: {BORDER}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
#card {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 8px; }}
#card QPushButton {{ background: {HOVER}; }}
#card QPushButton[primary="true"]:enabled {{ background: {ACCENT}; }}
#card QPushButton[primary="true"]:enabled:hover {{ background: {ACCENT_HOVER}; }}
#cardTitle {{ font-weight: 600; }}
#mine {{ background: {ACCENT_SOFT}; border: 1px solid {BORDER}; border-radius: 8px; }}
QPushButton[row="true"] {{ min-height: 24px; min-width: 0; text-align: left; background: transparent; }}
QPushButton[row="true"]:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; }}
#card QPushButton[row="true"] {{ background: transparent; }}
#card QPushButton[row="true"]:hover {{ background: {HOVER}; }}
#error {{ color: {DANGER}; font-size: {SMALL}px; }}
#warningText {{ color: {WARNING}; font-size: {SMALL}px; }}

QMenuBar {{ background: transparent; spacing: 2px; }}
QMenuBar::item {{ padding: 6px 10px; border-radius: 6px; background: transparent; }}
QMenuBar::item:selected {{ background: {HOVER}; }}
QMenu {{ background: {RAISED}; border: 1px solid {BORDER_STRONG}; padding: 4px; }}
QMenu::item {{ padding: 7px 28px 7px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {ACCENT}; color: {ON_ACCENT}; }}
QMenu::item:disabled {{ color: {DISABLED}; background: transparent; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}

QListView {{ background: transparent; border: 2px solid transparent; border-radius: 6px; }}
QListView:focus {{ border-color: {BORDER_STRONG}; }}

QTabWidget::pane {{ border: none; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 9px 7px; border-bottom: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {TEXT}; font-weight: 600; border-bottom-color: {ACCENT}; }}
QTabBar::tab:focus {{ background: {HOVER}; }}
QTabBar QToolButton {{ background: {RAISED}; border: 1px solid {BORDER}; }}

QSlider {{ min-height: 24px; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::sub-page:horizontal:disabled {{ background: {BORDER}; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {TEXT}; }}
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{ background: {ACCENT}; }}
QSlider::handle:horizontal:disabled {{ background: {DISABLED}; }}

QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ width: 10px; background: transparent; }}
QScrollBar::handle:vertical {{ background: {BORDER_STRONG}; border-radius: 3px; min-height: 28px; margin: 2px; }}
QScrollBar::handle:vertical:disabled {{ background: transparent; }}
QScrollBar::handle:vertical:hover:enabled {{ background: {MUTED}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: transparent; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; }}
QScrollBar::handle:horizontal {{ background: {BORDER_STRONG}; border-radius: 3px; min-width: 28px; margin: 2px; }}
QScrollBar::handle:horizontal:hover {{ background: {MUTED}; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: {BORDER_STRONG}; border-radius: 3px; }}
"""


@contextmanager
def styled_once():
    """For building a whole window. Otherwise every widget is styled again each time that something around it gets a parent."""
    app = QApplication.instance()
    sheet = app.styleSheet()
    app.setStyleSheet("")
    try:
        yield
    finally:
        app.setStyleSheet(sheet)


def apply_theme(app: QApplication) -> None:
    from .icons import icon_file  # it uses the colors above

    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)  # also darkens the Windows title bar
    palette = app.palette()
    for role, color in {
        QPalette.ColorRole.Window: WINDOW,
        QPalette.ColorRole.Base: PANEL,
        QPalette.ColorRole.Text: TEXT,
        QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.PlaceholderText: MUTED,
        QPalette.ColorRole.Highlight: ACCENT,
        QPalette.ColorRole.HighlightedText: ON_ACCENT,
    }.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE.replace("{arrow}", icon_file("down", MUTED)).replace("{check}", icon_file("check", ON_ACCENT)))
