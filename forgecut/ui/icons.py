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
    "cube": '<path d="M12 3.5l7.5 4.2v8.6L12 20.5l-7.5-4.2V7.7z"/><path d="M4.5 7.7L12 12l7.5-4.3M12 12v8.5"/>',
    "title": '<path d="M5 6.5V5h14v1.5M12 5v14M9.5 19h5"/>',
    "motion": '<rect x="9" y="6" width="11" height="12" rx="2"/><path d="M3.5 8.5H6M3.5 12h2.5M3.5 15.5H6M12.5 10.5h4M12.5 13.5h2.5"/>',
    "shape": '<circle cx="9" cy="9" r="5.5"/><path d="M11.5 14.5v5h8v-8h-5"/>',
    "pen": '<path d="M12 3.5l5 9.5-2.5 5h-5L7 13zM12 3.5v8.5M9 21h6"/><circle cx="12" cy="13" r="1.2"/>',
    "free": '<path d="M4 17c2-7 5-11 7-10 2.500 1-2.500 7 0 8s3.500-5 5.500-4 0 5 3.500 5"/>',
    "map": '<path d="M3.5 6.5l5.5-2 6 2 5.5-2v13l-5.5 2-6-2-5.5 2zM9 4.5v13M15 6.5v13"/>',
    "folder": '<path d="M3.5 18.5v-13h6l2 2.5h9v10.5z"/>',
    "folder_new": '<path d="M3.5 18.5v-13h6l2 2.5h9v10.5z"/><path d="M12 10.5v5.5M9.2 13.2h5.6"/>',
    "dot": '<circle cx="12" cy="12" r="6" fill="{c}"/>',
    "code": '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.8 5l-3.6 14"/>',
    "note": '<path d="M5 4.5h14v10l-5 5H5z"/><path d="M19 14.5h-5v5M8.5 9h7M8.5 12.5h4"/>',
    "grid": '<path d="M4.5 4.5h6v6h-6zM13.5 4.5h6v6h-6zM4.5 13.5h6v6h-6zM13.5 13.5h6v6h-6z"/>',
    "keep": '<path d="M6.5 4h11v16.5L12 16l-5.5 4.5z"/>',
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
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    "eye_off": '<path d="M4.5 9C3.2 10.5 2.5 12 2.5 12S6 18.5 12 18.5c1.3 0 2.5-.3 3.5-.8M9 6c.9-.3 1.9-.5 3-.5 6 0 9.5 6.5 9.5 6.5s-.9 1.7-2.6 3.3M4 4l16 16"/>',
    "lock": '<rect x="5" y="10.5" width="14" height="9.5" rx="1.5"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
    "unlock": '<rect x="5" y="10.5" width="14" height="9.5" rx="1.5"/><path d="M8 10.5V7.5a4 4 0 0 1 7.7-1.5"/>',
    "split": '<path d="M12 3v18M8.5 7H4v10h4.5M15.5 7H20v10h-4.5"/>',
    "trash": '<path d="M4.5 7h15M9 7V4.5h6V7M6.5 7l1 13h9l1-13M10 11v5M14 11v5"/>',
    "copy": '<rect x="8.5" y="8.5" width="11" height="11" rx="1.5"/><path d="M15.5 8.5v-4h-11v11h4"/>',
    "restore": '<path d="M4.5 12a7.5 7.5 0 1 0 2.5-5.6M4.5 4v4h4M12 8v4.5l3 2"/>',
    "magnet": '<path d="M6 4v8a6 6 0 0 0 12 0V4h-4v8a2 2 0 0 1-4 0V4zM6 8h4M14 8h4"/>',
    "minus": '<path d="M5 12h14"/>',
    "fit": '<path d="M4 6v12M20 6v12M7 12h10M10 9l-3 3 3 3M14 9l3 3-3 3"/>',
    "merge": '<path d="M4 6h6v12H4M20 6h-6v12h6M10 12h4"/>',
    "filter": '<path d="M4 6h16l-6.2 7v6l-3.6-2v-4z"/>',
    "replay": '<path d="M19.5 12a7.5 7.5 0 1 1-2.5-5.6M19.5 4v4h-4"/>',
    "up": '<path d="M6 14.5l6-6 6 6" stroke-width="2.4"/>',
    "back": '<path d="M15 5l-7 7 7 7"/>',
    "next": '<path d="M9 5l7 7-7 7"/>',
    "fix": '<path d="M14.5 6.5a4 4 0 0 1 5-1.2l-2.7 2.7 1.7 1.7 2.7-2.7a4 4 0 0 1-5.4 4.9L8 19.8a2 2 0 0 1-2.9-2.9l7.7-7.8a4 4 0 0 1 1.7-2.6z"/>',
    "reset": '<path d="M5 12a7 7 0 1 0 2.2-5M5 4.5v3.6h3.6"/>',
    "pencil": '<path d="M5 19l1-4L16.5 4.5l3 3L9 18z"/>',
    "zoom": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5M8 10.5h5M10.5 8v5"/>',
    "frame": '<path d="M8 3.5H4.5V7M16 3.5h3.5V7M8 20.5H4.5V17M16 20.5h3.5V17"/><circle cx="12" cy="10.5" r="2.2"/><path d="M8.5 16.5a3.5 3.5 0 0 1 7 0"/>',
    "sound": '<path d="M4 12h2.5M8.5 7v10M12 4v16M15.5 8v8M19 10.5v3"/>',
    "ramp": '<path d="M3.5 17.5c4 0 4.5-9 8.5-9s4.5 5 8.5 5"/><circle cx="12" cy="8.5" r="1.8"/>',
    "mark": '<path d="M12 4.5l7.5 7.5-7.5 7.5L4.5 12z"/>',
    "graph": '<path d="M4 4v16h16"/><path d="M7 16.5c5 0 4-9 11.5-9.5"/>',
    "layers": '<path d="M12 4l8.5 4.5L12 13 3.5 8.5z"/><path d="M4.5 12.3L12 16.2l7.5-3.9M4.5 16.1L12 20l7.5-3.9"/>',
    "fusion": '<rect x="3" y="5" width="6.5" height="5" rx="1.2"/><rect x="3" y="14" width="6.5" height="5" rx="1.2"/><rect x="15" y="9.5" width="6" height="5" rx="1.2"/><path d="M9.5 7.5c3.5 0 2 4.5 5.5 4.5M9.5 16.5c3.5 0 2-4.5 5.5-4.5"/>',
    "drop": '<path d="M12 4c3.6 4.4 5.5 7.2 5.5 10a5.5 5.5 0 0 1-11 0c0-2.8 1.9-5.6 5.5-10z"/>',
    "history": '<path d="M4.5 12a7.5 7.5 0 1 0 2.5-5.6M4.5 4v4h4M12 8v4.5l3 2"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1.5" fill="{c}"/>',
    "skip": '<path d="M5 5.5v13l8-6.5zM13 5.5v13l8-6.5z"/>',
    "follow": '<circle cx="12" cy="12" r="6.5"/><path d="M12 2.5v5M12 16.5v5M2.5 12h5M16.5 12h5"/>',
    "agents": '<path d="M4 4l6 14 2-6 6-2z"/><path d="M14.5 14.5l5 5"/>',
    "chat": '<path d="M4 5h16v11.5h-9L7 20v-3.5H4z"/>',
    "transition": '<path d="M3.5 5.5v13L12 12zM20.5 5.5v13L12 12z"/>',
    "fx": '<path d="M12 3.5l1.9 5.6 5.6 1.9-5.6 1.9L12 18.5l-1.9-5.6L4.5 11l5.6-1.9zM18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8zM5 3.5v3M3.5 5h3"/>',
    "dice": '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8.5 8.5h.1M15.5 8.5h.1M12 12h.1M8.5 15.5h.1M15.5 15.5h.1" stroke-width="2.6"/>',
    "color": '<circle cx="9" cy="9.5" r="5"/><circle cx="15" cy="9.5" r="5"/><circle cx="12" cy="15" r="5"/>',
    "graphic": '<path d="M4 4h16v12l-4 4H4z"/><path d="M20 16h-4v4M8 9h8M8 13h5"/>',
    "picture": '<rect x="3.5" y="5" width="17" height="14" rx="2"/><circle cx="8.5" cy="9.8" r="1.6"/><path d="M4.5 17l4.8-4.6 3.4 3.1 2.9-2.4 4.2 3.9"/>',
    "bars": '<rect x="3.5" y="4.5" width="17" height="15" rx="1.5"/><path d="M3.5 8.5h17M3.5 15.5h17"/>',
    "genre": '<path d="M4 5h7v6.5H4zM13.5 5H20v6.5h-6.5zM4 14h7v5.5H4z"/><path d="M16.7 13.4l1 2.4 2.5 1-2.5 1-1 2.4-1-2.4-2.5-1 2.5-1z"/>',
    "camera": '<rect x="3" y="7" width="12" height="10.5" rx="2"/><path d="M15 11l6-3.2v8.9L15 13.5z"/><circle cx="7.5" cy="12.2" r="2"/>',
    "null": '<rect x="5" y="5" width="14" height="14" rx="1.5" stroke-dasharray="3 2.4"/><path d="M12 9v6M9 12h6"/>',
    "link": '<path d="M10 13.6a3.6 3.6 0 0 0 5.1 0l3-3a3.6 3.6 0 0 0-5.1-5.1l-1.2 1.2"/><path d="M14 10.4a3.6 3.6 0 0 0-5.1 0l-3 3a3.6 3.6 0 0 0 5.1 5.1l1.2-1.2"/>',
    "star": '<path d="M12 4l2.4 5 5.4.7-4 3.8 1 5.4-4.8-2.7-4.8 2.7 1-5.4-4-3.8 5.4-.7z"/>',
    "star_full": '<path d="M12 4l2.4 5 5.4.7-4 3.8 1 5.4-4.8-2.7-4.8 2.7 1-5.4-4-3.8 5.4-.7z" fill="{c}"/>',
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
