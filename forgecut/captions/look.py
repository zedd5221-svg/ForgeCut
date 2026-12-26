"""The subtitle styles. A style is a starting point: the user can change the font, size,
colors and place of every subtitle."""

from dataclasses import dataclass

from ..plan.schema import CaptionSettings


@dataclass(frozen=True)
class Style:
    id: str
    name: str
    about: str
    font: str
    size: float  # share of the video height, for a wide video
    tall_size: float  # for a vertical one
    y: float
    tall_y: float
    color: str = "#FFFFFF"
    highlight: str = "#FFD24A"
    outline: str = "#000000"
    bold: bool = True
    italic: bool = False
    capitals: bool = False
    border: float = 0.09  # share of the letter size
    marks_word: bool = False  # the spoken word gets the highlight color
    marks_strong: bool = False  # the important words have it
    most_words: int = 14


STYLES = (
    Style("highlight", "Highlight", "The spoken word lights up", "Arial", 0.058, 0.036, 0.86, 0.72, marks_word=True),
    Style("bold_reel", "Bold reel", "A few big words at a time", "Arial Black", 0.085, 0.05, 0.72, 0.66,
          bold=False, capitals=True, border=0.12, marks_word=True, most_words=3),
    Style("simple", "Simple", "Clear text at the bottom", "Arial", 0.05, 0.032, 0.89, 0.76, bold=False, border=0.08),
    Style("cinematic", "Cinematic", "Small and quiet, like a film", "Georgia", 0.044, 0.028, 0.91, 0.78,
          color="#F4EFE4", bold=False, italic=True, border=0.045),
    Style("small_words", "Small words", "Two or three words, key words in color", "Arial", 0.05, 0.03, 0.8, 0.68,
          highlight="#FFD93B", border=0.05, marks_strong=True, most_words=3),
)  # fmt: skip


def style_of(style_id: str) -> Style:
    return next(s for s in STYLES if s.id == style_id)


def look_for(style_id: str, vertical: bool) -> dict:
    """The settings a new subtitle in this style starts with, without its words."""
    style = style_of(style_id)
    return dict(
        style=style.id, font=style.font, color=style.color, highlight=style.highlight, outline=style.outline,
        size=style.tall_size if vertical else style.size, x=0.5, y=style.tall_y if vertical else style.y,
    )  # fmt: skip


LOOK_FIELDS = ("style", "font", "size", "color", "highlight", "outline", "x", "y")


def look_of(settings: CaptionSettings) -> dict:
    return {name: getattr(settings, name) for name in LOOK_FIELDS}


def written(text: str, settings: CaptionSettings) -> str:
    """The text as it appears on screen."""
    return text.upper() if style_of(settings.style).capitals else text
