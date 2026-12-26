"""3D effects: real shapes with thickness, light and shadow, drawn by `space/render.py`.

One unit is the short side of the picture. `n.film` is the picture, clip or 3D model that the user put into the effect.
"""

import math
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor

from ..space.mesh import SHAPES, Mesh, ball, box_line, from_picture, letters, made, shape, spread, thick
from ..space.render import FAR, Body, at, facing, laid_on, over, placed, seen, spot, turned
from ..space.skins import MATERIALS, darker
from .kinds import Now, effect
from .letters import amount_in, font, onto, rows_in, stand_in
from .moves import back, both, bounce, clamp, coming, out, spring, staying
from .tools import between, bgr, dice, masked, pace, screen, soft, unit

COLORED = ("skin", ("plastic", "clay", "metal", "glass", "neon"))  # gold, chrome and foil have a color of their own
SKIN = lambda normal: (normal, "Made of", MATERIALS)  # noqa: E731
LETTERS = {
    "pop": "Letters pop up", "fall": "Letters fall down", "fly": "Letters fly in", "flip": "Letters turn over", "mix": "Letters come together", "turn": "Turns in as one",
    "slam": "Slams onto the picture", "none": "Is there at once",
}  # fmt: skip
THINGS = {"grow": "Pops up", "turn": "Turns in", "fall": "Falls and bounces", "rise": "Comes from below", "slam": "Flies past the camera", "far": "Comes from far away", "none": "Is there at once"}
GROUND = {"blur": "Blurred video behind it", "color": "Colors behind it", "video": "The video behind it"}
FONT = ("Impact", "Font")


@dataclass(frozen=True)
class Move:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    size: float = 1.0
    turn_x: float = 0.0
    turn_y: float = 0.0
    turn_z: float = 0.0
    solid: float = 1.0

    @property
    def pose(self) -> np.ndarray:
        return at(self.x, self.y, self.z, max(1e-3, self.size)) @ _turned(self.turn_x, self.turn_y, self.turn_z)


STILL = Move()


def _move(way: str, n: Now, place: float = 0.0, seed: int = 0, number: int = 0) -> Move:
    """How it is moved away from its place now, while it comes or goes."""
    if way == "none":
        return Move()
    t, gone = coming(n, place), 1 - both(staying(n))
    solid = clamp(t * 5) * (1 - clamp(gone * 1.15))
    if way in ("pop", "grow"):
        return Move(size=max(0.0, spring(t)) * (1 - gone), solid=1.0 if t > 0 and gone < 1 else 0.0)
    if way == "fall":
        return Move(y=(1 - bounce(t)) * 1.3 - 1.7 * gone**2, turn_z=(1 - out(t)) * (14 if number % 2 else -14) + 25 * gone, solid=1.0 if t > 0 and gone < 1 else 0.0)
    if way == "rise":
        return Move(y=-(1 - back(t)) * 0.7 - 0.7 * gone, solid=solid)
    if way == "fly":
        return Move(x=(1 - out(t)) * 0.35, z=(1 - out(t)) * 1.95 - 3 * gone, turn_y=(1 - out(t)) * -70, solid=solid)
    if way == "slam":
        return Move(z=(1 - out(clamp(t * 1.6))) * 2.0 - 5 * gone, solid=solid, turn_z=(1 - out(clamp(t * 1.6))) * -10)
    if way == "far":
        return Move(z=-(1 - out(t)) * 14 + 1.3 * gone, solid=solid * (1 - clamp(gone * 1.6)))
    if way == "flip":
        return Move(turn_x=(1 - back(t)) * 100 + 95 * gone, solid=solid)
    if way == "turn":
        return Move(turn_y=(1 - out(t)) * -200 + 160 * gone, size=out(t) * (1 - 0.6 * gone), solid=solid)
    if way == "mix":
        far, turn = 1 - out(t) + gone, dice(seed, number, 5)
        x, y, z, a, b, c = turn.uniform(-1, 1, 6)
        return Move(x * 1.1 * far, y * 0.8 * far, z * 1.2 * far, 1.0, a * 260 * far, b * 260 * far, c * 180 * far, solid)
    return Move()


def _swing(s, n: Now, much: float = 11.0) -> tuple[float, float]:
    """Slow turning to and fro, in degrees: up and down, and to the sides."""
    if not s.speed:
        return 0.0, 0.0
    rate = pace(0.4, 5, s.speed)
    much *= 0.35 + 0.65 * s.speed
    return much * 0.35 * math.sin(n.at * rate * 0.8 + 1), much * math.sin(n.at * rate)


def _turned(x: float, y: float, z: float = 0.0) -> np.ndarray:
    """As if it stood on a turntable, and we looked at that from above or below."""
    return turned(x) @ turned(0, y) @ turned(0, 0, z)


def _faces(p: np.ndarray, bodies: list[Body], s) -> np.ndarray:
    """With the shadow that the user set, and light around glowing things."""
    return over(p, bodies, shadow=0.75 * s.strength, glow=0.75 if s.skin == "neon" else 0.0)


def _written(text: str, family: str, deep: float, round_edges: float = 0.018):
    text = "\n".join(rows_in(text))
    return letters(text, family or FONT[0], round(deep, 2), round_edges) if text else ()


def _fitting(parts, p: np.ndarray, share: float) -> float:
    """How large letters are when they fill this share of the picture."""
    (wide, high), side = spread(parts), unit(p)
    return share * min(p.shape[1] / side / wide, 0.86 * p.shape[0] / side / high)


# Text


@effect("text_3d", "3D text", "space", "Thick letters with light and shadow, in many materials", long=4.0, text=("YOUR\nTITLE", "Your text"), font=FONT, skin=SKIN("gold"), way=("pop", "How it comes and goes", LETTERS), color=("#FF5A36", "Front"), color2=("#8E1B0C", "Sides"), size=(0.62, "Size"), amount=(0.45, "Thickness"), turn_x=(9.0, "Tilt back"), turn_y=(-18.0, "Turn around"), angle=(0.0, "Turned"), speed=(0.4, "Swings"), strength=(0.55, "Shadow"), x=(0.5, "Left, right"), y=(0.5, "Up, down"), only={"color": COLORED, "color2": COLORED}, words="title words gold chrome intro logo extrude typography motion graphics")
def text_3d(p, s, n):
    parts = _written(s.text, s.font, between(0.04, 0.7, s.amount))
    if not parts:
        return p
    size = _fitting(parts, p, between(0.12, 1.0, s.size))
    (x, y), (a, b) = spot(p, s.x, s.y), _swing(s, n)
    alone = s.way in ("turn", "slam", "none")
    one = _move(s.way, n) if alone else Move()
    whole = at(x, y) @ _turned(s.turn_x + a, s.turn_y + b, s.angle) @ one.pose @ at(size=size)
    bodies = []
    for part in parts:
        move = Move() if alone else _move(s.way, n, part.number / max(1, len(parts) - 1), s.seed, part.number)
        # a letter turns and grows around its own middle
        pose = whole @ at(part.x + move.x / size, part.y + 0.35 + move.y / size, move.z / size, max(1e-3, move.size)) @ turned(move.turn_x, move.turn_y, move.turn_z) @ at(0, -0.35)
        bodies.append(Body(part.mesh, pose, (s.skin, s.color), (s.skin, s.color2), solid=move.solid * one.solid))
    return _faces(p, bodies, s)


@effect("orbit_3d", "Text around you", "space", "Words turn around the person: in front of them, and behind them", long=4.0, person=True, alone=True, text=("LOOK AT THIS", "Your text"), font=FONT, skin=SKIN("neon"), color=("#FFE14D", "Front"), color2=("#A86A00", "Sides"), size=(0.4, "Size of the letters"), amount=(0.5, "How wide the ring is"), speed=(0.45, "Speed"), turn_x=(-14.0, "Tilt back"), angle=(-8.0, "Turned"), strength=(0.4, "Shadow"), x=(0.5, "Left, right"), y=(0.52, "Up, down"), only={"color": COLORED, "color2": COLORED}, words="ring orbit planet behind person title words circle")
def orbit_3d(p, s, n):
    parts = _written(s.text.replace("\n", " "), s.font, 0.16)
    if not parts:
        return p
    size, far = between(0.07, 0.34, s.size), between(0.3, 0.95, s.amount)
    long = spread(parts)[0] * size
    around = 2 * math.pi * far
    times = max(1, int(around // (long + 0.8 * size))) if long < around else 1
    size = min(size, size * around / (long + 0.8 * size)) if long >= around else size
    (x, y), here = spot(p, s.x, s.y), out(coming(n)) * both(staying(n))
    turn = -math.degrees(n.at * pace(0.25, 3.5, s.speed)) if s.speed else 0.0
    whole = at(x, y, -0.15) @ turned(s.turn_x, 0, s.angle) @ at(size=max(1e-3, here))
    behind, front = [], []
    for copy in range(times):
        for part in parts:
            way = turn + math.degrees((part.x + spread(parts)[0] / 2) * size / far) + 360 * copy / times
            pose = whole @ turned(0, way) @ at(0, 0, far) @ at(0, part.y * size, 0, size)
            depth = math.cos(math.radians(way))
            shade = 1.0 if depth > 0 else 0.62
            (front if depth > 0 else behind).append(Body(part.mesh, pose, (s.skin, darker(s.color, shade)), (s.skin, darker(s.color2, shade)), solid=here))
    done = _faces(p, behind, s)
    if n.person is not None:
        done = masked(done, p, n.person)
    return _faces(done, front, s)


@effect("words_3d", "Words fly past", "space", "One line after the other flies out of the picture", long=4.0, text=("THIS\nIS\nYOUR STORY", "Your lines"), font=FONT, skin=SKIN("plastic"), color=("#FFFFFF", "Front"), color2=("#3D5BFF", "Sides"), size=(0.6, "Size"), amount=(0.3, "Thickness"), angle=(0.0, "Turned"), strength=(0.5, "Shadow"), only={"color": COLORED, "color2": COLORED}, words="kinetic typography tunnel lyrics fast text motion graphics")
def words_3d(p, s, n):
    lines = rows_in(s.text)[:40]
    if not lines:
        return p
    each = n.length / len(lines)
    bodies = []
    for number, line in enumerate(lines):
        t = (n.at + 1 / 60 - number * each) / each
        if not -0.02 <= t <= 1.3:
            continue
        parts = _written(line, s.font, between(0.04, 0.7, s.amount))
        come, go = out(t / 0.35), clamp((t - 0.72) / 0.55)
        z = -7 * (1 - come) + 0.25 * clamp(t) + 2.1 * go**2.2
        size = _fitting(parts, p, between(0.15, 0.95, s.size)) if parts else 1
        way = -1 if number % 2 else 1
        whole = at(0, 0, z) @ turned(6 * way * (1 - come), 24 * way * (1 - come) - 10 * way * go, s.angle) @ at(size=size)
        bodies += [Body(q.mesh, whole @ at(q.x, q.y), (s.skin, s.color), (s.skin, s.color2), solid=clamp(come * 2) * clamp((1 - go) * 2.2)) for q in parts]
    return _faces(p, bodies, s)


@effect("count_3d", "3D countdown", "space", "Big numbers turn over until zero, or until your last word", long=4.0, text=("3\n2\n1\nGO!", "One in every line"), font=FONT, skin=SKIN("gold"), color=("#FF3B30", "Front"), color2=("#7A0F0A", "Sides"), size=(0.7, "Size"), amount=(0.5, "Thickness"), strength=(0.55, "Shadow"), x=(0.5, "Left, right"), y=(0.5, "Up, down"), only={"color": COLORED, "color2": COLORED}, words="3 2 1 numbers timer start race")
def count_3d(p, s, n):
    lines = rows_in(s.text)[:40]
    if not lines:
        return p
    each = n.length / len(lines)
    number = min(len(lines) - 1, int(n.at / each + 1e-6))
    t = clamp((n.at - number * each + 1 / 60) / each)
    parts = _written(lines[number], s.font, between(0.05, 0.8, s.amount))
    if not parts:
        return p
    come, go = spring(clamp(t / 0.6)), both((t - 0.8) / 0.2)
    size = _fitting(parts, p, between(0.2, 1.0, s.size)) * (0.4 + 0.6 * come) * (1 - 0.8 * go)
    x, y = spot(p, s.x, s.y)
    whole = at(x, y) @ turned(-8, -110 * (1 - out(t / 0.4)) + 110 * go - 8 * (1 - t), 0) @ at(size=size)
    solid = clamp(t * 12) * (1 - go)
    return _faces(p, [Body(q.mesh, whole @ at(q.x, q.y), (s.skin, s.color), (s.skin, s.color2), solid=solid) for q in parts], s)


# Things


@effect("shape_3d", "3D shape", "space", "A star, a heart, an arrow or another shape that turns", long=3.5, shape=("star", "Shape", SHAPES), skin=SKIN("metal"), way=("grow", "How it comes and goes", THINGS), color=("#FFC52E", "Front"), color2=("#C77800", "Sides"), size=(0.45, "Size"), turn_x=(10.0, "Tilt back"), turn_y=(0.0, "Turn around"), angle=(0.0, "Turned"), speed=(0.45, "Turns"), strength=(0.55, "Shadow"), x=(0.5, "Left, right"), y=(0.45, "Up, down"), only={"color": COLORED, "color2": COLORED}, words="icon object cube ball ring diamond gem coin bolt check play bubble")
def shape_3d(p, s, n):
    (x, y), move = spot(p, s.x, s.y), _move(s.way, n)
    turn = math.degrees(n.at * pace(0.3, 7, s.speed)) if s.speed else 0.0
    pose = at(x, y) @ move.pose @ _turned(s.turn_x, s.turn_y + turn, s.angle) @ at(size=between(0.08, 0.95, s.size))
    return _faces(p, [Body(shape(s.shape), pose, (s.skin, s.color), (s.skin, s.color2), solid=move.solid)], s)


FLOAT = {"float": "Float in place", "rise": "Rise up", "fall": "Fall down", "come": "Fly towards us", "ring": "Turn in a ring"}


@effect("shapes_3d", "Many 3D shapes", "space", "Shapes float, rise, fall or fly around the picture", long=4.0, fades=(0.4, 0.4), shape=("mixed", "Shape", {"mixed": "All kinds of shapes"} | SHAPES), skin=SKIN("plastic"), way=("float", "How they move", FLOAT), color=("#FF4D6D", "First color"), color2=("#3D7BFF", "Second color"), color3=("#FFD02E", "Third color"), amount=(0.4, "How many"), size=(0.4, "Size"), speed=(0.4, "Speed"), strength=(0.4, "Shadow"), only={"color": COLORED, "color2": COLORED, "color3": COLORED}, words="hearts stars likes balls background party abstract objects falling")
def shapes_3d(p, s, n):
    many, side = round(between(3, 24, s.amount)), unit(p)
    wide, high = p.shape[1] / side, p.shape[0] / side
    names, turn = list(SHAPES), dice(s.seed, 0, 9)
    rate, bodies = pace(0.05, 0.9, s.speed) if s.speed else 0.0, []
    for k in range(many):
        u, v, w, phase, a, b, size, which = turn.random(8)
        x, y, z, solid = (((k + u) / many) - 0.5) * wide * 1.05, (v - 0.5) * high * 1.05, -1.2 * w + 0.35, 1.0
        go = n.at * rate * (0.7 + 0.6 * phase)
        if s.way in ("rise", "fall"):
            y = ((v + go) % 1 - 0.5) * (high + 0.7) * (1 if s.way == "rise" else -1)
            x += 0.05 * math.sin(n.at * 1.3 + phase * 6)
        elif s.way == "come":
            t = (w + go * 0.8) % 1
            z, solid = -7 + 8.6 * t, clamp(t * 4) * clamp((1 - t) * 6)
            x, y = (u - 0.5) * wide * 1.5, (v - 0.5) * high * 1.5
            if math.hypot(x, y) < 0.25:  # not into our face
                x += 0.4 if x >= 0 else -0.4
        elif s.way == "ring":
            way = 2 * math.pi * k / many + go * 4
            x, y, z = math.cos(way) * 0.62 * max(1.0, wide * 0.62), 0.09 * math.sin(way * 2) + 0.16 * math.sin(way), math.sin(way) * -0.62
        else:
            x += 0.04 * math.sin(n.at * rate * 4 + phase * 6)
            y += 0.06 * math.sin(n.at * rate * 5 + phase * 9)
        color = (s.color, s.color2, s.color3)[k % 3]
        name = names[int(which * len(names))] if s.shape == "mixed" else s.shape
        spin = n.at * (0.4 + phase) * pace(0.4, 3.5, s.speed) if s.speed else 0.0
        pose = at(x, y, z) @ turned(a * 60 - 30 + math.degrees(spin) * 0.4, b * 360 + math.degrees(spin), u * 40 - 20) @ at(size=between(0.05, 0.42, s.size) * (0.65 + 0.7 * size))
        bodies.append(Body(shape(name, True), pose, (s.skin, color), (s.skin, darker(color, 0.62)), solid=solid))
    return _faces(p, bodies, s)


@effect("pointer_3d", "3D arrow", "space", "An arrow jumps at a place, so everybody looks there", long=2.5, x=(0.5, "Left, right"), y=(0.55, "Up, down"), angle=(0.0, "From where"), size=(0.35, "Size"), speed=(0.5, "Speed"), skin=SKIN("plastic"), color=("#FF3B30", "Front"), color2=("#8E130C", "Sides"), strength=(0.6, "Shadow"), only={"color": COLORED, "color2": COLORED}, words="point show here look call out click")
def pointer_3d(p, s, n):
    here, size = out(coming(n)) * both(staying(n)), between(0.1, 0.6, s.size)
    jump = abs(math.sin(n.at * pace(2, 11, s.speed))) * 0.28 * size if s.speed else 0.0
    (x, y), way = spot(p, s.x, s.y), math.radians(s.angle)
    far = size * 0.56 + jump + (1 - here) * 0.5
    pose = at(x + math.sin(way) * far, y + math.cos(way) * far, 0.1) @ turned(-14, 0, 0) @ turned(0, 0, s.angle + 90) @ turned(18 * math.sin(n.at * 2.2), 0) @ at(size=size)
    return _faces(p, [Body(shape("arrow"), pose, (s.skin, s.color), (s.skin, s.color2), solid=clamp(here * 3))], s)


@effect("coin_3d", "Spinning coin", "space", "A coin with your sign on both sides", long=3.0, text=("$", "Sign on the coin"), font=("Segoe UI", "Font"), skin=SKIN("gold"), way=("fall", "How it comes and goes", THINGS), color=("#D9A520", "Coin"), color2=("#FFE28A", "Sign"), size=(0.45, "Size"), turn_x=(8.0, "Tilt back"), speed=(0.5, "Turns"), strength=(0.55, "Shadow"), x=(0.5, "Left, right"), y=(0.45, "Up, down"), only={"color": COLORED, "color2": COLORED}, words="money cash euro dollar peso bitcoin gold flip")
def coin_3d(p, s, n):
    (x, y), move = spot(p, s.x, s.y), _move(s.way, n)
    turn = math.degrees(n.at * pace(0.8, 13, s.speed)) if s.speed else -22.0
    whole = at(x, y) @ move.pose @ _turned(s.turn_x, turn) @ at(size=between(0.1, 0.9, s.size))
    bodies = [Body(shape("coin"), whole, (s.skin, s.color), solid=move.solid)]
    if parts := _written(s.text.replace("\n", " ")[:6], s.font, 0.08):
        wide, high = spread(parts)
        by = min(0.6 / wide, 0.5 / high)
        for back_side in (0, 180):
            pose = whole @ turned(0, back_side) @ at(0, 0, 0.032) @ at(size=by)
            bodies += [Body(q.mesh, pose @ at(q.x, q.y), (s.skin, s.color2), solid=move.solid) for q in parts]
    return _faces(p, bodies, s)


# Files of the user


@lru_cache(maxsize=12)
def _outline(there: bytes, high: int, wide: int, deep: float) -> Mesh:
    return from_picture(np.frombuffer(there, np.uint8).reshape(high, wide), deep, 0.006)


@lru_cache(maxsize=24)
def _card(wide: float, high: float, deep: float, corner: float) -> Mesh:
    return thick([box_line(wide, high, corner)], deep, min(0.012, deep / 3), places=(-wide / 2, -high / 2, wide, high))


def _thing_of(film, deep: float, words: str) -> tuple[Mesh, np.ndarray]:
    """A picture made thick: along its outline when something around it is left out, or else as a card."""
    picture = film if isinstance(film, np.ndarray) else stand_in(words, True)
    high, wide = picture.shape[:2]
    by = 320 / max(high, wide)
    there = cv2.resize(picture[..., 3], (max(2, round(wide * by)), max(2, round(high * by))), interpolation=cv2.INTER_AREA)
    if (there < 128).mean() > 0.015:
        mesh = _outline(there.tobytes(), *there.shape, deep)
        if len(mesh.points):
            return mesh, picture[..., :3]
    most = max(high, wide)
    return _card(round(wide / most, 3), round(high / most, 3), deep, 0.05), picture[..., :3]


@effect("logo_3d", "3D logo", "space", "Your logo or picture gets thick, with light on its sides", long=3.5, media_id=("", "Your logo"), skin=SKIN("metal"), way=("turn", "How it comes and goes", THINGS), color=("#C9CED8", "Sides"), size=(0.55, "Size"), amount=(0.4, "Thickness"), turn_x=(-6.0, "Tilt back"), turn_y=(0.0, "Turn around"), speed=(0.45, "Swings"), strength=(0.55, "Shadow"), x=(0.5, "Left, right"), y=(0.48, "Up, down"), only={"color": COLORED}, words="brand reveal intro picture extrude png sticker")
def logo_3d(p, s, n):
    mesh, picture = _thing_of(n.film, round(between(0.03, 0.4, s.amount), 2), "LOGO")
    (x, y), (a, b), move = spot(p, s.x, s.y), _swing(s, n, 26), _move(s.way, n)
    pose = at(x, y) @ move.pose @ _turned(s.turn_x + a, s.turn_y + b) @ at(size=between(0.1, 1.15, s.size))
    return _faces(p, [Body(mesh, pose, ("plastic", "#F2F2F2"), (s.skin, s.color), picture, move.solid)], s)


def _toy() -> Mesh:
    return shape("cube")


@effect("model_3d", "3D model", "space", "Your own 3D file turns in the video: GLB, OBJ, STL or PLY", long=4.0, media_id=("", "Your 3D model"), skin=("own", "Made of", {"own": "Its own colors"} | MATERIALS), way=("grow", "How it comes and goes", THINGS), color=("#8FB4FF", "Color"), size=(0.45, "Size"), turn_x=(-12.0, "Tilt back"), turn_y=(25.0, "Turn around"), angle=(0.0, "Turned"), speed=(0.3, "Turns"), strength=(0.55, "Shadow"), x=(0.5, "Left, right"), y=(0.5, "Up, down"), only={"color": COLORED}, words="object glb gltf obj stl ply blender import")
def model_3d(p, s, n):
    mesh = n.film if isinstance(n.film, Mesh) else _toy()
    turn = math.degrees(n.at * pace(0.2, 6, s.speed)) if s.speed else 0.0
    return with_model(p, mesh, s, _move(s.way, n), turn)


def with_model(p: np.ndarray, mesh: Mesh, s, move, turn: float = 0.0) -> np.ndarray:
    x, y = spot(p, s.x, s.y)
    by = min(1.0, 1.25 / max(1e-6, float(np.linalg.norm(mesh.size))))  # a cube needs more room when it turns
    pose = at(x, y) @ move.pose @ turned(s.turn_x) @ turned(0, s.turn_y + turn) @ turned(0, 0, s.angle) @ at(size=between(0.1, 1.5, s.size) * by)
    own = s.skin == "own" and (mesh.colors is not None or mesh.texture is not None)
    if not own:  # its own colors are not used
        mesh = Mesh(mesh.points, mesh.faces, mesh.normals, mesh.parts)
    skin = ("plastic", "#F4F4F4" if own else "#AEB6C6") if s.skin == "own" else (s.skin, s.color)
    return _faces(p, [Body(mesh, pose, skin, picture=mesh.texture, solid=move.solid)], s)


# The video on things


def _ground(p: np.ndarray, s, n: Now) -> np.ndarray:
    """What is behind them, as a new picture."""
    if s.shape == "video":
        return p.copy()
    if s.shape == "color":
        high, wide = p.shape[:2]
        top, low = np.float32(bgr(s.color2)), np.float32(bgr(darker(s.color2, 0.28)))
        rows = np.round(top + (low - top) * np.linspace(0, 1, high, dtype=np.float32)[:, None]).astype(np.uint8)
        return np.repeat(rows[:, None], wide, axis=1)
    return cv2.convertScaleAbs(soft(p, 0.05 * unit(p)), alpha=0.5)


GROUND_KNOB = lambda normal: (normal, "Behind it", GROUND)  # noqa: E731
GROUND_COLOR = {"color2": ("shape", ("color",))}


def _light(pose: np.ndarray) -> float:
    """How bright a flat thing is: straight at us, it is as bright as the video."""
    look = pose[:3, :3] @ (0, 0, 1)
    look = look / np.linalg.norm(look)
    return float(np.clip(0.42 + 0.58 * abs(look[2]) + 0.14 * look[1] - 0.10 * look[0], 0.25, 1.15))


def _shadow_of(out_: np.ndarray, spots: np.ndarray, much: float) -> None:
    """A soft shadow below a flat thing."""
    if much <= 0:
        return
    high, wide = out_.shape[:2]
    side = min(high, wide)
    small = cv2.fillConvexPoly(np.zeros((max(2, high // 8), max(2, wide // 8)), np.uint8), np.round((spots + (0, side * 0.045)) / 8).astype(np.int32), 255)
    dark = cv2.resize(cv2.GaussianBlur(small, (0, 0), max(0.6, side * 0.035 / 8)), (wide, high), interpolation=cv2.INTER_LINEAR)
    out_[:] = masked(out_, np.zeros_like(out_), cv2.convertScaleAbs(dark, alpha=much))


def _middle(p: np.ndarray, ratio: float) -> np.ndarray:
    """The middle of the video in another shape (its width by its height)."""
    high, wide = p.shape[:2]
    w, h = (wide, round(wide / ratio)) if wide / high < ratio else (round(high * ratio), high)
    return p[(high - h) // 2 : (high - h) // 2 + h, (wide - w) // 2 : (wide - w) // 2 + w]


@effect("cube_3d", "Video on a cube", "space", "The video plays on all sides of a turning cube", long=3.0, size=(0.55, "Size"), speed=(0.45, "Turns"), turn_x=(-20.0, "Tilt back"), turn_y=(0.0, "Turn around"), amount=(0.4, "Shadow"), shape=GROUND_KNOB("blur"), color2=("#2A2F6B", "Color behind it"), way=("grow", "How it comes and goes", THINGS), only=GROUND_COLOR, words="box dice rotate screens")
def cube_3d(p, s, n):
    done, face, move = _ground(p, s, n), _middle(p, 1.0), _move(s.way, n)
    size = between(0.2, 0.95, s.size)
    turn = math.degrees(n.at * pace(0.3, 6, s.speed)) if s.speed else 0.0
    whole = move.pose @ turned(s.turn_x) @ turned(0, s.turn_y - 30 + turn) @ at(size=size)
    sides = [whole @ turned(0, k * 90) @ at(0, 0, 0.5) for k in range(4)] + [whole @ turned(k) @ at(0, 0, 0.5) for k in (90, -90)]
    front = [pose for pose in sides if facing(pose) > 0]
    if s.amount and front:
        spots = np.concatenate([seen(placed(np.array([(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)]), pose), *p.shape[:2]) for pose in front])
        _shadow_of(done, cv2.convexHull(np.float32(spots))[:, 0], 0.8 * s.amount * move.solid)
    for pose in front:
        laid_on(done, face, 1.0, 1.0, pose, _light(pose), solid=move.solid)
    return done


@lru_cache(maxsize=1)
def _globe() -> Mesh:
    """A ball with a place on a picture for every point. The picture goes around it once."""
    mesh, steps = ball(64), 64
    rows = len(mesh.points) // (steps + 1)
    x = np.tile(np.linspace(0, 1, steps + 1), rows)
    y = 0.5 - np.arcsin(np.clip(mesh.points[:, 1] * 2, -1, 1)) / math.pi * 0.98
    return made(mesh.points, mesh.faces, mesh.normals, 0, np.column_stack([x, y]))


@effect("ball_3d", "Video on a ball", "space", "The video goes around a turning ball", long=3.0, size=(0.6, "Size"), speed=(0.4, "Turns"), turn_x=(8.0, "Tilt back"), turn_y=(0.0, "Turn around"), strength=(0.5, "Shadow"), shape=GROUND_KNOB("blur"), color2=("#2A2F6B", "Color behind it"), way=("grow", "How it comes and goes", THINGS), only=GROUND_COLOR, words="planet globe sphere world earth")
def ball_3d(p, s, n):
    move, turn = _move(s.way, n), math.degrees(n.at * pace(0.2, 4, s.speed)) if s.speed else 0.0
    small = cv2.resize(p, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA) if unit(p) > 500 else p
    around = cv2.hconcat([small, cv2.flip(small, 1)])  # so its ends fit together
    pose = move.pose @ turned(s.turn_x) @ turned(0, s.turn_y - 90 + turn) @ at(size=between(0.25, 1.1, s.size))
    return over(_ground(p, s, n), [Body(_globe(), pose, ("plastic", "#EDEDED"), picture=around, solid=move.solid)], shadow=0.7 * s.strength)


def _floor(done: np.ndarray, picture: np.ndarray, wide: float, high: float, pose: np.ndarray, much: float, outline: np.ndarray | None, light: float) -> None:
    """The mirror image of a flat thing on a shiny floor just below it."""
    if much <= 0:
        return
    down = placed(np.array([(0.0, -high / 2, 0.0)]), pose)[0, 1]
    mirror = np.diag([1.0, -1.0, 1.0, 1.0])
    mirror[1, 3] = 2 * down - 0.05
    fade = np.zeros(picture.shape[:2], np.uint8)
    rows = picture.shape[0]
    fade[:] = (np.linspace(-0.9, 1, rows).clip(0, 1) ** 1.5 * 255 * 0.55 * much).astype(np.uint8)[:, None]
    if outline is not None:
        spots = np.column_stack([(outline[:, 0] / wide + 0.5) * picture.shape[1], (0.5 - outline[:, 1] / high) * rows])
        fade = cv2.bitwise_and(fade, cv2.fillPoly(np.zeros_like(fade), [np.round(spots).astype(np.int32)], 255))
    laid_on(done, picture, wide, high, mirror @ pose, light * 0.8, mask=fade)


@effect("screen_3d", "Floating screen", "space", "The video becomes a screen that floats in space", long=4.0, size=(0.62, "Size"), speed=(0.4, "Swings"), turn_x=(-4.0, "Tilt back"), turn_y=(-22.0, "Turn around"), amount=(0.45, "Round corners"), strength=(0.6, "Mirror on the floor"), shape=GROUND_KNOB("color"), color=("#F4F6FB", "Edge"), color2=("#3A3F8F", "Color behind it"), way=("far", "How it comes and goes", THINGS), x=(0.5, "Left, right"), y=(0.46, "Up, down"), only=GROUND_COLOR, words="monitor tv panel mockup window card perspective tilt")
def screen_3d(p, s, n):
    done, (a, b), move = _ground(p, s, n), _swing(s, n), _move(s.way, n)
    ratio = p.shape[1] / p.shape[0]
    high = round(min(1.0, 1 / ratio), 3)
    wide = round(high * ratio, 3)
    corner = round(between(0.0, 0.12, s.amount), 3) * min(wide, high)
    (x, y), size = spot(p, s.x, s.y), between(0.3, 1.1, s.size)
    pose = at(x, y) @ move.pose @ _turned(s.turn_x + a, s.turn_y + b) @ at(size=size)
    line = box_line(wide, high, corner) if corner else None
    light = _light(pose)
    _floor(done, p, wide, high, pose, s.strength * move.solid, line, light)
    done = over(done, [Body(_card(wide + 0.03, high + 0.03, 0.045, corner + 0.015 if corner else 0.0), pose @ at(0, 0, -0.024), ("plastic", s.color), solid=move.solid)], shadow=0.45)
    if facing(pose) > 0:
        laid_on(done, p, wide, high, pose, light, line, move.solid)
    return done


@effect("phone_3d", "Video in a phone", "space", "The video plays in a phone that turns", long=4.0, size=(0.6, "Size"), speed=(0.4, "Swings"), turn_x=(-6.0, "Tilt back"), turn_y=(-24.0, "Turn around"), angle=(0.0, "Turned"), strength=(0.5, "Mirror on the floor"), shape=GROUND_KNOB("color"), color=("#20232B", "Phone"), color2=("#5B49D6", "Color behind it"), way=("rise", "How it comes and goes", THINGS), x=(0.5, "Left, right"), y=(0.48, "Up, down"), only=GROUND_COLOR, words="mobile smartphone app mockup device screen reel vertical")
def phone_3d(p, s, n):
    done, (a, b), move = _ground(p, s, n), _swing(s, n), _move(s.way, n)
    wide, high = 0.46, 0.96
    (x, y), size = spot(p, s.x, s.y), between(0.35, 1.15, s.size) * min(1.5, p.shape[0] / unit(p))
    pose = at(x, y) @ move.pose @ _turned(s.turn_x + a, s.turn_y + b, s.angle) @ at(size=size)
    face, light = _middle(p, (wide - 0.035) / (high - 0.035)), 0.25 + 0.75 * _light(pose)
    line = box_line(wide - 0.035, high - 0.035, 0.05)
    _floor(done, face, wide, high, pose, s.strength * move.solid, box_line(wide, high, 0.065), light)
    done = over(done, [Body(_card(wide, high, 0.05, 0.065), pose @ at(0, 0, -0.026), ("plastic", s.color), solid=move.solid)], shadow=0.5)
    if facing(pose) > 0 and move.solid > 0.5:
        laid_on(done, face, wide - 0.035, high - 0.035, pose, light, line, move.solid)
        camera = box_line(0.1, 0.026, 0.0129) + (0, high / 2 - 0.05)
        hole = seen(placed(np.column_stack([camera, np.zeros(len(camera))]), pose), *p.shape[:2])
        cv2.fillPoly(done, [np.round(hole * 16).astype(np.int32)], (12, 10, 10), cv2.LINE_AA, 4)
    return done


@effect("wall_3d", "Wall of screens", "space", "Many small screens in a wall that moves like a wave", long=4.0, fades=(0.3, 0.3), amount=(0.4, "How many"), size=(0.5, "How close"), speed=(0.45, "Speed"), turn_x=(12.0, "Tilt back"), turn_y=(-28.0, "Turn around"), strength=(0.5, "Wave"), shape=GROUND_KNOB("color"), color2=("#1B1D3A", "Color behind it"), only=GROUND_COLOR, words="video wall monitors grid tv many copies")
def wall_3d(p, s, n):
    done, ratio = _ground(p, s, n), p.shape[1] / p.shape[0]
    across = round(between(3, 8, s.amount))
    down = across + 1
    wide = 1.9 / across * max(1.0, ratio) * 0.8
    high = wide / ratio
    small = cv2.resize(p, None, fx=(f := min(1.0, 2.2 / across)), fy=f, interpolation=cv2.INTER_AREA)
    a, b = _swing(s, n, 8)
    whole = at(0, 0, between(-1.5, 0.7, s.size)) @ _turned(s.turn_x + a, s.turn_y + b)
    rate, tiles = pace(0.6, 6, s.speed) if s.speed else 0.0, []
    for row in range(-(down // 2), down // 2 + 1):
        for column in range(-(across // 2) - 1, across // 2 + 2):
            z = 0.3 * s.strength * math.sin(column * 0.9 + row * 0.6 - n.at * rate)
            tiles.append(whole @ at(column * wide * 1.05, row * high * 1.05, z))
    for pose in sorted(tiles, key=lambda pose: pose[2, 3]):
        if facing(pose) > 0.02:
            laid_on(done, small, wide, high, pose, _light(pose) * float(np.clip(1.0 + pose[2, 3] * 0.35, 0.35, 1.1)))
    return done


@effect("carousel_3d", "Ring of screens", "space", "Screens turn around like a carousel", long=4.0, fades=(0.3, 0.3), amount=(0.4, "How many"), size=(0.5, "Size"), speed=(0.4, "Turns"), turn_x=(-10.0, "Tilt back"), turn_y=(0.0, "Turn around"), strength=(0.5, "Mirror on the floor"), shape=GROUND_KNOB("color"), color2=("#26305E", "Color behind it"), only=GROUND_COLOR, words="carousel gallery rotate many merry go round")
def carousel_3d(p, s, n):
    done, ratio, many = _ground(p, s, n), p.shape[1] / p.shape[0], round(between(4, 10, s.amount))
    high = between(0.22, 0.75, s.size) * min(1.6, 1.25 / ratio)
    wide = high * ratio
    far = max(wide * 0.62, wide * 1.12 * many / (2 * math.pi))
    small = cv2.resize(p, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA)
    turn = math.degrees(n.at * pace(0.15, 3, s.speed)) if s.speed else 0.0
    whole = at(0, 0.05, -far * 0.85) @ turned(s.turn_x)
    tiles = [whole @ turned(0, s.turn_y + turn + 360 * k / many) @ at(0, 0, far) for k in range(many)]
    line = box_line(wide, high, high * 0.07)
    for pose in sorted(tiles, key=lambda pose: pose[2, 3]):
        light = float(np.clip(1.0 + (pose[2, 3]) * 0.33, 0.3, 1.0))
        if facing(pose) < 0:  # from behind
            light *= 0.45
        _floor(done, small, wide, high, pose, 0.8 * s.strength, line, light)
        laid_on(done, small, wide, high, pose, light, line)
    return done


@effect("room_3d", "Room of screens", "space", "A room with the video on all its walls", long=4.0, size=(0.5, "How deep"), speed=(0.45, "Looks around"), turn_y=(0.0, "Turn around"), amount=(0.55, "Dark at the end"), words="corridor hall tunnel walls gallery inside box")
def room_3d(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    w, h, deep = 1.25 * wide / side, 1.25 * high / side, between(1.5, 6.5, s.size)
    a, b = _swing(s, n, 13)
    done = np.zeros_like(p)
    small = cv2.resize(p, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA)
    near = FAR - 0.35
    whole = at(0, 0, FAR) @ turned(a * 0.6, b + s.turn_y) @ at(0, 0, -FAR)
    middle = near - deep / 2
    dark = 1 - 0.75 * s.amount
    walls = [
        (small, deep, h, at(-w / 2, 0, middle) @ turned(0, 90), 0.5 + 0.5 * dark),
        (small, deep, h, at(w / 2, 0, middle) @ turned(0, -90), 0.5 + 0.5 * dark),
        (small, w, deep, at(0, h / 2, middle) @ turned(-90), 0.35 + 0.4 * dark),
        (small, w, deep, at(0, -h / 2, middle) @ turned(90), 0.4 + 0.45 * dark),
        (p, w, h, at(0, 0, near - deep), 1.0),
    ]
    for picture, across, down, pose, light in walls:
        # long walls in pieces, since what is behind the camera can't be drawn
        laid_on(done, picture, across, down, whole @ pose, light)
    return done


@effect("grid_3d", "Retro grid", "space", "A glowing floor runs towards us, with a sun behind it", long=4.0, fades=(0.4, 0.4), where="behind", color=("#FF3DCB", "Lines"), color2=("#FFB13D", "Sun"), color3=("#1A0B3B", "Sky"), speed=(0.45, "Speed"), size=(0.5, "Size of the sun"), y=(0.6, "Horizon"), amount=(0.5, "Glow"), strength=(1.0, "How solid"), words="synthwave 80s outrun vaporwave neon floor tron sunset")
def grid_3d(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    line_y, sky, floor = high * between(0.25, 0.85, s.y), np.float32(bgr(s.color3)), np.float32(bgr(darker(s.color3, 0.35)))
    rows = np.arange(high, dtype=np.float32)[:, None]
    glow = np.exp(-np.abs(rows - line_y) / (0.16 * side)) * 0.55
    ground = np.where(rows < line_y, 1.0, 0.0) * sky + np.where(rows < line_y, 0.0, 1.0) * floor + glow * np.float32(bgr(s.color))
    done = np.repeat(np.clip(ground, 0, 255).astype(np.uint8)[:, None], wide, axis=1)
    # the sun, with stripes that get wider
    far, middle = between(0.08, 0.42, s.size) * side, (wide / 2, line_y - between(0.08, 0.42, s.size) * side * 0.45)
    a, b, c, d = max(0, int(middle[1] - far) - 1), int(min(high, line_y)), max(0, int(middle[0] - far) - 1), min(wide, int(middle[0] + far) + 2)
    if b > a:
        y, x = np.mgrid[a:b, c:d].astype(np.float32)
        there = np.clip(far - np.hypot(x - middle[0], y - middle[1]) + 0.5, 0, 1)
        share = (y - middle[1] + far) / (2 * far)
        stripe = np.clip((np.abs(((share * 9 - n.at * 0.25) % 1) - 0.5) - np.clip((share - 0.42) * 0.62, 0, 0.46)) * far * 0.22 + 0.5, 0, 1)
        colors = np.float32(bgr(s.color2)) * (1 - share[..., None]) + np.float32(bgr(s.color)) * share[..., None]
        light = there * np.where(share > 0.42, stripe, 1.0)
        done[a:b, c:d] = masked(done[a:b, c:d], np.clip(colors, 0, 255).astype(np.uint8), (light * 255).astype(np.uint8))
    lines, thick_ = np.zeros((high, wide), np.uint8), max(1, round(side * 0.0035))
    drop = max(1.0, high - line_y)
    move = (n.at * pace(0.4, 6, s.speed)) % 1 if s.speed else 0.0
    for k in range(1, 26):
        y = line_y + drop * 1.15 / (k - move)
        if line_y < y < high + 4:
            cv2.line(lines, (0, round(y * 16)), (wide * 16, round(y * 16)), int(255 * min(1.0, 5 / (k - move))), max(1, round(thick_ * min(1.6, 3 / (k - move)))), cv2.LINE_AA, 4)
    for k in range(-22, 23):
        x = wide / 2 + k * side * 0.05
        cv2.line(lines, (round(x * 16), round(line_y * 16)), (round((wide / 2 + k * side * 0.52) * 16), round((line_y + drop) * 16)), 230, thick_, cv2.LINE_AA, 4)
    lines[: max(0, int(line_y))] = 0
    colors = cv2.merge([cv2.convertScaleAbs(lines, alpha=v / 255) for v in bgr(s.color)])
    done = cv2.add(done, colors)
    if s.amount:
        done = screen(done, cv2.convertScaleAbs(soft(colors, side * 0.014), alpha=1.7 * s.amount))
    return masked(p, done, np.full((high, wide), round(255 * s.strength), np.uint8)) if s.strength < 1 else done


@effect("stars_3d", "Flight through stars", "space", "Stars and dust come towards us from far away", long=4.0, fades=(0.4, 0.4), amount=(0.5, "How many"), speed=(0.45, "Speed"), size=(0.4, "Size"), color=("#FFFFFF", "Color"), color2=("#6FA8FF", "Second color"), strength=(0.9, "Strength"), words="space warp hyperspace galaxy particles dust fly")
def stars_3d(p, s, n):
    high, wide = p.shape[:2]
    side, many, turn = min(high, wide), round(between(40, 700, s.amount)), dice(s.seed, 0, 3)
    x, y, z, big = turn.uniform(-2.6, 2.6, many), turn.uniform(-2.6, 2.6, many), turn.uniform(0, 1, many), turn.uniform(0.4, 1.0, many)
    rate, deep = pace(0.06, 1.6, s.speed) if s.speed else 0.0, 9.0
    light = np.zeros((high, wide, 3), np.uint8)
    tones = [np.float32(bgr(c)) for c in (s.color, s.color2)]
    now, before = ((z + (n.at - ago) * rate) % 1 for ago in (0.0, 1 / 40))
    for k in range(many):
        far, far_before = deep * (1 - now[k]) + 0.15, deep * (1 - before[k]) + 0.15
        if far_before < far:  # it just started again
            far_before = far
        a, b = ((wide / 2 + x[k] / f * side * 0.9, high / 2 + y[k] / f * side * 0.9) for f in (far, far_before))
        if not (-30 < a[0] < wide + 30 and -30 < a[1] < high + 30):
            continue
        r = between(0.002, 0.012, s.size) * side * big[k] * min(4.0, 2.2 / far)
        tone = tones[k % 2] * min(1.0, 0.15 + 1.1 * now[k])
        cv2.line(light, (round(a[0] * 8), round(a[1] * 8)), (round(b[0] * 8), round(b[1] * 8)), tuple(float(v) for v in tone), max(1, round(2 * r)), cv2.LINE_AA, 3)
    glow = cv2.convertScaleAbs(soft(light, side * 0.008), alpha=1.2)
    return screen(p, cv2.convertScaleAbs(cv2.add(light, glow), alpha=s.strength))


# Numbers


@effect("bars_3d", "3D bar chart", "space", "Bars grow up from your numbers, one line for each", long=4.5, text=("2022 18\n2023 34\n2024 61\n2025 92", "A name and a number in a line"), font=("Segoe UI", "Font"), skin=SKIN("plastic"), color=("#3D7BFF", "Bars"), color2=("#FFC52E", "The highest one"), color3=("#FFFFFF", "Text"), size=(0.6, "Size"), turn_x=(-14.0, "Tilt back"), turn_y=(-24.0, "Turn around"), speed=(0.3, "Swings"), strength=(0.55, "Shadow"), x=(0.5, "Left, right"), y=(0.55, "Up, down"), only={"color": COLORED, "color2": COLORED}, words="graph statistics data numbers diagram growth chart infographic")
def bars_3d(p, s, n):
    rows = [a for row in rows_in(s.text)[:12] if (a := amount_in(row))]
    if not rows:
        return p
    most, side = max(1e-9, max(abs(r.value) for r in rows)), unit(p)
    top = max(range(len(rows)), key=lambda k: rows[k].value)
    size = between(0.4, 1.15, s.size)
    step = min(0.27, 1.1 / len(rows))
    bar = _bar()
    a, b = _swing(s, n, 9)
    x, y = spot(p, s.x, s.y)
    whole = at(x, y - 0.3 * size) @ _turned(s.turn_x + a, s.turn_y + b) @ at(size=size)
    bodies, notes, gone = [], [], both(staying(n))
    for k, row in enumerate(rows):
        t = min(spring(coming(n, k / max(1, len(rows) - 1), 0.9, 0.8)), gone)
        tall = max(0.012, 0.72 * abs(row.value) / most * max(0.0, t))
        left = (k - (len(rows) - 1) / 2) * step
        grow = np.diag([step * 0.68, tall, step * 0.68, 1.0])
        color = s.color2 if k == top else s.color
        bodies.append(Body(bar, whole @ at(left, 0, 0) @ grow @ at(0, 0.5, 0), (s.skin, color), (s.skin, darker(color, 0.8))))
        high_spot, low_spot = seen(placed(np.array([(left, tall + 0.03, 0.0), (left, -0.02, step * 0.34)]), whole), *p.shape[:2])
        share = out(coming(n, k / max(1, len(rows) - 1), 0.9, 0.8))
        notes.append((row.at(share), high_spot, True, share * gone))
        if row.name:
            notes.append((row.name, low_spot, False, share * gone))
    done = _faces(p, bodies, s)
    done = done.copy() if done is p else done
    tall = max(8.0, 0.062 * size * side * min(1.0, step / 0.22 + 0.25))
    for text, (px, py), above, there in notes:
        box = QRectF(px - 6 * tall, py - 1.3 * tall if above else py + 0.05 * tall, 12 * tall, 1.3 * tall)
        write = font(s.font or "Segoe UI", tall, True)

        def paint(q, text=text, box=box, write=write):
            q.setFont(write)
            for off, color in ((0.06 * tall, QColor(0, 0, 0, 150)), (0, QColor(s.color3))):
                q.setPen(color)
                q.drawText(box.translated(0, off), Qt.AlignmentFlag.AlignCenter, text)

        onto(done, box.x(), box.y(), box.width(), box.height() + 0.1 * tall, paint, there)
    return done


@lru_cache(maxsize=1)
def _bar() -> Mesh:
    return thick([box_line(1.0, 1.0)], 1.0, 0.03, 2)
