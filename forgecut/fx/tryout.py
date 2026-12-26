"""A few seconds of the user's own video, so an effect can be tried on them while its sliders are moved."""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from ..playback.pictures import Pictures, Scene, _pixels
from ..plan import effects
from ..plan.curves import settled
from ..plan.schema import EditPlan, EffectSettings, TransitionSettings
from ..plan.timing import Arrangement
from ..project.model import MediaItem
from ..render.look import _passing
from ..render.motion import since, small
from ..render.person import Scissors
from .draw import Struck, on_picture

FPS = 15
LONG = 3.0  # seconds
HOLD = 0.5  # seconds before and after a transition
STEPS = 16  # pictures of the transition itself


@dataclass(frozen=True)
class Place:
    """Where in the edit it is tried."""

    plan: EditPlan
    media: dict[str, MediaItem]
    at: float  # the playhead
    layer_id: str = ""  # of the transition whose cut is shown
    files: dict[str, Path] = field(default_factory=dict)
    cuts: Callable = lambda _: ()


@dataclass(frozen=True, eq=False)
class Take:
    """One picture of the video; in a transition the other one too. Blue, green, red, nothing."""

    main: np.ndarray
    before: np.ndarray | None = None
    after: np.ndarray | None = None
    share: float | None = None
    opens: bool = False
    closes: bool = False


def _made(image) -> np.ndarray:
    pixels = _pixels(image).copy()
    pixels[..., 3] = 255
    return pixels


def _size(scene: Scene, room: tuple[int, int]) -> tuple[int, int]:
    scale = min(room[0] / scene.shape.width, room[1] / scene.shape.height)
    return max(2, round(scene.shape.width * scale)), max(2, round(scene.shape.height * scale))


def for_effect(place: Place, room: tuple[int, int], stopped: Callable[[], bool]) -> Iterator[Take]:
    """From the playhead on, without other effects and without subtitles."""
    plan = place.plan.changed(layers=tuple(l for l in place.plan.layers if l.type != "effect"))
    scene, pictures = Scene(plan, place.media, place.files, subtitles=False, cuts=place.cuts), Pictures()
    size, fps = _size(scene, room), scene.shape.fps
    start = max(0.0, min(place.at, Arrangement(plan).length - LONG))
    try:
        for n in range(round(LONG * FPS)):
            frame = round((start + n / FPS) * fps)
            if frame >= scene.frames or stopped():
                return
            if (image := pictures.make(scene, frame, *size)) is not None:
                yield Take(_made(image))
    finally:
        pictures.close()


def for_transition(place: Place, room: tuple[int, int], stopped: Callable[[], bool]) -> Iterator[Take]:
    """Both pictures of every moment around the cut."""
    plan = effects.set_layers(place.plan, [place.layer_id], {"kind": "crossfade"})
    plan = effects.with_length(plan, [place.layer_id], 1.0)
    scene, pictures = Scene(plan, place.media, place.files, subtitles=False, cuts=place.cuts), Pictures()
    size, fps, look = _size(scene, room), scene.shape.fps, scene.look
    there = next((p for p in look.passings if p.passage.layer.id == place.layer_id), None)
    if there is None:
        return
    hold = round(HOLD * FPS)
    before = [there.first - math.ceil(n * fps / FPS) for n in range(hold, 0, -1)] if there.before is not None else []
    after = [there.end + math.floor(n * fps / FPS) for n in range(hold)] if there.after is not None else []
    inside = [there.first + math.floor((n + 0.5) / STEPS * (there.end - there.first)) for n in range(STEPS)]
    try:
        for frame in (*before, *inside, *after):
            if stopped():
                return
            if not 0 <= frame < scene.frames:
                continue
            main, other = pictures.bare(scene, frame, *size)
            main, other = _made(main), _made(other) if other else None
            if not there.first <= frame < there.end:
                yield Take(main)
                continue
            first = there.after is None or there.before is not None and frame < there.cut
            yield Take(main, main if first else other, other if first else main, there.share(frame), there.before is None, there.after is None)
    finally:
        pictures.close()


def moved(last: Take, take: Take) -> np.ndarray | None:
    """How the picture moved since the one before, as much as in one picture of a video."""
    if last is take:
        return None
    motion = since(small([last.main]), small([take.main]))
    return None if motion is None else motion * (FPS / 30)


def shown(take: Take, settings: EffectSettings | TransitionSettings, at: float = 0.0, left: float = 0.0, person: np.ndarray | None = None, motion: np.ndarray | None = None, films: dict | None = None) -> np.ndarray:
    """This picture with the effect, or in the transition."""
    if isinstance(settings, TransitionSettings):
        if take.share is None:
            return take.main
        return _passing(settings, take.share, [take.before] if take.before is not None else None, [take.after] if take.after is not None else None, take.opens, take.closes)[0]
    picture = cv2.cvtColor(take.main, cv2.COLOR_BGRA2BGR)
    if person is not None and person.shape != picture.shape[:2]:
        person = cv2.resize(person, picture.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    past = settled(settings, max(0.0, at - 1 / 30)) if settings.curves else None
    return cv2.cvtColor(on_picture(picture, Struck(settled(settings, at), at, left, past), person, motion, films), cv2.COLOR_BGR2BGRA)


def people(takes: list[Take], stopped: Callable[[], bool]) -> Iterator[np.ndarray]:
    """Where the person is in each of them."""
    scissors = Scissors()
    for number, take in enumerate(takes):
        if stopped():
            return
        yield scissors.cut([take.main], number)
