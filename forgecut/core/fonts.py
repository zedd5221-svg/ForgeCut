"""Fonts of this PC. Needs a QGuiApplication."""

from functools import lru_cache

from PySide6.QtGui import QFont, QFontDatabase

PLAIN = "Segoe UI"
WEIGHTS = {" Black": QFont.Weight.Black, " Semibold": QFont.Weight.DemiBold, " Semilight": QFont.Weight.Light, " Light": QFont.Weight.Light}


@lru_cache(maxsize=256)
def font_of(family: str) -> tuple[str, QFont.Weight]:
    """A font that is on this PC, and how thick it is. Without this, Qt takes any font, even one with ornaments only."""
    family = family or PLAIN
    if QFontDatabase.hasFamily(family):
        return family, QFont.Weight.Bold if any("bold" in style.lower() for style in QFontDatabase.styles(family)) else QFont.Weight.Normal
    for name, weight in WEIGHTS.items():  # a thickness that is not a family of its own here
        if family.endswith(name) and QFontDatabase.hasFamily(family.removesuffix(name)):
            return family.removesuffix(name), weight
    return next((f for f in (PLAIN, "Arial") if QFontDatabase.hasFamily(f)), family), QFont.Weight.Bold
