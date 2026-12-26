"""Video effects and transitions.

Every effect is one function with a `@effect(...)` above it, which says its name, its group and the settings it uses,
so a new one needs nothing else: the browser, the Inspector, the AI and the genres read `KINDS`. `draw.py` puts them
on a frame, for the preview and the export. Transitions work the same way in `passing.py`.
"""

from . import art, blurs, camera, cards, charts, coding, colors, documentary, frames, glitch, lens, lights, maps, person, signs, space, titles, weather  # noqa: F401  they fill KINDS
from .kinds import GROUPS, KINDS, SAFE_FLASHES, Kind, Knob, defaults, flashes, name_of

__all__ = ["GROUPS", "KINDS", "SAFE_FLASHES", "Kind", "Knob", "defaults", "flashes", "name_of"]
