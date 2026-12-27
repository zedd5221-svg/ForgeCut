"""The stack of layers, blend modes, settings that move, and Fusion effects: what they do, and the same in the preview and the export."""

import json
import random

import numpy as np
import pytest
from pydantic import ValidationError

from forgecut.check.problems import find_problems, fix_problem
from forgecut.core.ffmpeg import run_tool
from forgecut.fusion import editing
from forgecut.fusion.draw import fused, pieces, wanted
from forgecut.fusion.kinds import BOXES, title
from forgecut.fusion.ready import ready, settings_of
from forgecut.fx import blend, defaults, store
from forgecut.fx.draw import Struck
from forgecut.fx.kinds import SAFE_FLASHES, flashes
from forgecut.graphics.overlays import Overlays
from forgecut.live.steps import find_steps, same_edit
from forgecut.media.probe import probe
from forgecut.plan import curves, stack
from forgecut.plan.edits import drop_media, used_by_clips
from forgecut.plan.effects import combine, effect_at, set_layers
from forgecut.plan.schema import (
    WHOLE, Bars, BarsSettings, Clip, Color, ColorSettings, Comp, Curve, EditPlan, Effect, EffectNode, EffectSettings, Format, Link, Mark, NodeSettings, Overlay, OverlaySettings, PlainNode,
)  # fmt: skip
from forgecut.plan.timing import Arrangement, format_of, span
from forgecut.render.sound import RATE, Mixer, open_sound, sounds_of, unpack

from .test_fx import person, photo
from .test_look import shown
from .test_render import frames_in, make, sound_in

pytestmark = pytest.mark.usefixtures("app")
WIDE = Format(width=320, height=180, fps=30)


def moves(name, *marks):
    return Curve(name=name, marks=tuple(Mark(at=a, value=v) for a, v in marks))


def box(kind, id, **settings):
    if kind.startswith("effect:"):
        return EffectNode(id=id, settings=EffectSettings(**defaults(kind[7:]) | {"fade_in": 0, "fade_out": 0} | settings))
    return PlainNode(id=id, kind=kind, settings=NodeSettings(**settings))


def comp(*boxes, lines):
    """`lines` are like "video>glow glow>merge.over"."""
    links = []
    for line in lines.split():
        source, target = line.split(">")
        links.append(Link(source=source, target=target.partition(".")[0], port=target.partition(".")[2] or "in"))
    return Comp(nodes=(PlainNode(id="video", kind="video"), PlainNode(id="result", kind="result"), *boxes), links=tuple(links))


def one(made, at=0.5, left=1.0, **settings):
    return Struck(EffectSettings(kind="fusion", comp=made, **settings), at, left, id="f")


def draw(picture, made, at=0.5, mask=None, films=None):
    before = picture.copy()
    done = fused(picture, made, one(made, at), mask, None, films or {})
    assert np.array_equal(picture, before), "the picture that came in was changed"
    assert done.shape == picture.shape and done.dtype == np.uint8
    return done


def fusion(clip, made, start=None, long=0.6, **settings):
    start = clip.start if start is None else start
    return Effect(clip_id=clip.id, start=start, end=start + long, settings=EffectSettings(kind="fusion", comp=made, **settings))


# The stack


def layered():
    clip = Clip(id="a", media_id="v", start=0, end=10)
    effect = lambda id, kind: Effect(id=id, clip_id="a", start=1, end=3, settings=defaults(kind))  # noqa: E731
    over = Overlay(id="over", clip_id="a", start=1, end=3, settings=OverlaySettings(shows="Coffee", icon="☕"))
    layers = (effect("glow", "glow"), effect("snow", "snow"), over, Color(id="colors", start=0, end=WHOLE, settings=ColorSettings(contrast=0.5)), Bars(id="bars", start=0, end=WHOLE, settings=BarsSettings()))
    return EditPlan(video=(clip,), layers=layers)


def order(plan):
    there = Arrangement(plan)
    return [l.id for l in sorted((l for l in plan.layers if stack.can_move(l)), key=lambda l: stack.order_of(l, *span(l, there)))]


def test_every_layer_can_go_to_every_place():
    plan = layered()
    assert order(plan) == ["colors", "over", "glow", "snow", "bars"]
    dice = random.Random(5)
    for _ in range(300):
        want = order(plan)
        layer = dice.choice(want)
        want.remove(layer)
        want.insert(dice.randrange(len(want) + 1), layer)
        plan = stack.restack(plan, layer, want)
        assert order(plan) == want
    assert all(l.locked for l in plan.layers if l.level is not None and l.made_by == "manual")


def test_the_place_in_the_stack_is_what_is_seen(clips, tmp_path):
    item = probe(clips / "normal's [1].mp4")
    clip = Clip(id="a", media_id=item.id, start=0, end=0.6)
    over = Overlay(id="over", clip_id="a", start=0, end=0.6, settings=OverlaySettings(shows="Coffee", icon="☕", x=0.5, y=0.5, size=1.2, enter="none", leave="none"))
    grey = Effect(id="grey", clip_id="a", start=0, end=0.6, settings=defaults("wash") | {"strength": 1.0, "color": "#000000"})
    plan = EditPlan(video=(clip,), layers=(over, grey))
    hidden = shown(plan, [item], (9,), WIDE)[0]
    plan = stack.restack(plan, "over", ["grey", "over"])
    front = shown(plan, [item], range(18), WIDE)
    assert hidden[60:120, 120:200, :3].mean() + 25 < front[9][60:120, 120:200, :3].mean()
    seen = frames_in(make(plan, [item], tmp_path / "x", WIDE), 320, 180).astype(float)
    light = 16 + (front[..., 2] * 0.2126 + front[..., 1] * 0.7152 + front[..., 0] * 0.0722) * 219 / 255
    assert len(seen) == 18 and np.abs(seen - light).mean(axis=(1, 2)).max() < 5


def test_blend_modes():
    a, b = photo(seed=1), photo(seed=2)[::-1].copy()
    black, white = np.zeros_like(a), np.full_like(a, 255)
    for how in blend.NAMES:
        before = a.copy(), b.copy()
        done = blend.together(a, b, how)
        assert done.dtype == np.uint8 and done.shape == a.shape and np.array_equal(a, before[0]) and np.array_equal(b, before[1])
        assert np.array_equal(blend.together(a, b, how, 0.0), a)
        half = blend.together(a, b, how, 1.0, np.full(a.shape[:2], 128, np.uint8))
        assert np.abs(half.astype(int) - (a.astype(int) + done) / 2).max() <= 4, how
    same = lambda x, y: np.abs(x.astype(int) - y).max() <= 1  # noqa: E731
    assert same(blend.together(a, black, "screen"), a) and same(blend.together(a, white, "multiply"), a) and same(blend.together(a, black, "add"), a) and same(blend.together(a, black, "lighten"), a)
    assert same(blend.together(a, white, "darken"), a) and same(blend.together(a, a, "difference"), black) and same(blend.together(a, b, "normal"), b)


def test_settings_that_move_are_the_same_in_the_export(clips, tmp_path):
    item = probe(clips / "normal's [1].mp4")
    clip = Clip(id="a", media_id=item.id, start=0.2, end=1.2)
    move = Effect(clip_id="a", start=0.2, end=1.2, settings=defaults("transform") | {"curves": (moves("zoom", (0, 1), (0.8, 2)), moves("move_x", (0.1, 0), (0.6, 0.2)), moves("angle", (0, 0), (1, 20)))})
    light = Effect(clip_id="a", start=0.2, end=1.2, settings=defaults("glow") | {"blend": "screen", "curves": (moves("strength", (0, 0), (0.9, 1)),)})
    over = Overlay(clip_id="a", start=0.3, end=1.1, settings=OverlaySettings(shows="Coffee", icon="☕", size=0.5, enter="none", leave="none", curves=(moves("x", (0, 0.1), (0.7, 0.9)),)))
    plan = EditPlan(video=(clip,), layers=(move, light, over))
    preview = shown(plan, [item], range(30), WIDE)
    seen = frames_in(make(plan, [item], tmp_path / "x", WIDE), 320, 180).astype(float)
    grey = 16 + (preview[..., 2] * 0.2126 + preview[..., 1] * 0.7152 + preview[..., 0] * 0.0722) * 219 / 255
    assert len(seen) == 30 and np.abs(seen - grey).mean(axis=(1, 2)).max() < 6
    still = shown(plan.changed(layers=()), [item], (1, 28), WIDE)
    assert np.abs(preview[28].astype(int) - still[1]).mean() > 4 * np.abs(preview[1].astype(int) - still[0]).mean()


# The boxes


def test_every_box_makes_a_picture():
    picture, mask = photo(), person()
    film = np.dstack([photo(seed=7), np.full((90, 160), 255, np.uint8)])
    for kind in (k for k in BOXES if k not in ("video", "result", "sound", "merge")):
        made, new = editing.added(editing.empty(), editing.made(kind), after="video")
        made = editing.changed(made, [new], {"settings": made.node(new).settings.model_copy(update={"media_id": "m"})}) if kind == "media" else made
        done = draw(picture, made, mask=mask, films={f"f/{new}": film})
        assert title(made.node(new)) and (not np.array_equal(done, picture) or kind in ("mask", "key")), kind
        small = pieces(picture, made, one(made), mask, {f"f/{new}": film})
        assert set(small) >= {"video", "result", new}
    assert np.array_equal(draw(picture, editing.empty()), picture)


def test_a_mask_decides_where_an_effect_is():
    picture = photo()
    made = comp(box("effect:wash", "w", strength=1.0, color="#FF0000"), box("mask", "m", shape="circle", x=-0.25, wide=0.5, high=0.5, soft=0), lines="video>w m>w.mask w>result")
    done = draw(picture, made)
    assert not np.array_equal(done[45, 40], picture[45, 40]) and np.array_equal(done[:, 120:], picture[:, 120:])
    turned = draw(picture, editing.changed(made, ["m"], {"settings": made.node("m").settings.model_copy(update={"invert": True})}))
    assert np.array_equal(turned[45, 40], picture[45, 40]) and not np.array_equal(turned[45, 140], picture[45, 140])
    off = draw(picture, editing.changed(made, ["w"], {"on": False}))
    assert np.array_equal(off, picture)
    only = comp(box("effect:wash", "w", strength=1.0, color="#FF0000"), box("mask", "m", shape="person", soft=0), lines="video>w m>w.mask w>result")
    done = draw(picture, only, mask=person())
    assert np.array_equal(done[:, :40], picture[:, :40]) and not np.array_equal(done[60, 80], picture[60, 80])


def test_a_green_screen_goes_away():
    picture, green = photo(), np.zeros((90, 160, 4), np.uint8)
    green[:] = (48, 192, 0, 255)
    green[30:60, 60:100] = (200, 120, 220, 255)
    made = comp(box("media", "c", media_id="m"), box("key", "k", color="#00C030"), box("merge", "both"), lines="c>k video>both k>both.over both>result")
    done = draw(picture, made, films={"f/c": green})
    assert np.abs(done[5:25].astype(int) - picture[5:25]).max() <= 3 and np.abs(done[45, 80].astype(int) - (200, 120, 220)).max() <= 12
    assert [f.media_id for f in wanted(EffectSettings(kind="fusion", comp=made), 0.5, "f")] == ["m"]
    assert np.array_equal(draw(picture, made), picture)  # the file is not there (yet)


def test_marks_inside_a_box():
    picture = photo()
    made = comp(box("color", "c", color="#FFFFFF"), box("merge", "both", curves=(moves("opacity", (0, 0), (1, 1)),)), lines="video>both c>both.over both>result")
    light = [draw(picture, made, at).mean() for at in (0.0, 0.25, 0.5, 0.75, 1.0)]
    assert light == sorted(light) and light[0] == pytest.approx(picture.mean(), abs=1) and light[-1] == 255


@pytest.mark.parametrize("ready", ready(), ids=lambda r: r.id)
def test_the_ready_ones(ready):
    picture = photo(320, 180)
    needs_file = any(n.kind in ("media", "sound") for n in ready.comp.nodes)
    changed = [not np.array_equal(draw(picture, ready.comp, at, mask=person(320, 180)), picture) for at in (0.1, 0.3, 0.6)]
    assert any(changed) or needs_file and ready.id != "hit"
    settings = EffectSettings.model_validate(settings_of(ready))
    assert flashes(settings) <= SAFE_FLASHES and settings.comp == ready.comp
    assert EffectSettings.model_validate(json.loads(settings.model_dump_json())) == settings


# Changing the boxes


def test_lines_that_make_no_sense_are_refused():
    made = comp(box("effect:glow", "a"), box("effect:blur", "b"), lines="video>a a>b b>result")
    assert editing.joined(made, "b", "a") is None and editing.joined(made, "a", "a") is None and editing.joined(made, "result", "a") is None
    assert editing.joined(made, "a", "b", "over") is None and editing.joined(made, "a", "result", "sound") is None
    short = editing.joined(made, "video", "result")
    assert editing.comes_from(short, "result") == "video" and len(short.nodes) == 4
    for nodes, links in ((made.nodes[1:], ()), ((*made.nodes, made.nodes[2]), ()), (made.nodes, (Link(source="a", target="b"), Link(source="video", target="b"))), (made.nodes, (Link(source="a", target="b"), Link(source="b", target="a")))):
        with pytest.raises(ValidationError):
            Comp(nodes=nodes, links=links)


def test_new_boxes_are_connected_and_the_lines_close_again():
    made, glow = editing.added(editing.empty(), editing.made("effect:glow"))
    assert editing.comes_from(made, "result") == glow and editing.comes_from(made, glow) == "video"
    made, mask = editing.added(made, editing.made("mask"), after=glow)
    assert editing.comes_from(made, glow, "mask") == mask
    made, words = editing.added(made, editing.made("text"), after=glow)
    merge = editing.comes_from(made, "result")
    assert made.node(merge).kind == "merge" and editing.comes_from(made, merge, "over") == words and editing.comes_from(made, merge) == glow
    made, sound = editing.added(made, editing.made("sound"))
    assert editing.comes_from(made, "result", "sound") == sound
    made, copies = editing.doubled(made, [glow, words, "video"])
    assert len(copies) == 2
    made = editing.without(made, [merge, *copies])
    assert editing.comes_from(made, "result") == glow
    made = editing.without(made, [glow, mask, words, sound, "video", "result"])
    assert [n.kind for n in made.nodes] == ["video", "result"] and editing.comes_from(made, "result") == "video"


def test_another_fusion_effect_comes_in_with_all_its_boxes():
    inner = comp(box("effect:glow", "g"), box("text", "t", text="Hi"), box("merge", "m"), box("sound", "s"), lines="video>g g>m t>m.over m>result s>result.sound")
    made, first = editing.added(editing.empty(), editing.made("effect:vhs"))
    made, last = editing.woven(made, inner, after=first)
    glow = editing.comes_from(made, last)
    assert made.node(last).kind == "merge" and editing.comes_from(made, "result") == last and made.node(glow).settings.kind == "glow"
    assert editing.comes_from(made, glow) == first and made.node(editing.comes_from(made, "result", "sound")).kind == "sound" and len(made.nodes) == 7
    again, second = editing.woven(made, inner, line=next(l for l in made.links if l.source == "video"))  # the same one a second time, and before the others
    assert editing.comes_from(again, first) == second and len({n.id for n in again.nodes}) == 11 and again.node("result").left > made.node("result").left
    alone, free = editing.woven(made, inner, place=(900.0, 400.0))
    assert editing.comes_from(alone, "result") == last and not editing.goes_to(alone, free) and min(n.left for n in alone.nodes if made.node(n.id) is None) == 900
    assert editing.woven(made, editing.empty()) == (made, "")
    draw(photo(), again)


def test_random_work_in_the_panel_never_breaks_it():
    dice, picture, mask = random.Random(11), photo(96, 54), person(96, 54)
    kinds = [k for k in BOXES if k not in ("video", "result")] + ["effect:glow", "effect:blur", "effect:vhs", "effect:transform", "effect:snow"]
    made = editing.empty()
    for step in range(350):
        ids = [n.id for n in made.nodes]
        what = dice.random()
        if what < 0.4 and len(ids) < 14:
            line = dice.choice(made.links) if made.links and dice.random() < 0.3 else None
            made, _ = editing.added(made, editing.made(dice.choice(kinds)), dice.choice(["", *ids]), (dice.uniform(-300, 300), 5.0) if dice.random() < 0.2 else None, line)
        elif what < 0.6:
            made = editing.joined(made, dice.choice(ids), dice.choice(ids), dice.choice(("in", "over", "mask", "sound"))) or made
        elif what < 0.7 and made.links:
            made = editing.parted(made, dice.choice(made.links))
        elif what < 0.85:
            made = editing.without(made, dice.sample(ids, min(len(ids), 2)))
        elif what < 0.9:
            made = editing.tidy(made)
        elif what < 0.95 and len(ids) < 14:
            made, _ = editing.doubled(made, dice.sample(ids, 1))
        else:
            made = editing.changed(made, [dice.choice(ids)], {"on": dice.random() < 0.5})
        assert Comp.model_validate_json(made.model_dump_json()) == made
        if step % 7 == 0:
            draw(picture, made, dice.random(), mask)


def test_tidy_boxes_never_lie_on_each_other():
    for one_of in ready():
        places = [(n.left, n.top) for n in one_of.comp.nodes]
        assert all(abs(a[0] - b[0]) >= editing.WIDE or abs(a[1] - b[1]) >= editing.HIGH for i, a in enumerate(places) for b in places[:i]), one_of.id


# In the plan


def test_effects_become_one_that_looks_the_same(clips):
    item = probe(clips / "normal's [1].mp4")
    clip = Clip(id="a", media_id=item.id, start=0, end=1.5)
    effect = lambda id, start, end, kind, **s: Effect(id=id, clip_id="a", start=start, end=end, settings=defaults(kind) | s)  # noqa: E731
    plan = EditPlan(video=(clip,), layers=(effect("1", 0.2, 1.2, "vhs", fade_in=0, fade_out=0), effect("2", 0.5, 1.0, "wash", fade_in=0, fade_out=0)))
    made, new = combine(plan, ["1", "2"])
    layer, = made.layers
    assert layer.id == new and [n.kind for n in layer.settings.comp.nodes] == ["video", "effect", "effect", "result"]
    a, b = shown(plan, [item], (3, 10, 20, 32, 40), WIDE), shown(made, [item], (3, 10, 20, 32, 40), WIDE)
    assert np.abs(a.astype(int) - b).mean(axis=(1, 2, 3)).max() < 1.5
    assert combine(plan, ["nothing"]) is None


def test_files_in_boxes_belong_to_the_project(tmp_path):
    clip = Clip(id="a", media_id="v", start=0, end=5)
    made = comp(box("media", "c", media_id="smoke"), box("sound", "s", media_id="boom"), box("merge", "both"), lines="video>both c>both.over both>result s>result.sound")
    plan = EditPlan(video=(clip,), layers=(fusion(clip, made),))
    assert plan.media_ids() == {"v", "smoke", "boom"} and used_by_clips(plan) >= {"v", "smoke"} and sounds_of(plan.layers[0]) == ["boom"]
    gone = drop_media(plan, "smoke")
    assert gone.media_ids() == {"v", "boom"} and gone.layers[0].settings.comp.node("c").settings.media_id == ""
    problem = next(p for p in find_problems(plan, {}, {}, WIDE, missing={"smoke"}) if p.kind == "missing")
    assert problem.ids == (plan.layers[0].id,)
    mine = store.save_own("effect", "My smoke", plan.layers[0].settings.model_dump())
    assert mine.group == "fusion" and not Comp.model_validate(mine.settings["comp"]).media_ids()
    assert "smoke" not in "".join(f.read_text(encoding="utf-8").replace("My smoke", "").replace("my_e_my_smoke", "") for f in store.effects_dir().glob("my_*.json"))


def test_flashing_inside_is_found_and_made_slower():
    clip = Clip(id="a", media_id="v", start=0, end=5)
    fast = comp(box("effect:strobe", "x", speed=1.0, strength=0.1, curves=(moves("strength", (0, 0.1), (1, 1)),)), lines="video>x x>result")
    plan = EditPlan(video=(clip,), layers=(fusion(clip, fast, long=2),))
    assert flashes(plan.layers[0].settings) > 7
    problem = next(p for p in find_problems(plan, {}, {}, WIDE) if p.kind == "flash")
    fixed = fix_problem(plan, problem, {}, WIDE)
    assert 0 < flashes(fixed.layers[0].settings) <= SAFE_FLASHES + 0.05 and not any(p.kind == "flash" for p in find_problems(fixed, {}, {}, WIDE))


def test_the_agents_can_carry_it_out():
    clip = Clip(id="a", media_id="v", start=0, end=10)
    before = EditPlan(video=(clip,))
    after = stack.restack(p := effect_at(effect_at(before, 1, "fusion", 2, settings_of(ready()[0]))[0], 2, "glow", 2)[0], p.layers[0].id, [p.layers[1].id, p.layers[0].id])
    after = set_layers(after, [after.layers[1].id], {"curves": (moves("strength", (0, 0), (1, 1)),), "blend": "screen"})
    now = before
    for step in find_steps(before, after):
        now = step.do(now)
    assert same_edit(now, after)


def test_a_fusion_effect_with_files_is_the_same_in_the_export(clips, tmp_path):
    item, clip_file = probe(clips / "silent.mp4"), probe(clips / "normal's [1].mp4")
    hit = tmp_path / "hit é.wav"
    run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "sine=f=880:d=0.5", hit])
    sound = probe(hit)
    made = comp(
        box("media", "c", media_id=clip_file.id, source_start=0.3), box("effect:blur", "soft", strength=0.6), box("sound", "s", media_id=sound.id, volume=0.8, delay=0.2),
        box("merge", "both", blend="screen", zoom=0.6, x=0.1, curves=(moves("opacity", (0, 0), (0.4, 1)),)), box("mask", "m", shape="circle", wide=0.9, high=0.9),
        lines="video>soft soft>both c>both.over m>both.mask both>result s>result.sound",
    )  # fmt: skip
    clip = Clip(id="a", media_id=item.id, start=0, end=1.2)
    plan = EditPlan(video=(clip,), layers=(fusion(clip, made, 0.2, 0.8),))
    media = [item, clip_file, sound]
    out = make(plan, media, tmp_path / "x", WIDE)
    seen, preview = frames_in(out, 320, 180).astype(float), shown(plan, media, range(36), WIDE)
    grey = 16 + (preview[..., 2] * 0.2126 + preview[..., 1] * 0.7152 + preview[..., 0] * 0.0722) * 219 / 255
    assert len(seen) == 36 and np.abs(seen - grey).mean(axis=(1, 2)).max() < 5
    without = shown(plan.changed(layers=()), media, (3, 20), WIDE)
    assert np.abs(preview[20].astype(int) - without[1]).mean() > 5 and np.array_equal(preview[3], without[0])
    heard = np.abs(np.asarray(sound_in(out), float).reshape(-1))
    mine = Mixer(Arrangement(plan), {sound.id: open_sound(unpack(sound))}).read(0, int(1.2 * RATE))[:, 0]
    loud = np.flatnonzero(np.abs(mine) > 0.02) / RATE
    assert loud[0] == pytest.approx(0.4, abs=0.02) and loud[-1] == pytest.approx(0.9, abs=0.03) and heard.max() > 0
    without_file = shown(plan, [item, sound], (20,), WIDE)
    assert not np.array_equal(without_file[0], preview[20])


def test_overlay_films_have_the_size_that_is_asked_for(clips):
    item = probe(clips / "normal's [1].mp4")
    overlays = Overlays({item.id: item}.get, {})
    made = comp(box("media", "c", media_id=item.id), lines="video>result")
    try:
        film = overlays.films(list(wanted(EffectSettings(kind="fusion", comp=made), 0.5, "f")), 90, 160, 30)["f/c"]
        assert film.shape[:2] == (160, 90) and format_of(EditPlan(), {}.get)
    finally:
        overlays.close()


def test_curves_and_plain_values_take_turns():
    settings = EffectSettings(**defaults("glow") | {"curves": (moves("strength", (0, 0), (1, 1)),)})
    assert curves.settled(settings, 0.5).strength == pytest.approx(0.5, abs=0.01)
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=5),), layers=(Effect(id="g", clip_id="a", start=0, end=2, settings=settings),))
    assert set_layers(plan, ["g"], {"strength": 0.3}).layers[0].settings.curves == ()
