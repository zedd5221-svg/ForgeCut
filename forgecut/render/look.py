"""What lies over the pictures of the clips: motion blur, colors, transitions, vignette, effects, paper graphics, overlays, grain and letterbox.

`Look` knows what every frame needs. `finish` does it, for the pictures of the preview (one plane with
blue, green, red and nothing) and those of the export (yuv420p, three planes), in the same order:
the motion blur and the colors of each clip, the transition, the colors of the whole video and the vignette. Then comes
the stack, from the lowest layer to the highest, as `plan/stack.py` says: normally the effects that need the person,
graphics, overlays, the other effects, grain, and the bars.
"""

import math
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from operator import itemgetter

import cv2
import numpy as np

from ..fusion.draw import Film, wanted
from ..fx import KINDS as EFFECTS
from ..fx import passing
from ..fx.draw import Struck, strike
from ..fx.pixels import as_before, as_picture
from ..graphics.overlays import Laid, Shown, lay
from ..graphics.stage import Moment, Stage
from ..plan.curves import most_of, settled, still_at, value_of
from ..plan.schema import Color, ColorSettings, Format, TransitionSettings
from ..plan.stack import GRAIN, GRAPHIC, level_of, order_of
from ..plan.timing import Arrangement, Passage, Placed, continues, effects_of, frames_of, overlays_of, pages_of, passage_of, songs_of, source_time
from ..project.model import MediaItem
from .colors import Grader, changes_nothing, looked_up
from .geometry import smooth
from .motion import small, smeared, since
from .room import Room, Seen, draws, through

Planes = list[np.ndarray]
Cuts = Callable[[str], Sequence[float]]  # where the scene changes in a file

DARK, LIGHT = {1: (0,), 3: (16, 128, 128)}, {1: (255,), 3: (235, 128, 128)}
NO_SCENES: Cuts = lambda _: ()


@dataclass(frozen=True)
class Passing:
    """A transition, in frames of the finished video."""

    passage: Passage
    first: int
    cut: int
    end: int
    before: int | None  # the numbers of the clips
    after: int | None

    @property
    def kind(self) -> str:
        return self.passage.layer.settings.kind

    @property
    def needs_both(self) -> bool:
        """Two pictures at the same time."""
        return self.before is not None and self.after is not None and passing.KINDS[self.kind].both

    def share(self, frame: int) -> float:
        """How far it is, from 0 to 1. The cut is always in the middle. Next to black, the first or last frame is all black."""
        if self.before is None:
            return (frame - self.first) / (self.end - self.first)
        if self.after is None:
            return (frame + 1 - self.first) / (self.end - self.first)
        if frame < self.cut:
            return 0.5 * (frame + 0.5 - self.first) / (self.cut - self.first)
        return 0.5 + 0.5 * (frame + 0.5 - self.cut) / (self.end - self.cut)


@dataclass(frozen=True)
class Other:
    """The second picture in a transition: a clip before it starts, or after it ended. The picture stands
    still where the scene in the file changes, so nothing is seen of another scene."""

    clip: int  # its number
    moment: float  # of the source
    placed: float  # the moment that decides the zoom and the framing: always inside the clip
    low: float  # the pictures between these two moments may be shown
    high: float


class Look:
    def __init__(self, order: Arrangement, shape: Format, media: Callable[[str], MediaItem | None], cuts: Cuts = NO_SCENES):
        self.order, self.shape, self._media, self._cuts = order, shape, media, cuts
        plan, fps = order.plan, shape.fps
        self.firsts = frames_of(order, fps)
        shown = [] if plan.tracks.look.hidden else [l for l in plan.layers if l.enabled and l.type in ("color", "bars")]
        self._bars = [l for l in shown if l.type == "bars"]
        over = [l for l in shown if l.type == "color" and l.clip_id is None]
        self._over = [l for l in over if l.level is None]
        self._stacked = [l for l in over if l.level is not None]  # the user gave them another place
        self._own: dict[int, list[Color]] = {}
        numbers = {clip.id: n for n, clip in enumerate(order.clips)}
        for layer in shown:
            if layer.type == "color" and layer.clip_id in numbers:
                self._own.setdefault(numbers[layer.clip_id], []).append(layer)
        self.passings = [] if plan.tracks.transitions.hidden else self._find(numbers)
        self._starts = [p.first for p in self.passings]
        self.pages, self.overs, self.effects = pages_of(order), overlays_of(order), effects_of(order)
        self._songs = {e.layer.id: songs_of(order, e.layer.settings.code.media_id) for e in self.effects if e.layer.settings.code}
        self._with_files = any(e.layer.settings.files() for e in self.effects)
        self.world = Room(order, shape)
        self._drawn = {e.layer.id for e in self.effects if draws(e.layer.settings)}
        self._blurred = {n for n, clip in enumerate(order.clips) if most_of(clip.settings, "motion_blur") > 0}

    def _find(self, numbers: dict[str, int]) -> list[Passing]:
        fps, found, taken = self.shape.fps, [], []
        layers = [l for l in self.order.plan.layers if l.type == "transition" and l.enabled]
        for layer in sorted(layers, key=lambda l: l.settings.at == "end"):
            there = passage_of(layer, self.order)
            if there is None:
                continue
            first, end = math.floor(there.start * fps + 0.5001), math.floor(there.end * fps + 0.5001)
            before, after = (numbers[c.id] if c else None for c in (there.before, there.after))
            cut = self.firsts[after] if after is not None else self.firsts[before + 1]
            if before is not None and after is not None:
                first, end = min(first, cut - 1), max(end, cut + 1)
            first, end = max(first, self.firsts[before] if before is not None else cut), min(end, self.firsts[after + 1] if after is not None else cut)
            if end > first and first <= cut <= end and (before is None or after is None or first < cut < end) and not any(a < end and first < b for a, b in taken):
                taken.append((first, end))
                found.append(Passing(there, first, cut, end, before, after))
        return sorted(found, key=lambda p: p.first)

    # What a frame needs

    def number(self, frame: int) -> int:
        """Which clip a frame belongs to."""
        return min(max(0, bisect_right(self.firsts, frame) - 1), len(self.order.clips) - 1)

    def passing(self, frame: int) -> Passing | None:
        place = bisect_right(self._starts, frame) - 1
        return self.passings[place] if place >= 0 and frame < self.passings[place].end else None

    def other(self, frame: int) -> Other | None:
        """The second picture that this frame needs."""
        now = self.passing(frame)
        if now is None or not now.needs_both:
            return None
        number = now.after if frame < now.cut else now.before
        return self.beside(number, frame)

    def beside(self, number: int, frame: int) -> Other:
        clip, fps = self.order.clips[number], self.shape.fps
        moment = source_time(clip, frame, fps)
        low, high = self.room(clip)
        return Other(number, moment, min(max(moment, clip.edit.start), max(clip.edit.start, clip.edit.end - 1e-4)), low, high)

    def room(self, clip: Placed) -> tuple[float, float]:
        """How far the scene goes on in the file, before and after the clip. Between two pictures, so rounding does no harm."""
        item = self._media(clip.edit.media_id)
        half = 0.5 / (item.fps if item and item.fps else 30)
        cuts = self._cuts(clip.edit.media_id)
        low = max((c - half for c in cuts if c <= clip.edit.start + half), default=-math.inf)
        return low, min((c - half for c in cuts if c >= clip.edit.end - half), default=math.inf)

    def colors_of(self, number: int, moment: float) -> tuple[ColorSettings, ...]:
        """The colors that belong to this clip. `moment` is in its file."""
        edit = self.order.clips[number].edit
        moment = min(max(moment, edit.start), max(edit.start, edit.end - 1e-4))
        return tuple(settled(l.settings, moment) for l in self._own.get(number, ()) if l.start - 1e-4 <= moment < l.end)

    def colors_over(self, frame: int) -> tuple[ColorSettings, ...]:
        return tuple(settled(l.settings, self._since(l, frame)) for l in self._over if _during(l, frame, self.shape.fps))

    def _since(self, layer, frame: int) -> float:
        """Seconds since a layer over the whole video started."""
        return frame / self.shape.fps - layer.start

    def _changing(self, number: int, moment: float, frame: int) -> bool:
        """The colors are other ones in the next picture."""
        return any(not still_at(l.settings, moment) for l in self._own.get(number, ())) or any(not still_at(l.settings, self._since(l, frame)) for l in self._over)

    def bars(self, frame: int) -> float | None:
        """How wide the picture between the bars is, for a height of 1."""
        now = [value_of(l.settings, "ratio", self._since(l, frame)) for l in self._bars if _during(l, frame, self.shape.fps)]
        return now[-1] if now else None

    def graphic(self, frame: int) -> Moment | None:
        now = frame / self.shape.fps + 1e-6
        page = next((p for p in self.pages if p.start <= now < p.end), None)
        return Moment(page.layer.settings, now - page.start, page.end - now, page.comes, page.leaves) if page else None

    def overlays(self, frame: int) -> list[Shown]:
        """The lowest one first."""
        now, room = frame / self.shape.fps + 1e-6, self.world
        return [
            Shown(o.layer.id, o.layer.settings, now - o.start, o.end - now, o.comes, o.leaves, order_of(o.layer, o.start, o.end), None if room.empty else room.layer(o.layer, now))
            for o in self.overs
            if o.start <= now < o.end
        ]

    def struck(self, frame: int) -> list[Struck]:
        """The effects, the lowest one first."""
        now, step, found = frame / self.shape.fps + 1e-6, 1 / self.shape.fps, []
        for e in self.effects:
            if e.start <= now < e.end:
                s, at = e.layer.settings, now - e.start
                past, song = settled(s, at - step) if s.curves and at >= step else None, None
                if played := self._songs.get(e.layer.id):
                    song = next((float(p.song(now)) for p in played if p.start - 1e-6 <= now < p.end), None)
                    if song is None and e.layer.clip_id is None:  # another clip plays between two parts of the song
                        continue
                s, seen = settled(s, at), None
                if not self.world.empty:
                    s, past, seen = self._in_room(e.layer, s, past, now)
                found.append(Struck(s, at, e.end - now, past, order_of(e.layer, e.start, e.end), e.layer.id, step, song, seen))
        return found

    def _in_room(self, layer, s, past, now: float):
        """What an effect draws is seen by the camera. One that changes a place of the picture goes along with that place."""
        if layer.id in self._drawn:
            return s, past, self.world.layer(layer, now, s)
        knobs = EFFECTS[s.kind].knobs if s.kind in EFFECTS and s.comp is None else {}
        if "x" not in knobs or "y" not in knobs:
            return s, past, None
        x, y = (min(1.0, max(0.0, v)) for v in self.world.point(layer, now, s.x, s.y, level_of(layer) <= GRAPHIC))
        there = {"x": x, "y": y}
        return s.model_copy(update=there), past and past.model_copy(update=there), None

    def _sees(self, frame: int) -> tuple[Seen, str] | None:
        """How the camera sees the video now, and what is beside it."""
        now = frame / self.shape.fps + 1e-6
        looks = self.world.camera(now)
        seen = self.world.video(now) if looks else None
        return (seen, looks[1].edge) if seen else None

    def films(self, frame: int) -> list[Film]:
        """The pictures, clips and 3D models that effects need now."""
        return [film for one in self.struck(frame) for film in wanted(one.settings, one.at, one.id)] if self._with_files else []

    def needs_person(self, frame: int) -> bool:
        """Something lies behind the people in the picture, or only on them."""
        graphic = self.graphic(frame)
        return bool(graphic and graphic.needs_person) or any(e.needs_person for e in self.struck(frame))

    def shutter(self, number: int, moment: float) -> float:
        """How long the shutter is open while this clip plays, compared with the time between two pictures."""
        return 2 * value_of(self.order.clips[number].settings, "motion_blur", moment) if number in self._blurred else 0.0

    def needs_motion(self, frame: int) -> bool:
        """Something has to know how the picture moves."""
        if self.number(frame) in self._blurred or any(e.needs_motion for e in self.struck(frame)):
            return True
        there = self.other(frame) if self._blurred else None
        return there is not None and there.clip in self._blurred

    def before(self, frame: int, number: int) -> int | None:
        """The clip whose picture, one frame earlier, is the one from which this clip goes on. None when it only starts now."""
        if frame <= 0:
            return None
        last = self.number(frame - 1)
        there = self.other(frame - 1)
        if number == last or (there and there.clip == number):
            return number
        clips = self.order.clips
        if last == number - 1 and continues(clips[last], clips[number]) and clips[last].settings == clips[number].settings:
            return last  # it was only split there
        return None

    def plain(self, frame: int) -> bool:
        """Nothing lies over the picture."""
        return self.quiet(frame, frame + 1)

    def quiet(self, first: int, end: int) -> bool:
        """Nothing lies over any of these frames."""
        fps = self.shape.fps
        layers = (*self._bars, *self._over, *self._stacked, *self.pages, *self.overs, *self.effects, *self.world.cameras)
        if any(p.first < end and first < p.end for p in self.passings) or any(l.start * fps < end and first <= l.end * fps for l in layers):
            return False
        return not any(self.firsts[n] < end and first < self.firsts[n + 1] for n in (*self._own, *self._blurred))

    # Doing it

    def finish(self, frame: int, main: Planes, other: Planes | None, grader: Grader, stage: Stage | None = None, persons: Sequence[np.ndarray | None] = (None, None),
               laid: Sequence[Laid] = (), motions: Sequence[np.ndarray | None] = (None, None), films: dict[str, np.ndarray] | None = None) -> Planes:  # fmt: skip
        """`main` is the picture of the clip that this frame belongs to, and `other` the one that `other(frame)` asks for.
        Both have the shape of the video, in any size. `persons` are the masks of the people in them, when `needs_person(frame)`.
        Without a `stage` there are no graphics. `laid` is what `Overlays.ready` made of `overlays(frame)`. `motions` says
        how both pictures moved, see `Flows`, when `needs_motion(frame)`. `films` is what `Overlays.films` made of `films(frame)`."""
        number, now, over = self.number(frame), self.passing(frame), self.colors_over(frame)
        moment = source_time(self.order.clips[number], frame, self.shape.fps)
        own, quick = self.colors_of(number, moment), self._changing(number, moment, frame)
        main = smeared(main, motions[0], self.shutter(number, moment))
        edges = [_strength(own, over, name) for name in ("vignette", "grain")]
        if now is None:
            out = _grade(main, (*own, *over), grader, quick)
        elif now.needs_both and other is None:  # the other clip can't be read
            out = _grade(main, (*own, *over), grader, quick)
        else:
            share, second = now.share(frame), None
            if other is not None:
                beside = self.other(frame)
                theirs = self.colors_of(beside.clip, beside.placed)
                quick = quick or self._changing(beside.clip, beside.placed, frame)
                second = _grade(smeared(other, motions[1], self.shutter(beside.clip, beside.placed)), theirs, grader, quick)
                rest = share if frame < now.cut else 1 - share
                edges = [mine * (1 - rest) + _strength(theirs, over, name) * rest for mine, name in zip(edges, ("vignette", "grain"))]
            first = _grade(main, own, grader, quick)
            before, after = (first, second) if now.after is None or (now.before is not None and frame < now.cut) else (second, first)
            out = _grade(_passing(now.passage.layer.settings, share, before, after, now.before is None, now.after is None), over, grader, quick)
        vignette, grain = edges
        sees = self._sees(frame)
        if vignette > 0.003 and not sees:
            out = _vignette(out, vignette)
        person = persons[0]
        if now and person is not None and persons[1] is not None:
            person = _person(now.passage.layer.settings, now.share(frame), *(persons if frame < now.cut else persons[::-1]))
        sheets = self._sheets(frame, laid, grain)
        if sees:  # the effects of the person and the paper belong to the picture, so they come first
            mine = next((n for n, (place, kind, thing) in enumerate(sheets) if place[0] > GRAPHIC or kind != "graphic" and (kind != "effect" or thing.id in self._drawn)), len(sheets))
            out = self._stacked_on(out, sheets[:mine], frame, grader, stage, person, motions, films)
            out, person = through(out, *sees), person if person is None else through([person], *sees)[0]
            out = _vignette(out, vignette) if vignette > 0.003 else out
            sheets = sheets[mine:]
        return self._stacked_on(out, sheets, frame, grader, stage, person, motions, films)

    def _stacked_on(self, out: Planes, sheets: list, frame: int, grader: Grader, stage: Stage | None, person: np.ndarray | None, motions: Sequence[np.ndarray | None], films: dict[str, np.ndarray] | None) -> Planes:
        for kind, sheets in groupby(sheets, key=itemgetter(1)):
            things = [thing for _, _, thing in sheets]
            if kind == "effect":
                out = strike(out, things, person, motions[0], films)
            elif kind == "overlay":
                out = lay(out, things)
            for thing in things if kind not in ("effect", "overlay") else ():
                if kind == "graphic" and stage:
                    out = stage.show(out, thing, self.shape, person)
                elif kind == "color":
                    settings, changing = thing
                    out = _grade(out, (settings,), grader, changing)
                    out = _vignette(out, settings.vignette) if settings.vignette > 0.003 else out
                    out = _grain(out, settings.grain, frame, self.shape) if settings.grain > 0.003 else out
                elif kind == "grain":
                    out = _grain(out, thing, frame, self.shape)
                elif kind == "bars":
                    out = _letterbox(out, thing, self.shape)
        return out

    def _sheets(self, frame: int, laid: Sequence[Laid], grain: float) -> list[tuple[tuple, str, object]]:
        """What lies over the picture now, the lowest first: its place, its kind, and what is needed to draw it."""
        found = [(e.place, "effect", e) for e in self.struck(frame)] + [(l.place, "overlay", l) for l in laid]
        if graphic := self.graphic(frame):
            page = next(p for p in self.pages if p.layer.settings is graphic.settings)
            found.append((order_of(page.layer, page.start, page.end), "graphic", graphic))
        for layer in self._stacked:
            if _during(layer, frame, self.shape.fps):
                at = self._since(layer, frame)
                found.append((order_of(layer, layer.start, layer.end), "color", (settled(layer.settings, at), not still_at(layer.settings, at))))
        if grain > 0.003:
            found.append(((GRAIN,), "grain", grain))
        if bars := [l for l in self._bars if _during(l, frame, self.shape.fps)]:
            found.append((order_of(bars[-1], bars[-1].start, bars[-1].end), "bars", self.bars(frame)))
        return sorted(found, key=itemgetter(0))


class Flows:
    """How the pictures of the clips move, for the export: it gets one frame after another."""

    def __init__(self, look: Look):
        self._look, self._last = look, {}

    def next(self, frame: int, pictures: Sequence[tuple[int, Planes | None]]) -> list[np.ndarray | None]:
        """`pictures` are those of the clips with these numbers in this frame."""
        soon = frame + 1 < self._look.firsts[-1] and self._look.needs_motion(frame + 1)
        if not soon and not self._look.needs_motion(frame):
            self._last = {}
            return [None, None]
        now = {number: small(planes) for number, planes in pictures if planes is not None}
        before = [self._look.before(frame, number) for number, _ in pictures]
        found = [since(self._last[b], now[number]) if b in self._last and number in now else None for b, (number, _) in zip(before, pictures)]
        self._last = now
        return [*found, None][:2]


def _during(layer, frame: int, fps: float) -> bool:
    """The same rule as for subtitles."""
    return layer.start <= frame / fps + 1e-6 < layer.end


def _strength(own, over, name: str) -> float:
    left = 1.0
    for one in (*own, *over):
        left *= 1 - getattr(one, name)
    return 1 - left


# The pixels. Nothing here changes a picture that it was given.


def yuv_planes(picture: np.ndarray, width: int, height: int) -> Planes:
    """The three planes of a yuv420p picture that is all in one row."""
    whole, part = width * height, width * height // 4
    return [
        picture[:whole].reshape(height, width),
        picture[whole : whole + part].reshape(height // 2, width // 2),
        picture[whole + part : whole + 2 * part].reshape(height // 2, width // 2),
    ]


def in_one_row(planes: Planes) -> np.ndarray:
    first = planes[0].base
    if first is not None and first.ndim == 1 and first.size == sum(p.size for p in planes) and all(p.base is first for p in planes):
        return first
    return np.concatenate([p.reshape(-1) for p in planes])


def _grade(planes: Planes, settings: tuple[ColorSettings, ...], grader: Grader, quick: bool = False) -> Planes:
    """`quick` is for colors that are other ones in every picture."""
    if all(changes_nothing(c) for c in settings):
        return planes
    if quick:
        return as_before(looked_up(as_picture(planes), settings), len(planes))
    if len(planes) == 1:
        return [grader.bgra(planes[0], settings)]
    high, wide = planes[0].shape
    return yuv_planes(grader.yuv(in_one_row(planes), wide, high, settings), wide, high)


def _level(planes: Planes, share: float, color: tuple[int, ...]) -> Planes:
    """This much of the picture, and the rest in one color."""
    return [cv2.addWeighted(p, share, p, 0, c * (1 - share)) for p, c in zip(planes, color)]


def _person(settings: TransitionSettings, share: float, before: np.ndarray, after: np.ndarray) -> np.ndarray:
    """Where the person is, during a transition."""
    if settings.kind in ("slide", "whip"):
        return _pushed(settings, share, [before], [after], [before])[0]
    return passing.person(before, after, settings, share)


def _passing(settings: TransitionSettings, share: float, before: Planes | None, after: Planes | None, from_dark: bool, to_dark: bool) -> Planes:
    """One moment of a transition. One of the pictures may be missing, when it isn't seen or when it is black."""
    kind, there = settings.kind, before or after
    if passing.KINDS[kind].draw:
        done = passing.seen(as_picture(before) if before else None, as_picture(after) if after else None, settings, share, from_dark, to_dark)
        return as_before(done, len(there))
    color = (LIGHT if kind == "fade_white" else DARK)[len(there)]
    if kind in ("slide", "whip"):
        return _pushed(settings, share, before, after, there)
    if from_dark or to_dark:
        return _level(there, share if from_dark else 1 - share, color)
    if kind == "crossfade":
        return [cv2.addWeighted(a, 1 - share, b, share, 0) for a, b in zip(before, after)]
    return _level(there, abs(share - 0.5) * 2, color)


def _to_left(plane: np.ndarray, way: str) -> np.ndarray:
    """The same pixels, seen so that what moves this way moves to the left."""
    if way in ("up", "down"):
        plane = plane.swapaxes(0, 1)
    return plane[:, ::-1] if way in ("right", "down") else plane


def _pushed(settings: TransitionSettings, share: float, before: Planes | None, after: Planes | None, like: Planes) -> Planes:
    """The new picture pushes the old one away. A whip does it like a quick turn of the camera."""
    done, way, out = smooth(share), settings.way, []
    wide = _to_left(like[0], way).shape[1]
    step = min(wide, max(0, round(done * wide / 2) * 2))
    for number, plane in enumerate(like):
        new = np.full_like(plane, DARK[len(like)][number])
        seen = _to_left(new, way)
        part = step * seen.shape[1] // wide
        if before is not None and part < seen.shape[1]:
            seen[:, : seen.shape[1] - part] = _to_left(before[number], way)[:, part:]
        if after is not None and part:
            seen[:, seen.shape[1] - part :] = _to_left(after[number], way)[:, :part]
        if settings.kind == "whip":
            blur = round(math.sin(math.pi * share) * seen.shape[1] * 0.16)
            if blur > 1:
                new = cv2.blur(new, (blur, 1) if way in ("left", "right") else (1, blur), borderType=cv2.BORDER_REPLICATE)
        out.append(new)
    return out


@lru_cache(maxsize=12)
def _shade(width: int, height: int, strength: float, channels: int) -> np.ndarray:
    """How much of the light is left: all of it in the middle, less in the corners."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    far = np.hypot((x + 0.5) / width - 0.5, (y + 0.5) / height - 0.5) / math.hypot(0.5, 0.5)
    part = np.clip((far - 0.35) / 0.75, 0, 1)
    mask = np.round((1 - 0.85 * strength * part * part * (3 - 2 * part)) * 255).astype(np.uint8)
    return cv2.merge([mask] * channels) if channels > 1 else mask


def _vignette(planes: Planes, strength: float) -> Planes:
    strength, out = round(strength, 2), []
    for plane, dark in zip(planes, DARK[len(planes)]):
        mask = _shade(plane.shape[1], plane.shape[0], strength, plane.shape[2] if plane.ndim == 3 else 1)
        new = cv2.multiply(plane, mask, scale=1 / 255)
        out.append(cv2.add(new, _lift(plane.shape[1], plane.shape[0], strength, dark)) if dark else new)
    return out


@lru_cache(maxsize=12)
def _lift(width: int, height: int, strength: float, dark: int) -> np.ndarray:
    """Black isn't 0 in the pictures of the export."""
    mask = _shade(width, height, strength, 1)
    return np.round(dark * (1 - mask / 255.0)).astype(np.uint8)


ROOM = 96  # pixels; the pattern of the grain jumps this far, so it is another one in every frame


@lru_cache(maxsize=4)
def _pattern(wide: int, high: int, width: int, height: int) -> np.ndarray:
    """Noise like in film, for a video of `wide` x `high`, in a picture of `width` x `height`."""
    size = max(1.0, min(wide, high) / 900)  # pixels of one grain
    rows, columns = round((high + ROOM) / size), round((wide + ROOM) / size)
    noise = np.random.default_rng(7).normal(0, 1, (rows, columns)).astype(np.float32)
    noise = cv2.GaussianBlur(noise, (0, 0), 0.6)
    noise = cv2.resize(noise, (wide + ROOM, high + ROOM), interpolation=cv2.INTER_CUBIC)
    noise /= noise.std()
    if (width, height) != (wide, high):  # a small preview shows it as softly as a small video does
        noise = cv2.resize(noise, (round((wide + ROOM) * width / wide), round((high + ROOM) * height / high)), interpolation=cv2.INTER_AREA)
    return np.clip(np.round(noise * 32), -127, 127).astype(np.int16)


def _grain(planes: Planes, strength: float, frame: int, shape: Format) -> Planes:
    light = planes[0]
    high, wide = light.shape[:2]
    small = light.ndim == 3
    pattern = _pattern(shape.width, shape.height, wide, high)
    turn = np.random.default_rng(frame)
    y, x = (int(turn.integers(0, room - size + 1)) for room, size in zip(pattern.shape, (high, wide)))
    grey = cv2.cvtColor(light, cv2.COLOR_BGRA2GRAY) if small else light
    much = cv2.LUT(grey, _much(small)).astype(np.int16)
    scale = strength * 13 / 32 / 255 * (1 if small else 219 / 255)
    noise = cv2.multiply(pattern[y : y + high, x : x + wide], much, scale=scale, dtype=cv2.CV_16S)
    new = cv2.add(light, cv2.merge([noise] * 4) if small else noise, dtype=cv2.CV_8U)
    return [new, *planes[1:]]


@lru_cache(maxsize=2)
def _much(full: bool) -> np.ndarray:
    """The most grain is in the middle greys, and none in black and white."""
    light = np.arange(256) / 255 if full else np.clip((np.arange(256) - 16) / 219, 0, 1)
    return np.round(255 * np.clip(4 * light * (1 - light), 0, 1) ** 0.6).astype(np.uint8)


def free_box(shape: Format, ratio: float) -> tuple[int, int, int, int]:
    """Left, top, right and bottom of the picture between the bars, in pixels of the finished video."""
    if shape.width / shape.height < ratio:
        bar = round((shape.height - shape.width / ratio) / 4) * 2
        return 0, bar, shape.width, shape.height - bar
    bar = round((shape.width - shape.height * ratio) / 4) * 2
    return bar, 0, shape.width - bar, shape.height


def _letterbox(planes: Planes, ratio: float, shape: Format) -> Planes:
    left, top, right, bottom = free_box(shape, ratio)
    out = []
    for plane, dark in zip(planes, DARK[len(planes)]):
        high, wide = plane.shape[:2]
        a, b = round(top * high / shape.height), round(bottom * high / shape.height)
        c, d = round(left * wide / shape.width), round(right * wide / shape.width)
        new = np.full_like(plane, dark)
        new[a:b, c:d] = plane[a:b, c:d]
        out.append(new)
    return out
