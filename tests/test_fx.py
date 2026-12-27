"""The video effects and transitions themselves, their settings, and where Auto Edit puts them."""

import json
from dataclasses import replace

import numpy as np
import pytest

from forgecut.ai.apply import Rules, apply_edit
from forgecut.ai.prompt import SYSTEM
from forgecut.ai.schema import AIEdit, kinds_with_words
from forgecut.ai.view import make_view, summary
from forgecut.analysis.result import Analysis, Face
from forgecut.auto.dress import GAP, strong_moments
from forgecut.auto.edit import Options, add_after, auto_edit, report, with_genre
from forgecut.auto.fx import SAID, Spot, choose, fitting
from forgecut.check.problems import find_problems, fix_problem
from forgecut.core.paths import effects_dir
from forgecut.fx import GROUPS, KINDS, SAFE_FLASHES, defaults, flashes, name_of
from forgecut.fx import passing, store
from forgecut.fx.draw import Struck, on_picture
from forgecut.fx.keying import ground_of, stays, without_spill
from forgecut.fx.kinds import DRAWN, FLASHING, safe_speed
from forgecut.fx.shapes import READY as SHAPES_READY
from forgecut.fx.sample import length, picture, still
from forgecut.fusion.ready import ready
from forgecut.fx.tryout import Place, for_effect, for_transition, people
from forgecut.fx.tryout import shown as tried
from forgecut.genres.describe import told
from forgecut.genres.genre import CLEAN, mix, with_level
from forgecut.genres.learn import from_plan
from forgecut.genres.store import all_genres
from forgecut.live.steps import find_steps, same_edit
from forgecut.media.probe import probe
from forgecut.plan.describe import layer_text
from forgecut.plan.edits import delete, split
from forgecut.plan.effects import as_kind, effect_at, place, set_layers, spread
from forgecut.plan.schema import WHOLE, Clip, EditPlan, Effect, EffectSettings, Format, GenreUse, MadeBy, Overlay, Track, Tracks, Transition, TransitionSettings, TransitionKind
from forgecut.plan.timing import Arrangement, effects_of, pages_of, passage_of, span

from .test_genres import FITS, item, layers, scenery, talk
from .test_look import shown, transition
from .test_render import frames_in, make

pytestmark = pytest.mark.usefixtures("app")
WIDE = Format(width=320, height=180, fps=30)
PLAIN = ("Today is a big day for us", "We went away for 5 days!", "The best moment was the surprise!", "Then it was very quiet outside", "And everybody went home happy")
PARTY = ("Today is my birthday", "We went away for a few days", "It was snowing in the mountains", "I spent a lot of money on 5 cakes", "The best moment was the surprise!", "Then there was a loud explosion outside", "And everybody went home happy")


def photo(width=160, height=90, seed=1):
    """With large and small things in it."""
    dice = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width]
    base = np.stack([x * 255 / width, y * 255 / height, 128 + 90 * np.sin(x / 9) * np.cos(y / 7)], axis=-1)
    done = np.clip(base + dice.normal(0, 6, base.shape), 0, 255).astype(np.uint8)
    done[height // 2 : height * 4 // 5, width // 2 : width * 3 // 4] = 12
    done[height // 8 : height // 3, width // 8 : width // 3] = 250
    return done


def person(width=160, height=90):
    mask = np.zeros((height, width), np.uint8)
    mask[height // 5 :, width * 3 // 8 : width * 5 // 8] = 255
    return mask


def struck(kind, at=0.4, left=1.0, **changes):
    return Struck(EffectSettings(**defaults(kind) | changes), at, left)


def genre(name):
    return next(g for g in all_genres() if g.id == name)


def film(name="vlog", lines=PARTY, plan=None, found=None, **more):
    chosen = genre(name)
    known = found or Analysis(transcript=talk(*lines), motion=(1.0,) * 200, cuts=(), faces=())
    plan = plan or EditPlan(video=(Clip(media_id="v", start=0, end=36),))
    options = Options(**{"strength": "light", "style": chosen.captions.style, "zooms": True, "transitions": True, "video_effects": True, "overlays": True, "graphics": True, "colors": True, "genre": chosen} | more)
    return auto_edit(plan, {"v": item(duration=36)}, {"v": known}, options, FITS)


# Every one of them


def test_there_are_many_and_all_are_described():
    assert len(KINDS) >= 300 and len(passing.KINDS) >= 45 and set(passing.KINDS) == set(TransitionKind.__args__)
    for kinds, groups in ((KINDS, GROUPS), (passing.KINDS, passing.GROUPS)):
        assert {k.group for k in kinds.values()} == set(groups) and len({k.name for k in kinds.values()}) == len(kinds)
        for kind in kinds.values():
            assert kind.name[0].isupper() or kind.name[0].isdigit()
            assert 3 < len(kind.about) < 90 and not kind.about.endswith("."), kind.id
            assert len({k.label for k in kind.knobs.values()}) == len(kind.knobs), kind.id
            assert all(1 < len(k.label) <= (40 if k.name == "text" else 24) for k in kind.knobs.values()), kind.id  # of a text it is a hint


MOTION = np.dstack([np.full((90, 160), 6, np.float32), np.zeros((90, 160), np.float32)])  # everything goes to the right
BY_HAND = {"transform": {"zoom": 1.3}}  # it does nothing before the user moves it
WITH = {"doc_map": "Philippines\nManila > Davao", "arrow_drawn": "Look here", "frame_drawn": "Hello", "chart_ring": "Tea 3\nMilk 5\nWater 7", "title_neon": "a b c d\ne f g h\ni j k l\nm n o p"}  # texts with which everything is seen
MANY = {group: max(1, round(sum(k.group == group for k in KINDS.values()) / 7)) for group in GROUPS}  # so that no test takes long
PARTS = [(group, part, parts) for group, parts in MANY.items() for part in range(parts)]


@pytest.mark.parametrize("group", GROUPS)
def test_every_effect_changes_the_picture_and_nothing_else(group):
    clean, mask = photo(), person()
    before = clean.copy()
    for kind in (k for k in KINDS.values() if k.group == group):
        more = BY_HAND.get(kind.id, {})
        seen = [on_picture(clean, struck(kind.id, at, kind.long - at, **more), mask, MOTION) for at in (0.0, kind.long * 0.13, kind.long * 0.5, kind.long - 1 / 30)]
        assert np.array_equal(clean, before), f"{kind.id} changed the picture it was given"
        assert all(p.shape == clean.shape and p.dtype == np.uint8 for p in seen), kind.id
        assert max(np.abs(p.astype(int) - clean).mean() for p in seen) > 0.4, f"{kind.id} can't be seen"
        assert np.array_equal(seen[2], on_picture(clean, struck(kind.id, kind.long * 0.5, kind.long * 0.5, **more), mask, MOTION)), f"{kind.id} is not the same twice"


@pytest.mark.parametrize("group, part, parts", PARTS)
def test_every_slider_does_something_and_no_value_breaks_it(group, part, parts):
    side = 200 if group in DRAWN else 270  # large enough for the finest lines
    clean, mask, motion = photo(side, side), person(side, side), np.full((side, side, 2), 5, np.float32)
    still = struck("transform", zoom=1.0).settings
    drawn = group in DRAWN  # these come and go
    for kind in [k for k in KINDS.values() if k.group == group][part::parts]:
        for knob in (k for k in kind.knobs.values() if k.name != "media_id"):
            colors = {"color": ("#000000", "#FF3010"), "color2": ("#FFFFFF", "#1030FF"), "color3": ("#101010", "#20FF50")}
            ends = colors | {"angle": (-180.0, -50.0, 0.0, 35.0), "text": ("A", "WOW ñ!"), "font": ("Segoe UI", "Impact", "Georgia"), "turn_x": (-50, 0, 40), "turn_y": (-70, 0, 50), "zoom": (0.5, 1.0, 3.0), "count": (3, 5, 9)}
            ends |= {"border": (0.0, 0.02, 0.1), "wide": (0.2, 0.6, 1.0), "high": (0.2, 0.6, 1.0)}
            ends = tuple(o for o, _ in knob.options) or ends.get(knob.name, (0.0, 0.5, 1.0))
            if knob.many_lines:
                ends = (knob.normal, "Zed 3\nWOW ñ! 9\n> 21", "", "7")
            if kind.id == "transform":
                ends = {"zoom": (0.5, 1.0, 3.0), "tilt_x": (0, 30), "tilt_y": (0, -30), "edge": ("black", "mirror")}.get(knob.name, ends)
            changed = []
            for value in ends:
                more = {"zoom": 0.8, knob.name: value} if kind.id == "transform" else {knob.name: value}
                more = {"text": WITH[kind.id]} | more if kind.id in WITH else more
                needs = dict(kind.only).get(knob.name)  # another choice that this one needs
                more |= {needs[0].split()[0]: needs[1][0]} if needs else {}  # of several, one is enough
                more |= {"until": 0.4} if knob.name == "shift" else {}  # a whole line looks the same when it is moved
                assert kind.uses(knob.name, defaults(kind.id) | more)
                long = kind.long if drawn else 1.5
                moments = [struck(kind.id, at * long, long - at * long, **more) for at in ((0.05, 0.19, 0.45, 0.72, 0.87) if drawn else (0.03, 0.21, 0.55))]
                if knob.name == "blur":  # that needs a movement
                    moments = [replace(m, past=still) for m in moments]
                changed.append(np.stack([on_picture(clean, m, mask, motion) for m in moments]).astype(int))
            assert max(np.abs(changed[0] - other).mean() for other in changed[1:]) > 0.01, f"{kind.id}: {knob.label} does nothing"


def test_sizes_and_moments_that_are_unusual():
    for width, height in ((90, 160), (33, 47), (161, 91)):
        clean, mask = photo(width, height), person(width, height)
        for kind in KINDS:
            assert on_picture(clean, struck(kind, np.float64(0.21), np.float64(0.3)), mask).shape == clean.shape, (kind, width)


def test_nothing_is_left_of_an_effect_without_strength():
    clean = photo()
    for kind in KINDS.values():
        if kind.mixes and "strength" in kind.knobs:
            assert np.array_equal(on_picture(clean, struck(kind.id, strength=0), person()), clean), kind.id
    slow = struck("negative", at=0.0, left=4, fade_in=2)
    assert 0 < np.abs(on_picture(clean, slow).astype(int) - clean).mean() < 5 < np.abs(on_picture(clean, struck("negative", at=2.0, left=4, fade_in=2)).astype(int) - clean).mean()


def test_only_on_the_person_or_only_behind():
    clean, mask = photo(), person()
    on, behind = (np.abs(on_picture(clean, struck("negative", where=where, strength=1), mask).astype(int) - clean).mean(axis=2) for where in ("person", "behind"))
    assert on[50, 80] > 5 and on[50, 20] == 0 and behind[50, 80] == 0 and behind[50, 20] > 5
    assert np.array_equal(on_picture(clean, struck("outline"), None), clean)  # nobody is there
    assert np.array_equal(on_picture(clean, struck("negative", where="person"), np.zeros_like(mask)), clean)
    assert not np.array_equal(on_picture(clean, struck("negative", where="behind", strength=1), None), clean)


def test_a_green_screen_and_what_is_behind_it():
    wall = np.full((90, 160, 3), (64, 177, 0), np.uint8)
    wall[:, :40] = (40, 120, 0)  # a shadow on it
    wall[30:, 60:100] = (120, 150, 205)
    done = on_picture(wall, struck("green_screen", color2="#FF0000", color3="#FF0000"))
    assert done[5, 150, 2] > 245 and done[5, 150, 1] < 10 and done[50, 5, 2] > 200 and np.abs(done[60, 80].astype(int) - (120, 150, 205)).max() < 12
    film = np.zeros((40, 40, 4), np.uint8)
    film[..., 0], film[..., 3] = 200, 255
    behind = on_picture(wall, replace(struck("green_screen"), id="e"), films={"e": film})
    assert behind[5, 150, 0] == 200 and behind[60, 80, 2] > 190
    for color, value in (("#FFFFFF", 255), ("#000000", 0), ("#808080", 128)):  # a plain ground without a color
        plain = np.full((90, 160, 3), value, np.uint8)
        plain[30:, 60:100] = (40, 60, 220)
        assert (stays(plain, color, 0.4, 0.3)[60, 80], stays(plain, color, 0.4, 0.3)[5, 5]) == (255, 0), color
        assert ground_of(plain) == color
    assert ground_of(wall)[3:5] > "70"
    assert np.array_equal(without_spill(wall[30:, 60:100], "#00B140"), without_spill(without_spill(wall[30:, 60:100], "#00B140"), "#00B140"))


def test_effects_that_go_away_can_come_back_or_stay():
    clean = photo()
    for kind in ("page_turn", "fly_apart", "split_open", "burn_away", "pixel_stretch"):
        there = lambda way, at, k=kind: np.abs(on_picture(clean, struck(k, at, 2 - at, way=way)).astype(int) - clean).mean()  # noqa: E731
        assert there("go", 0.0) < 1.5 < there("go", 1.9), kind
        assert there("come", 1.95) < 1.5 < there("come", 0.0), kind
        assert there("stay", 0.1) == there("stay", 1.7) > 1.5, kind


def test_an_effect_of_a_newer_version_is_left_out():
    clean = photo()
    assert np.array_equal(on_picture(clean, Struck(EffectSettings(kind="from_the_future"), 1, 1)), clean)
    assert name_of("from_the_future") == "Unknown effect"


def test_flashing_is_known_and_can_be_made_safe():
    for kind in FLASHING:
        assert flashes(EffectSettings(**defaults(kind) | {"speed": safe_speed(kind), "strength": 1})) <= SAFE_FLASHES + 0.01
    assert not [k for k in KINDS if flashes(EffectSettings(**defaults(k))) > SAFE_FLASHES]  # as they come, all are safe
    assert flashes(EffectSettings(kind="strobe", strength=1, speed=1)) > SAFE_FLASHES and not flashes(EffectSettings(kind="snow", speed=1))
    plan, new = effect_at(EditPlan(video=(Clip(media_id="v", start=0, end=9),)), 1, "strobe", settings={"speed": 1, "strength": 1})
    found = [p for p in find_problems(plan, {"v": item(duration=9)}, {}, WIDE) if p.kind == "flash"]
    assert len(found) == 1 and found[0].ids == (new,) and "epilepsy" in found[0].detail and found[0].fix == "Make it slower"
    better = fix_problem(plan, found[0], {}, WIDE)
    assert not [p for p in find_problems(better, {"v": item(duration=9)}, {}, WIDE) if p.kind == "flash"]


# Saving your own


def test_own_effects_are_kept_and_broken_ones_are_left_out():
    mine = store.save_own("effect", "  My   snow ñ ", defaults("snow") | {"amount": 0.9, "color": "#FFEEDD"})
    assert mine.own and mine.name == "My snow ñ" and mine.kind == "snow" and mine.settings["amount"] == 0.9
    assert store.presets("effect")[0] == mine and mine not in store.presets("transition") and len(store.presets("effect")) == len(KINDS) - 1 + len(SHAPES_READY) + len(ready()) + 1
    store.save_own("effect", "My snow ñ", defaults("rain"))
    assert [p.kind for p in store.own("effect")] == ["rain"]  # one with the same name is replaced
    turned = store.save_own("transition", "Fast cube", passing.defaults("cube") | {"way": "up", "at": "end"})
    assert turned.settings["way"] == "up" and turned.settings["at"] == "start" and store.own("transition") == [turned]
    assert store.save_own("effect", "雪", defaults("snow")).id.startswith("my_e_effect_")
    (effects_dir() / "my_e_bad.json").write_text("{")
    (effects_dir() / "my_e_odd.json").write_text(json.dumps({"what": "effect", "name": "x", "settings": {"kind": "rm -rf", "strength": 9}}))
    (effects_dir() / "my_e_new.json").write_text(json.dumps({"what": "effect", "name": "x", "settings": {"kind": "from_the_future"}}))
    assert len(store.own("effect")) == 2
    for bad in ("../secrets", "my_../../x", "snow"):
        store.delete_own(bad)
    store.delete_own(turned.id)
    assert store.own("transition") == [] and len(store.own("effect")) == 2
    with pytest.raises(ValueError):
        store.save_own("effect", "   ", defaults("snow"))


def test_searching():
    names = lambda text: [p.id for p in store.presets("effect") if p.matches(text)]  # noqa: E731
    assert "snow" in names("SNOW") and "old_film" in names("old film") and "vhs" in names("tape") and not names("qwertyuiop")
    assert "zoom_in" in [p.id for p in store.presets("transition") if p.matches("zoom")]


def test_the_cards_move():
    for what in ("effect", "transition"):
        for preset in store.built_in(what)[::9]:
            settings = store.MODELS[what].model_validate(preset.settings)
            long = length(settings)
            films = [picture(settings, long * n / 7, 96) for n in range(7)]
            assert all(f.shape == films[0].shape and f.shape[2] == 4 for f in films) and any(np.abs(f.astype(int) - films[0]).mean() > 0.05 for f in films[1:]), preset.id
            assert still(settings, 96).std() > 5, preset.id


# In a video


def test_where_they_are_and_what_is_on_top():
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=4), Clip(id="b", media_id="v", start=10, end=14, settings={"speed": 2})))
    plan, whole = effect_at(plan, 0, "vhs", whole=True)
    plan, late = effect_at(plan, 3, "shake")
    plan, second = effect_at(plan, 5, "confetti")
    order, by_id = Arrangement(plan), {l.id: l for l in plan.layers}
    assert span(by_id[whole], order) == (0, 6) and span(by_id[late], order) == (3, 3.8) and span(by_id[second], order) == (5, 6)
    assert [e.layer.id for e in effects_of(order)] == [whole, late, second]
    assert effect_at(EditPlan(), 0, "shake") is None is effect_at(EditPlan(), 0, "vhs", whole=True)
    moved = place(plan, second, 1, 4)
    assert span(next(l for l in moved.layers if l.id == second), Arrangement(moved)) == (1, 4) and next(l for l in moved.layers if l.id == second).clip_id == "a"
    short = spread(plan, [whole], False, 2)
    assert next(l for l in short.layers if l.id == whole).clip_id == "a" and spread(short, [whole], True, 0).layers[0].end == WHOLE
    other = as_kind(plan, [whole], "snow")
    assert other.layers[0].settings.kind == "snow" and other.layers[0].settings.speed == defaults("snow")["speed"] and other.layers[0].end == WHOLE
    halves = split(plan, "a", 3.4)
    assert len([l for l in halves.layers if l.settings.kind == "shake"]) == 1
    assert whole in [l.id for l in delete(plan, ["a"]).layers]
    assert "Snow" in layer_text(other.layers[0], {})


def test_the_preview_and_the_export_show_the_same(clips, tmp_path):
    media = probe(clips / "normal's [1].mp4")
    a, b = Clip(media_id=media.id, start=0, end=0.7), Clip(media_id=media.id, start=1.1, end=1.8)
    on = lambda clip, at, long, kind, **s: Effect(clip_id=clip.id, start=clip.start + at, end=clip.start + at + long, settings=defaults(kind) | s)  # noqa: E731
    layers = (
        Effect(start=0, end=WHOLE, settings=defaults("snow")), Effect(start=0, end=WHOLE, settings=defaults("film_strip")),
        on(a, 0.0, 0.3, "wave"), on(a, 0.35, 0.5, "rgb"), on(b, 0.2, 0.4, "halftone", strength=0.5), transition(b, "cube", 0.3),
    )  # fmt: skip
    plan = EditPlan(video=(a, b), layers=layers)
    seen = frames_in(make(plan, [media], tmp_path / "x", WIDE), 320, 180)
    assert len(seen) == 42
    preview = shown(plan, [media], range(42), WIDE)
    light = 16 + (preview[..., 2] * 0.2126 + preview[..., 1] * 0.7152 + preview[..., 0] * 0.0722) * 219 / 255
    off = abs(seen.astype(float) - light).mean(axis=(1, 2))
    assert off.max() < 6, off.round(1)
    plain = shown(plan.changed(tracks=Tracks(fx=Track(hidden=True))), [media], (12,), WIDE)[0]
    assert np.abs(plain.astype(int) - preview[12]).mean() > 3
    bare = shown(plan.changed(layers=(layers[-1],)), [media], (12,), WIDE)[0]
    assert np.array_equal(plain, bare)


@pytest.mark.parametrize("group", passing.GROUPS)
def test_transitions_begin_and_end_with_the_clean_pictures(group):
    from forgecut.render.look import _passing

    one, two = (np.dstack([photo(seed=n), np.full((90, 160), 255, np.uint8)]) for n in (1, 2))
    two[..., :3] = 255 - two[..., :3]
    off = lambda a, b: np.abs(a[..., :3].astype(int) - b[..., :3]).mean()  # noqa: E731
    for kind in (k for k in passing.KINDS.values() if k.group == group):
        for way in ("left", "up") if "way" in kind.knobs else ("left",):
            settings = TransitionSettings(**passing.defaults(kind.id) | {"way": way})
            seen = lambda share, k=kind, s=settings: _passing(s, share, [one] if k.both or share < 0.5 else None, [two] if k.both or share >= 0.5 else None, False, False)[0]  # noqa: E731
            first, half, last = seen(0.0), seen(0.5), seen(1.0)
            assert off(first, one) < 3 and off(last, two) < 3, (kind.id, off(first, one), off(last, two))
            assert min(off(half, one), off(half, two)) > 3, kind.id


# Trying it on the user's own video


def test_a_few_seconds_to_try_it_on(clips):
    media = probe(clips / "normal's [1].mp4")
    a, b = Clip(id="a", media_id=media.id, start=0, end=0.8), Clip(id="b", media_id=media.id, start=1.2, end=2)
    cut = transition(b, "slide", 0.4)
    plan = EditPlan(video=(a, b), layers=(Effect(start=0, end=WHOLE, settings={"kind": "negative"}), cut))
    here = Place(plan, {media.id: media}, 0.0, cut.id)
    takes = list(for_effect(here, (160, 160), lambda: False))
    assert len(takes) == 24 and takes[0].main.shape == (90, 160, 4) and takes[0].share is None
    clean = np.array(shown(plan.changed(layers=()), [media], (0,), width=160, height=90)[0])
    assert np.abs(takes[0].main[..., :3].astype(int) - clean[..., :3]).mean() < 2  # without the effect that is there
    result = tried(takes[0], EffectSettings(**defaults("negative")), 0.5, 1)
    assert np.abs(result[..., :3].astype(int) - clean[..., :3]).mean() > 20
    both = list(for_transition(here, (160, 160), lambda: False))
    shares = [t.share for t in both if t.share is not None]
    assert shares == sorted(shares) and len(shares) == 16 and both[0].share is None is both[-1].share
    middle = next(t for t in both if t.share and t.share > 0.5)
    assert not np.array_equal(middle.before, middle.after) and tried(middle, TransitionSettings(kind="cube")).shape == (90, 160, 4)
    assert list(for_effect(here, (160, 160), lambda: True)) == [] and len(list(people(takes[:2], lambda: False))) == 2


# What Auto Edit does


def test_effects_that_fit_what_is_said():
    assert fitting("Snowing,") == "snow" and fitting("birthdays!") == "confetti" and fitting("PERA") == "money" and not fitting("table") and set(SAID.values()) <= set(KINDS)
    plan = film("comedy")
    order = Arrangement(plan)
    made = {l.settings.kind: (span(l, order)[0], l.reason) for l in layers(plan, "effect") if "is said here" in l.reason}
    assert {"confetti", "snow", "money", "impact"} <= made.keys() and made["snow"][1] == "“snowing” is said here"
    said = {w.text.strip(): c.to_out(w.start) for line in talk(*PARTY).lines for w in line.words for c in order.clips if c.edit.start <= w.start < c.edit.end}
    assert made["snow"][0] == pytest.approx(said["snowing"], abs=0.15) and made["money"][0] == pytest.approx(said["money"], abs=0.15)
    assert all(l.made_by == MadeBy.AUTO and not l.locked for l in layers(plan, "effect"))
    assert report(plan, {"v": item(duration=36)}).effects == len(layers(plan, "effect"))
    assert not layers(film(video_effects=False), "effect") and not layers(film("cinematic", genre=CLEAN), "effect")


def test_what_the_genres_do():
    for one in all_genres():
        assert set(one.effects.kinds) | set(one.effects.whole) <= set(KINDS), one.id
        assert all(flashes(EffectSettings(**defaults(k))) <= SAFE_FLASHES for k in (*one.effects.kinds, *one.effects.whole)), one.id
        plan = film(one.id)
        order, mine = Arrangement(plan), layers(film(one.id), "effect")
        assert {l.settings.kind for l in mine if l.clip_id is None} == set(one.effects.whole), one.id
        starts = sorted(span(l, order)[0] for l in layers(plan, "effect") if l.clip_id)
        assert all(b - a >= GAP - 1e-6 for a, b in zip(starts, starts[1:])), one.id
        assert all(span(l, order)[1] <= order.length + 1e-6 for l in layers(plan, "effect"))
        assert ("Effects" in dict(told(one))) == bool(one.effects.kinds or one.effects.whole or one.effects.words)
    hype = film("hype_reel", PLAIN)
    with_zoom = [l for l in layers(hype, "effect") if l.reason == "Goes with the zoom"]
    punches = [span(l, Arrangement(hype))[0] for l in layers(hype, "zoom")]
    assert with_zoom and all(any(abs(span(l, Arrangement(hype))[0] - z) < 0.01 for z in punches) for l in with_zoom)
    others = [l for l in layers(hype, "effect") if "important word" in l.reason]
    assert all(min(abs(span(l, Arrangement(hype))[0] - t) for t in strong_moments(hype)) >= GAP - 1e-6 for l in others)


def test_the_time_between_two_of_them():
    ideas = [Spot(1, 2, ""), Spot(3, 1, ""), Spot(9, 0.5, ""), Spot(4, 5, "", "snow", "snow"), Spot(12, 5, "", "snow", "snow"), Spot(30, 5, "", "snow", "snow"), Spot(59.8, 9, "")]
    assert [s.at for s in choose(ideas, 5, 60)] == [1, 4, 9, 30]
    assert [s.at for s in choose(ideas, 5, 60, there=[30], covered=[(0, 5)])] == [9, 12]


def test_more_or_less_and_a_mix():
    hype, scary = genre("hype_reel"), genre("horror")
    assert with_level(hype, "strong").effects.every < hype.effects.every < with_level(hype, "light").effects.every
    assert with_level(scary, "light").effects.whole["fog"] < scary.effects.whole["fog"]
    both = mix(hype, scary, 0.7).effects
    assert set(both.kinds) == set(hype.effects.kinds) | set(scary.effects.kinds) and both.whole == hype.effects.whole and hype.effects.every < both.every < scary.effects.every


def test_locked_ones_stay_and_another_genre_brings_its_own():
    first = film("hype_reel")
    mine = next(l for l in layers(first, "effect") if l.clip_id)
    plan = set_layers(first, [mine.id], {"strength": 0.11})
    media, found = {"v": item(duration=36)}, {"v": Analysis(transcript=talk(*PARTY), motion=(1.0,) * 200, cuts=(), faces=())}
    other = with_genre(plan, media, found, genre("horror"), GenreUse(id="horror", name="Horror"), FITS)
    kept = next(l for l in other.layers if l.id == mine.id)
    assert kept.settings.strength == 0.11 and kept.locked and {l.settings.kind for l in layers(other, "effect") if l.id != mine.id} <= {*genre("horror").effects.kinds, "fog", "impact"}
    steps, now = find_steps(plan, other), plan
    for step in steps:
        now = step.do(now)
    assert same_edit(now, other) and any(s.text.startswith("Adding fog") or "og" in s.text for s in steps)
    locked = film("hype_reel", plan=EditPlan(video=(Clip(media_id="v", start=0, end=36),), tracks=Tracks(fx=Track(locked=True))))
    assert not layers(locked, "effect")


def test_an_edit_that_is_added_after_another_one():
    base, made = film("tutorial"), film("horror")
    both = add_after(base, made, {"v": item(duration=36)}, {})
    whole = [l for l in layers(both, "effect") if l.clip_id is None]
    at = Arrangement(base).length
    assert [(l.settings.kind, round(l.start, 3)) for l in whole] == [("progress", 0), ("fog", round(at, 3))]
    assert span(whole[1], Arrangement(both)) == pytest.approx((at, Arrangement(both).length))


def test_an_own_genre_remembers_every_setting():
    plan = EditPlan(video=(Clip(media_id="v", start=0, end=30),))
    plan, _ = effect_at(plan, 0, "neon_frame", settings={"color": "#12FF34"}, whole=True)
    for at in (2, 10, 18):
        plan, _ = effect_at(plan, at, "rgb", settings={"strength": 0.9})
    plan = plan.changed(layers=(*plan.layers, Overlay(clip_id=plan.video[0].id, start=5, end=7, settings={"shows": "dog", "look": "neon", "enter": "spin", "leave": "fade", "loop": "float"})))
    mine = from_plan(plan, genre("vlog"), WIDE)
    assert mine.effects.kinds == {"rgb": 1} and mine.effects.every == 8 and mine.effects.settings["neon_frame"].color == "#12FF34" and mine.effects.settings["rgb"].strength == 0.9
    assert (mine.overlays.style, mine.overlays.enter, mine.overlays.leave, mine.overlays.loop) == ("neon", "spin", "fade", "float")
    again = film(genre=mine)
    assert all(l.settings.strength == 0.9 for l in layers(again, "effect") if l.settings.kind == "rgb") and next(l for l in layers(again, "effect") if l.clip_id is None).settings.color == "#12FF34"


def test_effects_for_the_person_need_one():
    style = genre("vlog").effects.model_copy(update={"kinds": {"outline": 1}, "words": False, "whole": {}, "every": 5})
    mine = genre("hype_reel").model_copy(update={"effects": style})
    assert not layers(film(genre=mine), "effect")
    seen = Analysis(transcript=talk(*PARTY), motion=(1.0,) * 200, cuts=(), faces=((Face(x=0.4, y=0.2, w=0.2, h=0.3, sure=0.9),),) * 200)
    assert {l.settings.kind for l in layers(film(genre=mine, found=seen), "effect")} == {"outline"}


def test_new_scenes_without_speech():
    plan = film("cinematic", found=scenery(36, (10, 22)))
    assert [l.settings.kind for l in layers(plan, "effect") if l.clip_id] and all(l.reason == "The scene changes here" for l in layers(plan, "effect") if l.clip_id)


# The AI


def asked(plan, *edits, **rules):
    media, known = {"v": item(duration=36)}, Analysis(transcript=talk(*PARTY), motion=(), cuts=(), faces=())
    view = make_view(plan, media, lambda _: known.transcript.words, {"v": known})
    return apply_edit(view, AIEdit.model_validate({"say": "ok", "edits": list(edits)}), Rules(media, {"v": known}, FITS, **rules))


def ai_effect(kind="snow", **more):
    return {"op": "effect", "kind": kind, "line": 3, "words": "snowing", "start": 0, "seconds": 2, "strength": 0.7, "text": "", "reason": "Snow falls"} | more


def test_a_transition_never_goes_through_a_cut_out_person():
    face = ((Face(x=0.4, y=0.2, w=0.2, h=0.35, sure=0.95),),) * 200
    found = Analysis(transcript=talk(*PLAIN, *PARTY), motion=(1.0,) * 200, cuts=(3.4, 8.0, 12.5, 17.0, 21.5, 26.0, 30.5), faces=face)
    plan = film("paper_collage", found=found)
    order = Arrangement(plan)
    pages = [(p.start, p.end) for p in pages_of(order) if p.layer.settings.kind == "behind"]
    passing_by = [p for l in layers(plan, "transition") if (p := passage_of(l, order))]
    assert pages and not [p for p in passing_by if any(p.start < end and p.end > start for start, end in pages)]
    without = film("paper_collage", found=found, graphics=False)
    assert len(layers(without, "transition")) > len(passing_by) and {l.settings.kind for l in layers(without, "transition")} == {"tear"}


def test_the_ai_adds_and_changes_effects():
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=36),))
    done = asked(plan, ai_effect(), ai_effect("vhs", seconds=0), ai_effect("big_word", line=0, words="", start=12, text="WOW"))
    assert not done.errors
    snow, vhs, word = (next(l for l in done.plan.layers if l.settings.kind == k) for k in ("snow", "vhs", "big_word"))
    first = next(w for w in talk(*PARTY).words if "snowing" in w.text)
    assert snow.start == pytest.approx(first.start) and snow.end - snow.start == pytest.approx(2) and snow.settings.strength in (0.7, defaults("snow")["strength"]) and snow.made_by == MadeBy.AI
    assert vhs.clip_id is None and vhs.end == WHOLE and word.settings.text == "WOW"
    view = make_view(done.plan, {"v": item(duration=36)}, lambda _: (), {})
    assert "effect, 0.0-36.0, vhs" in view.text and "over the whole video" in view.text and "big_word, strength" in view.text and "“WOW”" in view.text and "3 effects" in summary(view) and "1 text on titles" in summary(view)  # the user is told that the words are sent
    number = next(n for n, i in enumerate(view.effects, 1) if i == snow.id)
    less = asked(done.plan, {"op": "effects", "kind": "effect", "numbers": [number], "setting": "strength", "value": 0.2}, {"op": "effects", "kind": "effect", "numbers": [number], "setting": "seconds", "value": 4})
    changed = next(l for l in less.plan.layers if l.id == snow.id)
    assert changed.settings.strength == 0.2 and changed.end - changed.start == pytest.approx(4) and next(l for l in less.plan.layers if l.id == vhs.id) == vhs


def test_the_ai_makes_titles_and_motion_graphics():
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=36),))
    done = asked(plan, ai_effect("name_bar", text="  Ana Cruz \\n\n Diver "), ai_effect("chart_rows", line=0, words="", start=12, text="Tea 4\nCoffee 9"), ai_effect("callout", line=0, words="", start=20, text="Here"), ai_effect("cube_3d", line=0, words="", start=28))
    assert not done.errors and not done.skipped
    name, chart, point, cube = (l.settings for l in done.plan.layers)
    assert name.text == "Ana Cruz\nDiver" and chart.text == "Tea 4\nCoffee 9" and (chart.x, chart.y) == (defaults("chart_rows").get("x", 0.5), defaults("chart_rows").get("y", 0.5))
    assert point.text == "Here" and cube.kind == "cube_3d"
    view = make_view(done.plan, {"v": item(duration=36)}, lambda _: (), {})
    assert "“Ana Cruz / Diver”" in view.text and "3 texts on titles" in summary(view)
    own = done.plan.changed(layers=(done.plan.layers[0].model_copy(update={"settings": EffectSettings(kind="model_3d", media_id="v")}),))
    assert "secret" not in make_view(own, {"v": item("secret", duration=36)}, lambda _: (), {}).text


def test_the_ai_knows_what_every_kind_of_text_is():
    rules = kinds_with_words()
    assert all(k.id in rules for k in KINDS.values() if "text" in k.knobs) and "name_bar (name, then what they do)" in rules and rules in SYSTEM


def test_what_the_ai_may_not_do_with_effects():
    plan = EditPlan(video=(Clip(id="a", media_id="v", start=0, end=36),))
    for wrong, why in ((ai_effect(strength=2), "strength"), (ai_effect(seconds=0.05), "seconds"), (ai_effect("ticker"), "text"), (ai_effect("title_pop"), "text"), (ai_effect("chat", text="\n".join("abcdefghijklmn")), "12 lines"), (ai_effect("quote", text="a" * 301), "300"), (ai_effect(words="volcano"), "does not have")):
        done = asked(plan, wrong)
        assert len(done.errors) == 1 and why in done.errors[0] and not done.plan.layers
    twice = asked(plan, ai_effect(), ai_effect())
    assert len(twice.plan.layers) == 1 and twice.skipped
    locked = asked(plan.changed(tracks=Tracks(fx=Track(locked=True))), ai_effect())
    assert not locked.plan.layers and "Effects track is locked" in locked.skipped[0]
    for unknown in ("format_disk", "model_3d"):  # and for a 3D file only the user can choose one
        with pytest.raises(ValueError):
            AIEdit.model_validate({"say": "", "edits": [ai_effect(unknown)]})
    assert isinstance(asked(plan, {"op": "transition", "clip": 1, "kind": "heart", "seconds": 0.8, "reason": ""}).plan.layers[0], Transition)
