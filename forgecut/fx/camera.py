"""Camera moves: the picture shakes, turns, jumps and floats."""

import math

import cv2
import numpy as np

from ..render.motion import small_size, smeared
from .kinds import effect
from .tools import between, covering, dice, dragged, mix, pace, shifted, smooth, soft, streaked, times, tint, unit, view, wobble


EDGES = {"black": cv2.BORDER_CONSTANT, "mirror": cv2.BORDER_REFLECT_101, "stretch": cv2.BORDER_REPLICATE, "blur": cv2.BORDER_CONSTANT}


def placed(s, wide: int, high: int) -> np.ndarray:
    """Where every place of the picture goes: closer, turned, tilted in space, and moved."""
    turn, back, side = (math.radians(a) for a in (s.angle, s.tilt_x, s.tilt_y))
    flat = np.array([[math.cos(turn), -math.sin(turn), 0], [math.sin(turn), math.cos(turn), 0], [0, 0, 1]])
    tilted = np.array([[1, 0, 0], [0, math.cos(back), -math.sin(back)], [0, math.sin(back), math.cos(back)]])
    aside = np.array([[math.cos(side), 0, math.sin(side)], [0, 1, 0], [-math.sin(side), 0, math.cos(side)]])
    in_space = (aside @ tilted @ flat)[:, :2] @ np.diag([s.zoom, s.zoom])
    far = 1.4 * max(wide, high)  # from the eye to the picture
    eye = np.array([[far, 0], [0, far], [0, 0]])
    seen = np.zeros((3, 3))
    seen[:, :2] = np.vstack([eye[0, 0] * in_space[0], eye[1, 1] * in_space[1], -in_space[2]])
    seen[2, 2] = far
    seen[0, 2] = seen[1, 2] = 0.0
    from_middle = np.array([[1, 0, -wide / 2], [0, 1, -high / 2], [0, 0, 1.0]])
    to_place = np.array([[1, 0, wide / 2 + s.move_x * wide], [0, 1, high / 2 + s.move_y * high], [0, 0, 1.0]])
    return to_place @ seen @ from_middle


def travelled(now: np.ndarray, past: np.ndarray, wide: int, high: int) -> np.ndarray | None:
    """How far every place was away one picture earlier, like a flow."""
    size = small_size(wide, high)
    x, y = np.meshgrid((np.arange(size[0]) + 0.5) * wide / size[0], (np.arange(size[1]) + 0.5) * high / size[1])
    here = np.stack([x.ravel(), y.ravel(), np.ones(x.size)])
    try:
        before = past @ np.linalg.inv(now) @ here
    except np.linalg.LinAlgError:
        return None
    before = before[:2] / np.where(np.abs(before[2]) < 1e-6, 1e-6, before[2])
    way = np.stack([(before[0] - here[0]) * size[0] / wide, (before[1] - here[1]) * size[1] / high], axis=-1).reshape(size[1], size[0], 2)
    return np.clip(way, -size[0], size[0]).astype(np.float32)


@effect("transform", "Transform", "camera", "Move, zoom, turn and tilt the picture by hand", long=3.0, zoom=(1.0, "Z, closer"), move_x=(0.0, "X, left and right"), move_y=(0.0, "Y, up and down"), angle=(0.0, "Turn"),
        tilt_x=0.0, tilt_y=0.0, blur=(0.5, "Motion blur"), edge="black", sides=False, words="zoom position x y z scale rotate 3d perspective pan move manual keyframe")  # fmt: skip
def transform(p, s, n):
    high, wide = p.shape[:2]
    to = placed(s, wide, high)
    small = math.sqrt(abs(np.linalg.det(to[:2, :2] / to[2, 2])))
    source = p
    if small < 0.5:  # first smaller, or it gets rough
        by = max(small, 0.02) * 1.4
        source = cv2.resize(p, (max(2, round(wide * by)), max(2, round(high * by))), interpolation=cv2.INTER_AREA)
        to = to @ np.diag([wide / source.shape[1], high / source.shape[0], 1.0])
    middle = np.array([[1, 0, 0.5], [0, 1, 0.5], [0, 0, 1.0]])
    exact = np.linalg.inv(middle) @ to @ middle  # cv2 counts from the middle of the first pixel
    border = EDGES[s.edge]
    out = cv2.warpPerspective(source, exact, (wide, high), flags=cv2.INTER_CUBIC if small > 1.02 else cv2.INTER_LINEAR, borderMode=border)
    if s.edge == "blur":
        there = cv2.warpPerspective(np.full(source.shape[:2], 255, np.uint8), exact, (wide, high), flags=cv2.INTER_LINEAR)
        if int(there.min()) < 255:
            behind = cv2.convertScaleAbs(soft(p, 0.05 * unit(p)), alpha=0.7)
            out = cv2.add(out, times(behind, cv2.bitwise_not(there)))
    if n.past is not None and s.blur > 0:
        way = travelled(placed(s, wide, high), placed(n.past, wide, high), wide, high)
        out = smeared([out], way, s.blur)[0]
    return out


def _held(p: np.ndarray, zoom: float, turn: float, x: float, y: float) -> np.ndarray:
    """`x` and `y` in units. As close as it takes to see no edge."""
    side, (high, wide) = unit(p), p.shape[:2]
    x, y = x * side, y * side
    need = covering(p, turn) * (1 + 2 * max(abs(x) / wide, abs(y) / high))
    return view(p, max(zoom, need), turn, x, y)


@effect("shake", "Shake", "camera", "The camera shakes", long=0.8, strength=0.5, speed=0.6, amount=(0.4, "Turning"), words="earthquake vibrate bass hit")
def shake(p, s, n):
    rate, much = pace(2.5, 13, s.speed), s.strength
    x, y, turn = (wobble(n.at, rate, s.seed, k) for k in range(3))
    out = _held(p, 1 + 0.07 * much, turn * 5 * much * s.amount, x * 0.05 * much, y * 0.05 * much)
    return dragged(out, math.degrees(math.atan2(y, x)), 0.012 * much * unit(p)) if much > 0.45 else out


@effect("impact", "Impact", "camera", "One hard hit that calms down", long=0.8, strength=0.7, speed=0.5, color=("#FFFFFF", "Flash"), words="punch boom hit bass drop shake")
def impact(p, s, n):
    much = s.strength * math.exp(-n.at * pace(3, 9, s.speed))
    out = _held(p, 1 + 0.22 * much, 3.5 * much * wobble(n.at, 9, s.seed, 2), 0.06 * much * wobble(n.at, 11, s.seed), 0.06 * much * wobble(n.at, 11, s.seed, 1))
    out = streaked(out, 0.5, 0.5, 0.16 * much)
    return tint(out, s.color, 0.45 * s.strength * math.exp(-n.at * 26))


@effect("handheld", "Handheld", "camera", "Small moves, like filmed by hand", whole=True, long=4.0, strength=0.4, speed=0.35, words="documentary natural real camera")
def handheld(p, s, n):
    rate, much = pace(0.25, 1.6, s.speed), s.strength
    x, y, turn = (wobble(n.at, rate, s.seed, k) + 0.25 * wobble(n.at, rate * 3.4, s.seed, k + 5) for k in range(3))
    return _held(p, 1 + 0.05 * much, turn * 2.2 * much, x * 0.035 * much, y * 0.035 * much)


@effect("heartbeat", "Heartbeat", "camera", "The picture beats like a heart", long=2.5, strength=0.5, speed=0.45, words="pulse zoom beat bounce love")
def heartbeat(p, s, n):
    part = (n.at * pace(0.8, 2.8, s.speed)) % 1
    beat = sum(share * math.exp(-(((part - at) / 0.07) ** 2)) for at, share in ((0.08, 1.0), (0.32, 0.6)))
    return view(p, 1 + 0.2 * s.strength * beat)


@effect("zoom_burst", "Zoom burst", "camera", "Jumps closer with a blur, then goes back", long=0.6, strength=0.6, speed=0.5, x=0.5, y=0.5, words="zoom blur punch in beat")
def zoom_burst(p, s, n):
    much = s.strength * math.exp(-n.at * pace(3.5, 14, s.speed))
    return streaked(view(p, 1 + 0.5 * much, middle=(s.x, s.y)), s.x, s.y, 0.32 * much)


@effect("jump", "Jump zoom", "camera", "Closer in steps, again and again", long=1.8, strength=0.5, speed=0.45, amount=(0.4, "Steps"), x=0.5, y=0.45, words="zoom steps beat comedy")
def jump(p, s, n):
    many = round(between(2, 5, s.amount))
    now = n.at * pace(1.2, 7, s.speed)
    step, part = int(now) % many, now % 1
    zoom = 1 + 0.7 * s.strength * (step + 0.12 * math.exp(-part * 9)) / (many - 1)
    return view(p, zoom, middle=(s.x, s.y))


@effect("swing", "Swing", "camera", "Swings from side to side", long=2.5, strength=0.4, speed=0.4, words="pendulum rock sway dance")
def swing(p, s, n):
    return _held(p, 1, 13 * s.strength * math.sin(2 * math.pi * pace(0.25, 2.2, s.speed) * n.at), 0, 0)


@effect("bounce", "Bounce", "camera", "Hops up and down", long=2.0, strength=0.4, speed=0.45, words="jump hop dance fun")
def bounce(p, s, n):
    hop = abs(math.sin(math.pi * pace(0.8, 4, s.speed) * n.at))
    return _held(p, 1 + 0.03 * s.strength, 0, 0, (0.5 - hop) * 0.13 * s.strength)


@effect("float", "Float", "camera", "Drifts slowly, like on water", whole=True, long=4.0, strength=0.5, speed=0.35, words="drift drone calm slow")
def drift(p, s, n):
    turn = 2 * math.pi * pace(0.05, 0.4, s.speed) * n.at
    return _held(p, 1 + (0.06 + 0.04 * math.sin(turn * 0.7)) * s.strength, 1.6 * s.strength * math.sin(turn * 0.6), 0.04 * s.strength * math.sin(turn), 0.04 * s.strength * math.sin(turn * 1.4 + 1))


@effect("spin", "Spin", "camera", "Turns all the way around", long=0.9, amount=(0.0, "More turns"), angle=(0.0, "Leans at the end"), strength=(0.6, "Blur"), words="rotate 360 roll flip")
def spin(p, s, n):
    part = n.share
    turns = 1 + round(3 * s.amount)
    now = smooth(smooth(part))
    turn = -(360 * turns * now + s.angle * now)
    speed = smooth(part * 2) * smooth(2 - part * 2)
    out = view(p, 1 + 0.6 * speed, turn)
    return streaked(out, 0.5, 0.5, 0, 26 * speed * s.strength) if speed * s.strength > 0.02 else out


@effect("lean", "Tilted camera", "camera", "The horizon is not straight", long=3.0, angle=8.0, amount=(0.0, "Closer"), fades=(0.3, 0.3), mixes=False, strength=(1.0, "Strength"), words="dutch angle rotate drama")
def lean(p, s, n):
    turn = max(-60.0, min(60.0, s.angle)) * s.strength
    return view(p, covering(p, turn) * (1 + 0.8 * s.amount * s.strength), turn)


@effect("double", "Double vision", "camera", "Two copies float apart and together", long=2.5, strength=0.6, speed=0.35, size=(0.4, "Distance"), fades=(0.2, 0.2), words="drunk dizzy ghost dream")
def double(p, s, n):
    side, rate = unit(p), pace(0.2, 2, s.speed)
    far = between(0.02, 0.16, s.size) * side
    x, y = far * math.sin(2 * math.pi * rate * n.at), far * 0.5 * math.cos(2 * math.pi * rate * n.at * 0.7)
    both = cv2.addWeighted(shifted(p, x, y), 0.5, shifted(p, -x, -y), 0.5, 0)
    return mix(p, both, min(1, 1.25 * s.strength))


@effect("stutter", "Stutter", "camera", "Jumps to random places for a moment", long=0.7, strength=0.5, speed=0.5, words="glitch jumpy cut beat")
def stutter(p, s, n):
    step = int(n.at * pace(5, 18, s.speed))
    turn = dice(s.seed, step)
    if step and turn.random() < 0.3:
        return p
    zoom = 1 + turn.uniform(0.05, 0.5) * s.strength
    room = (zoom - 1) / 2
    return view(p, zoom, 0, turn.uniform(-room, room) * p.shape[1], turn.uniform(-room, room) * p.shape[0])


@effect("closer", "Slowly closer", "camera", "Comes closer until the end", long=3.0, strength=0.4, x=0.5, y=0.45, words="push in zoom drama tension")
def closer(p, s, n):
    return view(p, 1 + 0.8 * s.strength * n.share, middle=(s.x, s.y))


@effect("dizzy", "Dizzy", "camera", "Everything turns and swims", long=3.0, strength=0.5, speed=0.4, fades=(0.4, 0.4), words="drunk vertigo trippy spiral")
def dizzy(p, s, n):
    turn = 2 * math.pi * pace(0.15, 0.9, s.speed) * n.at
    out = _held(p, 1 + (0.1 + 0.08 * math.sin(turn)) * s.strength, 9 * s.strength * math.sin(turn * 0.8), 0.03 * s.strength * math.sin(turn * 1.3), 0)
    return streaked(cv2.addWeighted(out, 0.62, view(out, 1 + 0.09 * s.strength, 7 * s.strength * math.cos(turn)), 0.38, 0), 0.5, 0.5, 0.03 * s.strength, 3 * s.strength)
