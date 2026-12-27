"""What a video is exported for: its size, how many pictures a second, and how strongly it is compressed."""

from dataclasses import dataclass

from ..plan.schema import Format

QUALITIES = (("small", "Small file", 6, 0.55), ("normal", "Good", 0, 1.0), ("high", "Best", -3, 1.5))  # id, name, steps of compression, size of the file
SIZES = (480, 720, 1080, 1440, 2160)  # the short side
RATES = (24, 25, 30, 50, 60)
_STEPS = {"-crf", "-cq", "-global_quality", "-qp_i", "-qp_p", "-qp_b"}


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    about: str
    short: int = 0  # the short side in pixels. 0 is as large as the edit
    most_fps: float = 0  # 0 is as many as the edit has
    quality: str = "normal"
    tall: bool = False  # it is watched on a phone, so another shape is made vertical


PRESETS = (
    Preset("same", "Same as my edit", "The size and shape of your edit, as it is."),
    Preset("reels", "TikTok, Reels and Shorts", "1080 × 1920, vertical, for a phone.", 1080, 60, "normal", True),
    Preset("youtube_1080", "YouTube 1080p", "Full HD, the usual size on YouTube.", 1080, 60),
    Preset("youtube_4k", "YouTube 4K", "Four times as many pixels. The file is large, and it takes longer.", 2160, 60, "high"),
    Preset("custom", "Custom", "You choose the size, the frame rate and the quality."),
)


def preset_of(preset_id: str) -> Preset:
    return next((p for p in PRESETS if p.id == preset_id), PRESETS[0])


def scaled(shape: Format, short: int, fps: float | None = None) -> Format:
    factor = short / min(shape.width, shape.height)
    return Format(width=round(shape.width * factor / 2) * 2, height=round(shape.height * factor / 2) * 2, fps=fps or shape.fps)


def shape_for(preset: Preset, shape: Format) -> Format:
    """The size of the file for an edit of this shape."""
    if preset.id in ("same", "custom"):
        return shape
    fps = shape.fps
    while preset.most_fps and fps > preset.most_fps + 0.5:  # every second picture, so it stays even
        fps /= 2
    return scaled(shape, preset.short, fps)


def file_factor(quality: str) -> float:
    """How large the file is, compared with "normal"."""
    return next(f for q, _, _, f in QUALITIES if q == quality)


def with_quality(args: tuple[str, ...], quality: str) -> tuple[str, ...]:
    """The settings of an encoder, compressed less or more."""
    step = next(s for q, _, s, _ in QUALITIES if q == quality)
    done = list(args)
    for n, name in enumerate(done[:-1]):
        if name in _STEPS and step:
            done[n + 1] = str(int(done[n + 1]) + step)
    return tuple(done)
