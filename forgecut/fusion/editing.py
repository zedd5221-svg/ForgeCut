"""Changes the boxes of a Fusion effect. Every function makes a new `Comp`."""

from collections.abc import Iterable, Sequence

from pydantic import ValidationError

from ..plan.curves import shifted
from ..plan.schema import PORTS, Comp, Curve, EffectNode, EffectSettings, Link, Mark, Node, NodeSettings, PlainNode, new_id

WIDE, HIGH = 148, 50  # of a box in the panel
APART, UNDER = 44, 26  # the room between two of them
MAKERS = ("media", "text", "color")  # boxes that make a picture themselves


def empty() -> Comp:
    video, result = PlainNode(id="video", kind="video"), PlainNode(id="result", kind="result", left=2 * (WIDE + APART))
    return Comp(nodes=(video, result), links=(Link(source="video", target="result"),))


def _with(comp: Comp, nodes: Iterable[Node] | None = None, links: Iterable[Link] | None = None) -> Comp:
    """Checked again, as a copy isn't."""
    return Comp(nodes=tuple(comp.nodes if nodes is None else nodes), links=tuple(comp.links if links is None else links))


def one(comp: Comp, kind: str) -> str:
    return next(n.id for n in comp.nodes if n.kind == kind)


def goes_to(comp: Comp, node_id: str) -> list[Link]:
    return [l for l in comp.links if l.source == node_id]


def comes_from(comp: Comp, node_id: str, port: str = "in") -> str | None:
    return next((l.source for l in comp.links if (l.target, l.port) == (node_id, port)), None)


# Lines


def joined(comp: Comp, source: str, target: str, port: str = "in") -> Comp | None:
    """With this line. What was there before is replaced. None when that is not possible, such as a line back to an earlier box."""
    kept = [l for l in comp.links if (l.target, l.port) != (target, port) or port == "sound" and l.source != source]
    try:
        return _with(comp, links=[*kept, Link(source=source, target=target, port=port)])
    except ValidationError:
        return None


def parted(comp: Comp, line: Link) -> Comp:
    return _with(comp, links=[l for l in comp.links if l != line])


# Boxes


def made(kind: str, settings: dict | None = None) -> Node:
    """A box of `BOXES`, or an effect: "effect:glow"."""
    if kind.startswith("effect:"):
        return EffectNode(settings=EffectSettings.model_validate(_normal(kind[7:]) | (settings or {})))
    return PlainNode(kind=kind, settings=NodeSettings.model_validate(settings or {}))


def _normal(kind: str) -> dict:
    from ..fx.kinds import defaults

    return defaults(kind) | {"fade_in": 0, "fade_out": 0}  # the whole Fusion effect has those


def added(comp: Comp, node: Node, after: str = "", place: tuple[float, float] | None = None, line: Link | None = None) -> tuple[Comp, str]:
    """With a new box, connected in the way that is usually wanted, and its id.

    An effect goes into the line behind the chosen box (`after`), or into `line`. A box that makes a picture
    is laid over it by a second new box. A mask goes to the mask of the chosen box. A sound goes to the result.
    `place` is where the user dropped it: then it is connected only when that was on a line."""
    if line is not None and line.port == "sound":  # nothing goes between a sound and the result
        line = None
    if place is not None and line is None:
        node = node.model_copy(update={"left": place[0], "top": place[1]})
        return _with(comp, nodes=[*comp.nodes, node]), node.id
    result, chosen = one(comp, "result"), comp.node(after) if after else None
    if node.kind == "sound":
        there = comp.node(result)
        node = node.model_copy(update={"left": there.left, "top": _free(comp, there.left, there.top + HIGH + UNDER)})
        return _with(comp, [*comp.nodes, node], [*comp.links, Link(source=node.id, target=result, port="sound")]), node.id
    if node.kind == "mask" and chosen is not None and line is None and "mask" in PORTS[chosen.kind]:
        left = chosen.left - (WIDE + APART) / 2
        node = node.model_copy(update={"left": left, "top": _free(comp, left, chosen.top + HIGH + UNDER)})
        kept = [l for l in comp.links if (l.target, l.port) != (chosen.id, "mask")]
        return _with(comp, [*comp.nodes, node], [*kept, Link(source=node.id, target=chosen.id, port="mask")]), node.id
    if line is None:
        line = _line_behind(comp, chosen)
    if line is None:  # nothing goes to the result yet
        there = comp.node(result)
        node = node.model_copy(update={"left": there.left - WIDE - APART, "top": there.top})
        source = comes_from(comp, result) or one(comp, "video")
        links = [*comp.links, Link(source=node.id, target=result)]
        if node.kind not in MAKERS and node.kind != "mask":
            links.append(Link(source=source, target=node.id))
        return _with(comp, [*comp.nodes, node], links), node.id
    comp, place = _room(comp, line)
    kept, new = [l for l in comp.links if l != line], [node]
    if node.kind in MAKERS or node.kind == "mask":
        merge = PlainNode(kind="merge", left=place[0], top=place[1])
        node = node.model_copy(update={"left": place[0] - (WIDE + APART) / 2, "top": _free(comp, place[0] - (WIDE + APART) / 2, place[1] + HIGH + UNDER)})
        new, port = [node, merge], "over"
        if node.kind == "mask":  # then the picture itself is only seen there
            merge, port = merge.model_copy(update={"kind": "merge"}), "mask"
            kept.append(Link(source=line.source, target=merge.id, port="over"))
        kept += [Link(source=line.source, target=merge.id), Link(source=node.id, target=merge.id, port=port), line.model_copy(update={"source": merge.id})]
    else:
        new = [node.model_copy(update={"left": place[0], "top": place[1]})]
        kept += [Link(source=line.source, target=node.id), line.model_copy(update={"source": node.id})]
    return _with(comp, [*comp.nodes, *new], kept), node.id


def woven(comp: Comp, inner: Comp, after: str = "", place: tuple[float, float] | None = None, line: Link | None = None) -> tuple[Comp, str]:
    """The boxes of another Fusion effect in this one, in the same way as one box would be, and the id of the last of them."""
    names = {n.id: new_id() for n in inner.nodes if n.kind not in ("video", "result")}
    parts = [n.model_copy(update={"id": names[n.id]}) for n in inner.nodes if n.id in names]
    start, end, result = one(inner, "video"), one(inner, "result"), one(comp, "result")
    last = comes_from(inner, end)
    if not parts or last not in names:  # nothing in it changes the picture
        return comp, ""
    if line is None or line.port == "sound":
        line = None if place is not None else _line_behind(comp, comp.node(after) if after else None)
    source = comp.node(line.source if line else comes_from(comp, result) or one(comp, "video"))
    free = place is not None and line is None
    left, top = place or (source.left + WIDE + APART, source.top)
    first, high = min(n.left for n in parts), next(n.top for n in parts if n.id == names[last])
    parts = [n.model_copy(update={"left": n.left - first + left, "top": n.top - high + top}) for n in parts]
    if not free:  # what comes later makes room
        edge, more = source.left + 1, max(n.left for n in parts) - source.left
        comp = _with(comp, nodes=[n.model_copy(update={"left": n.left + more}) if n.left >= edge and n.id != source.id else n for n in comp.nodes])
    links = [l.model_copy(update={"source": names[l.source], "target": names[l.target]}) for l in inner.links if l.source in names and l.target in names]
    if not free:
        links += [Link(source=source.id, target=names[l.target], port=l.port) for l in inner.links if l.source == start and l.target in names]
    links += [Link(source=names[l.source], target=result, port="sound") for l in inner.links if l.port == "sound" and l.source in names]
    kept = [l for l in comp.links if l != line]
    if not free:
        links.append(line.model_copy(update={"source": names[last]}) if line else Link(source=names[last], target=result))
    return _with(comp, [*comp.nodes, *parts], [*kept, *links]), names[last]


def _line_behind(comp: Comp, chosen: Node | None) -> Link | None:
    """Of the chosen box, or else the one that goes to the result."""
    result = one(comp, "result")
    if chosen is not None and chosen.kind not in ("result", "sound") and (after := goes_to(comp, chosen.id)):
        return after[0]
    return next((l for l in comp.links if (l.target, l.port) == (result, "in")), None)


def _room(comp: Comp, line: Link) -> tuple[Comp, tuple[float, float]]:
    """Moves everything behind the line to the right when there is no room for one more box."""
    a, b = comp.node(line.source), comp.node(line.target)
    step, needed = WIDE + APART, a.left + 2 * (WIDE + APART)
    if b.left < needed and b.left > a.left - 1:
        behind, edge = _behind(comp, b.id), b.left
        comp = _with(comp, nodes=[n.model_copy(update={"left": n.left + needed - edge}) if n.id in behind or n.left >= edge else n for n in comp.nodes])
    return comp, (a.left + step, comp.node(line.target).top if line.port == "in" else a.top)


def _behind(comp: Comp, node_id: str) -> set[str]:
    """This box and all that it goes to."""
    found, waiting = set(), [node_id]
    while waiting:
        now = waiting.pop()
        if now not in found:
            found.add(now)
            waiting += [l.target for l in goes_to(comp, now)]
    return found


def _free(comp: Comp, left: float, top: float) -> float:
    """The first place below, where no other box is."""
    while any(abs(n.left - left) < WIDE + 8 and abs(n.top - top) < HIGH + 8 for n in comp.nodes):
        top += HIGH + UNDER
    return top


def without(comp: Comp, ids: Iterable[str]) -> Comp:
    """The lines close over the gap. The video and the result always stay."""
    for node_id in [i for i in ids if (n := comp.node(i)) and n.kind not in ("video", "result")]:
        before = comes_from(comp, node_id)
        links = []
        for line in comp.links:
            if line.target == node_id:
                continue
            if line.source != node_id:
                links.append(line)
            elif before and line.port in ("in", "over"):
                links.append(line.model_copy(update={"source": before}))
        comp = _with(comp, [n for n in comp.nodes if n.id != node_id], links)
    return comp


def moved(comp: Comp, ids: Iterable[str], right: float, down: float) -> Comp:
    ids = set(ids)
    return _with(comp, nodes=[n.model_copy(update={"left": n.left + right, "top": n.top + down}) if n.id in ids else n for n in comp.nodes])


def changed(comp: Comp, ids: Iterable[str], changes: dict) -> Comp:
    """Of the boxes themselves: `on`, `left`, `top` or `settings`."""
    ids = set(ids)
    return _with(comp, nodes=[n.model_copy(update=changes) if n.id in ids else n for n in comp.nodes])


def doubled(comp: Comp, ids: Iterable[str]) -> tuple[Comp, list[str]]:
    """Copies of the boxes, with the lines between them."""
    names = {i: new_id() for i in ids if (n := comp.node(i)) and n.kind not in ("video", "result")}
    new = [comp.node(i).model_copy(update={"id": name, "left": comp.node(i).left + 24, "top": comp.node(i).top + HIGH + UNDER}) for i, name in names.items()]
    lines = [l.model_copy(update={"source": names.get(l.source, l.source), "target": names[l.target]}) for l in comp.links if l.target in names]
    return _with(comp, [*comp.nodes, *new], [*comp.links, *lines]), list(names.values())


def tidy(comp: Comp) -> Comp:
    """All boxes in columns, from the video to the result."""
    depth: dict[str, int] = {}

    def deep(node_id: str) -> int:
        if node_id not in depth:
            depth[node_id] = 1 + max((deep(l.source) for l in comp.links if l.target == node_id and l.port != "sound"), default=-1)
        return depth[node_id]

    for n in comp.nodes:
        deep(n.id)
    result = one(comp, "result")
    depth[result] = max(depth.values())
    for n in sorted(comp.nodes, key=lambda n: -depth[n.id]):  # boxes that make something stand right before the one that needs it
        targets = [depth[l.target] for l in goes_to(comp, n.id) if l.port != "sound"]
        if n.kind != "video" and targets and not any(l.target == n.id for l in comp.links):
            depth[n.id] = min(targets) - 1
        elif n.kind == "sound":
            depth[n.id] = depth[result]
    main, now = {result}, comes_from(comp, result)  # the line from the result back to the start stays straight
    while now:
        main.add(now)
        now = comes_from(comp, now)
    filled: dict[int, int] = {}
    places = {}
    for n in sorted(comp.nodes, key=lambda n: (n.id not in main, n.top)):
        column = depth[n.id]
        row = 0 if n.id in main and column not in filled else max(1, filled.get(column, 0) + 1)
        filled[column] = row
        places[n.id] = (column * (WIDE + APART), row * (HIGH + UNDER))
    return _with(comp, nodes=[n.model_copy(update={"left": places[n.id][0], "top": places[n.id][1]}) for n in comp.nodes])


# From other effects


def chained(parts: Sequence[tuple[EffectSettings, float, float]], long: float) -> Comp:
    """Effects one after another, the lowest first. Each with the seconds from the start of the new one to its own start
    and end. Those that aren't there all the time keep their times, as marks of how solid they are."""
    nodes, last, links = [PlainNode(id="video", kind="video")], "video", []
    for number, (s, start, end) in enumerate(parts, 1):
        node = EffectNode(settings=_as_box(s, start, end, long), left=number * (WIDE + APART))
        links.append(Link(source=last, target=node.id))
        nodes.append(node)
        last = node.id
    nodes.append(PlainNode(id="result", kind="result", left=(len(parts) + 1) * (WIDE + APART)))
    return Comp(nodes=tuple(nodes), links=(*links, Link(source=last, target="result")))


def _as_box(s: EffectSettings, start: float, end: float, long: float) -> EffectSettings:
    s = shifted(s, start) if s.curves and start else s
    begins, ends = start > 0.02, end < long - 0.02
    comes, goes = min(s.fade_in, (end - start) / 2), min(s.fade_out, (end - start) / 2)
    if not (begins or ends or comes or goes) or any(c.name == "opacity" for c in s.curves):
        return s.model_copy(update={"fade_in": 0, "fade_out": 0})
    full, marks = s.opacity, {}
    if begins or comes:
        if begins:
            marks[0.0] = Mark(at=0, value=0, hold=True)
        marks[round(start, 4)] = Mark(at=round(start, 4), value=0 if comes else full)
        marks[round(start + comes, 4)] = Mark(at=round(start + comes, 4), value=full)
    if ends or goes:
        marks[round(end - goes, 4)] = Mark(at=round(end - goes, 4), value=full if goes else 0)
        marks[round(end, 4)] = Mark(at=round(end, 4), value=0)
        if not goes and not (begins or comes):
            marks[0.0] = Mark(at=0, value=full, hold=True)
        elif not goes:
            before = max(t for t in marks if t < end - 1e-3)
            marks[before] = marks[before].model_copy(update={"hold": True})
    curve = Curve(name="opacity", marks=tuple(marks[t] for t in sorted(marks)))
    return s.model_copy(update={"fade_in": 0, "fade_out": 0, "curves": (*s.curves, curve)})
