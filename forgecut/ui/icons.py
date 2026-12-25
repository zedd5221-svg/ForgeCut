"""One family of line icons, drawn from SVG so they stay sharp on any screen."""

from functools import cache

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ..core.paths import icons_dir
from . import theme

_SHAPES = {
    "play": '<path d="M7 4.5v15l12-7.5z" fill="{c}"/>',
    "pause": '<path d="M8 5v14M16 5v14" stroke-width="3.5"/>',
    "frame_back": '<path d="M17 6l-8 6 8 6z"/><path d="M6 6v12"/>',
    "frame_forward": '<path d="M7 6l8 6-8 6z"/><path d="M18 6v12"/>',
    "volume": '<path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z"/><path d="M15.5 9a4.2 4.2 0 0 1 0 6M18 6.5a7.8 7.8 0 0 1 0 11"/>',
    "muted": '<path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5z"/><path d="M16 9.5l5 5M21 9.5l-5 5"/>',
    "download": '<path d="M12 4v11M7.5 11l4.5 4.5 4.5-4.5M4.5 19.5h15"/>',
    "add": '<path d="M12 5v14M5 12h14"/>',
    "open": '<path d="M3.5 18.5v-13h6l2 2.5h9v10.5z"/>',
    "save": '<path d="M4.5 4.5h12l3 3v12h-15z"/><path d="M8 4.5v5h7v-5M8 19.5v-6h8v6"/>',
    "film": '<path d="M4 5h16v14H4zM8 5v14M16 5v14M4 9.7h4M4 14.3h4M16 9.7h4M16 14.3h4"/>',
    "music": '<path d="M9 17.5V6l10-2v11.5"/><circle cx="6.5" cy="17.5" r="2.5"/><circle cx="16.5" cy="15.5" r="2.5"/>',
    "warning": '<path d="M12 4l9 15.5H3z"/><path d="M12 10v4.5M12 17v.2"/>',
    "down": '<path d="M6 9.5l6 6 6-6" stroke-width="2.4"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5" stroke-width="3.4"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "sliders": '<path d="M4 7h9M17 7h3M4 12h3M11 12h9M4 17h7M15 17h5"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="13" cy="17" r="2"/>',
    "list": '<path d="M9 6.5h11M9 12h11M9 17.5h11M4.5 6.5h.5M4.5 12h.5M4.5 17.5h.5"/>',
    "words": '<path d="M4 6.5h16M4 11h10M4 15.5h13M4 20h7"/>',
    "magic": '<path d="M4 20L14.5 9.5M17 3.5l.9 2.6 2.6.9-2.6.9-.9 2.6-.9-2.6-2.6-.9 2.6-.9zM7 4l.6 1.7 1.7.6-1.7.6L7 8.6l-.6-1.7-1.7-.6 1.7-.6z"/>',
    "export": '<path d="M12 15V4M7.5 8L12 3.5 16.5 8M4.5 13v6.5h15V13"/>',
    "undo": '<path d="M8 5L4 9l4 4M4 9h10a5 5 0 0 1 0 10h-4"/>',
    "redo": '<path d="M16 5l4 4-4 4M20 9H10a5 5 0 0 0 0 10h4"/>',
    "chat": '<path d="M4 5h16v11.5h-9L7 20v-3.5H4z"/>',
    "timeline": '<path d="M3 6.5h9M15 6.5h6M3 12h5M11 12h10M3 17.5h12"/>',
}

# A blade over a spark: "forge" and "cut".
_LOGO = (
    '<rect x="1" y="1" width="30" height="30" rx="7" fill="#2A1C12"/>'
    '<path d="M8 6h17l-4.5 6H14v3.5h6L15.5 21H14v5H8z" fill="#FF8A3D"/>'
    '<path d="M23.5 18l1.2 3 3 1.2-3 1.2-1.2 3-1.2-3-3-1.2 3-1.2z" fill="#FFD9A8"/>'
)


def _svg(body: str, box: int, extra: str = "") -> QByteArray:
    return QByteArray(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {box} {box}" {extra}>{body}</svg>'.encode())


def _draw(svg: QByteArray, size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg).render(painter)
    painter.end()
    return pixmap


def _line_svg(name: str, color: str) -> QByteArray:
    style = f'fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"'
    return _svg(_SHAPES[name].replace("{c}", color), 24, style)


@cache
def icon(name: str, color: str = theme.TEXT) -> QIcon:
    result = QIcon()
    for size in (16, 20, 24, 25, 30, 32, 40, 48, 60):  # 20px at every common Windows scale
        result.addPixmap(_draw(_line_svg(name, color), size))
        result.addPixmap(_draw(_line_svg(name, theme.DISABLED), size), QIcon.Mode.Disabled)
    return result


def icon_file(name: str, color: str) -> str:
    """Stylesheets can only use pictures that are files."""
    file = icons_dir() / f"{name}-{color[1:]}.svg"
    file.write_bytes(_line_svg(name, color).data())
    return file.as_posix()


@cache
def logo() -> QIcon:
    result = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        result.addPixmap(_draw(_svg(_LOGO, 32), size))
    return result
