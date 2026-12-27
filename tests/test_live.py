"""The agents: from one plan to another in real steps, in any order and at any speed, with the user in between."""

import random
from pathlib import Path

import pytest

from forgecut.analysis.result import Analysis, Line, Transcript, Word
from forgecut.auto.subtitles import make_captions
from forgecut.captions.edits import restyle, set_text
from forgecut.captions.look import look_for
from forgecut.coding import make
from forgecut.coding.make import Wishes
from forgecut.documentary import make as documentary
from forgecut.live.queue import Queue
from forgecut.live.run import INSTANT, Run
from forgecut.live.steps import CUTS, Layers, Move, Put, Tune, _Whole, conflict, find_steps, same_edit
from forgecut.plan.describe import TRANSITIONS
from forgecut.plan.edits import bring_back, move, remove_parts, set_clips, split, take_away
from forgecut.plan.effects import set_bars, set_color, transition_at
from forgecut.plan.schema import Agent, Cleanup, Clip, EditPlan, Format, Graphic, FramePoint, MadeBy, Music, MusicSettings, Overlay, Reframe, ReframeSettings, Sound, SoundSettings, Zoom
from forgecut.plan.timing import Arrangement, plays
from forgecut.project.model import MediaItem

from .test_coding import song
from .test_documentary import ground
from .test_edits import WIDE, fits
from .test_look import shown

pytestmark = pytest.mark.usefixtures("app")
KINDS = ("silence", "filler", "boring", "mistake")


def talk(length=60, start=0.0, name="w"):
    """Somebody says a word every half second, in sentences of 5 words."""
    words = [Word(text=f" {name}{n}" + ("." if n % 5 == 4 else ""), start=start + n * 0.5 + 0.1, end=start + n * 0.5 + 0.45, sure=1) for n in range(int((length - start) * 2))]
    return Analysis(transcript=Transcript(language="en", asked="auto", model="base", lines=tuple(Line(words=tuple(words[n : n + 5])) for n in range(0, len(words), 5))))


FOUND = {"m": talk(), "n": talk(20, name="other")}


def whole(length=60, media_id="m"):
    return Clip(media_id=media_id, start=0, end=length, made_by=MadeBy.AUTO)


def titled(plan, style="simple"):
    return plan.changed(layers=tuple(make_captions(plan.video, FOUND, look_for(style, False), lambda texts: len(texts) <= 9, 9)))


def cut_up(plan, dice, count=6):
    for _ in range(count):
        clip = dice.choice([e for e in plan.video if plays(e)])
        at = dice.uniform(clip.start, clip.end)
        plan = remove_parts(plan, [(clip.id, at, at + dice.uniform(0.2, 3))], "x", kind=dice.choice(KINDS), made_by=MadeBy.AI, agent=Agent.CUTTER)
    return plan


def changed(plan, dice):
    """What an AI could make of it."""
    playing = [e for e in plan.video if plays(e)]
    for what in dice.sample(["cut", "back", "move", "speed", "look", "text", "zoom", "graphic", "overlay", "music", "shape", "again", "style"], dice.randint(1, 5)):
        playing = [e for e in plan.video if plays(e)]
        if what == "cut":
            plan = cut_up(plan, dice, 3)
        elif what == "back" and (cuts := [e for e in plan.video if not plays(e)]):
            cut = dice.choice(cuts)
            plan = bring_back(plan, [(cut.id, cut.start, cut.start + dice.uniform(0.3, 2))])
        elif what == "move" and len(playing) > 2:
            plan = move(plan, [dice.choice(playing).id], dice.randrange(len(playing)))
        elif what == "speed":
            plan = set_clips(plan, [dice.choice(playing).id], {dice.choice(["speed", "volume"]): 1.5})
        elif what == "look":
            plan = restyle(plan, {"color": "#00FF00"}, WIDE, fits)
        elif what == "style":
            plan = restyle(plan, {"style": "bold_reel"}, WIDE, fits)
        elif what == "text" and plan.layers:
            line = dice.choice([l for l in plan.layers if l.type == "caption"])
            plan = set_text(plan, [line.id], "something else entirely")
        elif what == "zoom":
            clip = dice.choice(playing)
            plan = plan.changed(layers=(*plan.layers, Zoom(clip_id=clip.id, start=clip.start, end=min(clip.end, clip.start + 1))))
        elif what == "graphic":
            clip = dice.choice(playing)
            plan = plan.changed(layers=(*plan.layers, Graphic(clip_id=clip.id, start=clip.start, end=clip.start + 3, settings={"kind": dice.choice(["behind", "list", "frame"]), "texts": [{"text": "Hello", "at": 0.5}]})))
        elif what == "overlay":
            clip = dice.choice(playing)
            old = [l for l in plan.layers if l.type == "overlay"]
            kept = [l.model_copy(update={"settings": l.settings.model_copy(update={"media_id": "mine"})}) if l in old and dice.random() < 0.5 else l for l in plan.layers]
            plan = plan.changed(layers=(*kept, Overlay(clip_id=clip.id, start=clip.start, end=clip.start + 2, settings={"shows": "Dog", "media_id": dice.choice(["", "photo"])})))
        elif what == "music":
            plan = plan.changed(layers=(*plan.layers, Music(start=0, end=10, settings=MusicSettings(media_id="song"))))
        elif what == "shape":
            plan = plan.changed(format=Format(width=1080, height=1920, fps=30))
        elif what == "again":
            plan = titled(plan)
    return plan


def pairs(count=60):
    for seed in range(count):
        dice = random.Random(seed)
        fresh = EditPlan(video=(whole(),))
        first = titled(cut_up(fresh, dice))
        kind = seed % 4
        if kind == 0:
            yield seed, EditPlan(), first  # Auto Edit of a new file
        elif kind == 1:
            yield seed, fresh, first
        elif kind == 2:
            yield seed, first, changed(first, dice)
        else:
            both = first.changed(video=(*first.video, whole(20, "n")))
            yield seed, first, titled(cut_up(both, dice, 2))


def carried_out(before, after, order=None):
    plan = before
    steps = find_steps(before, after)
    for number in order or range(len(steps)):
        plan = steps[number].do(plan)
        assert plan is not None, steps[number]
    return plan


def finish(run, dice=None, frame=1 / 60, most=40000):
    for _ in range(most):
        if run.finished:
            return run
        run.tick(frame if dice is None else dice.choice([0.001, 0.02, 0.3, 2.0]))
        busy = [run.steps[n] for n in run.queue.busy.values()]
        assert not any(conflict(a, b) for i, a in enumerate(busy) for b in busy[i + 1 :])  # two agents never change the same item
    raise AssertionError("it never ended")


def make_run(before, after, **more):
    box = [before]
    run = Run(before, after, lambda: box[0], lambda plan: box.__setitem__(0, plan), **more)
    run.box = box
    return run


# The steps


def test_steps_lead_from_every_plan_to_every_other():
    whole_ones = 0
    for seed, before, after in pairs(80):
        steps = find_steps(before, after)
        whole_ones += any(isinstance(s, _Whole) for s in steps)
        assert same_edit(carried_out(before, after), after), seed
        assert find_steps(after, after) == []
    assert whole_ones <= 2  # nearly always in real pieces


def test_the_order_does_not_matter():
    """Any order the queue allows gives the same video."""
    for seed, before, after in pairs(40):
        dice, steps = random.Random(seed), find_steps(before, after)
        queue, plan = Queue(steps), before
        while queue.open:
            free = [n for n in queue.open if queue.blocked_by(n) is None]
            number = dice.choice(free)
            plan = steps[number].do(plan)
            assert plan is not None
            queue.finish(number)
        assert same_edit(plan, after), seed


def test_the_agents_say_what_they_do():
    before = EditPlan(video=(whole(),))
    after = titled(remove_parts(before, [(before.video[0].id, 5, 6.8)], "x", kind="silence"))
    steps = find_steps(before, after)
    assert steps[0].text == "Removing 1.8 s of silence" and steps[0].agent == Agent.CUTTER and isinstance(steps[0], Put)
    assert steps[1].text == "Typing “w0 w1 w2 w3 w4.”" and all(isinstance(s, Layers) and s.agent == Agent.SUBTITLE for s in steps[1:])
    spot = steps[0].spot(before)
    assert (spot.track, spot.start, spot.end) == ("video", 5, pytest.approx(6.8)) and steps[1].spot(before).track == "subtitles"
    fixed = set_text(after, [after.layers[0].id], "w0 word w2 w3 w4.")
    assert [s.text for s in find_steps(after, fixed)] == ["Correcting “w0 word w2 w3 w4.”"]
    assert [s.text for s in find_steps(after, restyle(after, {"y": 0.3}, WIDE, lambda *_: True))] == [f"Changing the look of {len(after.layers)} subtitles"]
    cut = next(e for e in after.video if e.type == "cut")
    assert find_steps(after, take_away(after, [cut.id]))[0].text == "Bringing back 1.8 s"
    playing = [e.id for e in after.video if plays(e)]
    moves = find_steps(after, move(after, [playing[1]], 0))
    assert len(moves) == 1 and isinstance(moves[0], Move)


# Carrying them out


def test_every_speed_gives_the_same_plan():
    for seed, before, after in pairs(24):
        assert finish(make_run(before, after)).box[0] == after
        assert finish(make_run(before, after, speed=5)).box[0] == after
        assert finish(make_run(before, after, speed=INSTANT)).box[0] == after
        dice = random.Random(seed)
        run = make_run(before, after)
        for _ in range(dice.randint(0, 60)):
            run.tick(dice.uniform(0, 0.3))
        run.skip()
        assert run.finished and run.box[0] == after, seed
        assert len(run.log) == len(run.steps)


def test_agents_work_at_the_same_time():
    before = EditPlan(video=(whole(),))
    run = make_run(before, titled(cut_up(before, random.Random(1), 12)))
    together = 0
    while not run.finished:
        run.tick(1 / 60)
        together += len(run.queue.busy) > 1
    assert together > 60


def test_a_long_edit_does_not_take_forever():
    before = EditPlan(video=(whole(600),))
    after = cut_up(before, random.Random(2), 150)
    run = make_run(before, after)
    seconds = 0
    while not run.finished:
        run.tick(1 / 30)
        seconds += 1 / 30
    assert 20 < seconds < 60 and run.box[0] == after


def test_pause_and_stop():
    before = EditPlan(video=(whole(),))
    after = titled(cut_up(before, random.Random(3), 8))
    run = make_run(before, after)
    while run.progress < 0.4:
        run.tick(1 / 60)
    run.paused, now = True, run.box[0]
    run.tick(5)
    assert run.box[0] == now
    run.paused = False
    run.stop()
    run.tick(5)
    assert run.box[0] == now != after and run.finished and run.stopped
    assert 0 < len(run.log) < len(run.steps)


# The user works at the same time


def test_what_the_user_changes_is_left_alone():
    before = titled(EditPlan(video=(whole(),)))
    clip = before.video[0].id
    after = restyle(remove_parts(before, [(clip, 10, 12), (clip, 30, 33)], "x"), {"y": 0.2}, WIDE, lambda *_: True)
    run = make_run(before, after)
    run.tick(0.2)
    line = next(l for l in before.layers if l.start >= 30)
    run.box[0] = set_text(run.box[0], [line.id], "my own words here now")
    locked = run.user_changed()
    assert next(l for l in locked.layers if l.id == line.id).locked
    run.box[0] = locked
    assert run.user_changed() is None
    finish(run)
    done = run.box[0]
    mine = next(l for l in done.layers if l.id == line.id)
    assert " ".join(w.text for w in mine.settings.words) == "my own words here now" and mine.locked
    cuts = [(e.start, e.end) for e in done.video if e.type == "cut"]
    assert (10, 12) in cuts and (30, 33) not in cuts  # that cut would take the user's subtitle away
    assert any(entry.skipped and "You changed this part" in entry.text for entry in run.log) and done != after


def test_a_changed_clip_is_locked_and_the_rest_goes_on():
    before = EditPlan(video=(Clip(id="a", media_id="m", start=0, end=30), Clip(id="b", media_id="m", start=30, end=60)))
    after = remove_parts(before, [("a", 10, 12), ("b", 40, 42)], "x")
    run = make_run(before, after)
    run.box[0] = set_clips(before, ["b"], {"volume": 0.2})
    run.box[0] = run.user_changed()
    run.skip()
    done = run.box[0]
    assert [(e.start, e.end) for e in done.video if e.type == "cut"] == [(10, 12)]
    assert next(e for e in done.video if e.id == "b").locked and not next(e for e in done.video if e.id == "a").locked


def test_changes_before_the_run_started_count_too():
    """The user can edit while the AI is thinking."""
    before = EditPlan(video=(whole(),))
    clip = before.video[0].id
    after = remove_parts(before, [(clip, 10, 12), (clip, 20, 22)], "x")
    now = split(remove_parts(before, [(clip, 9, 11)], "mine"), clip, 5)
    box = [now]
    run = Run(before, after, lambda: box[0], lambda plan: box.__setitem__(0, plan))
    run.skip()
    cuts = [(e.start, e.end) for e in box[0].video if e.type == "cut"]
    assert cuts == [(9, 11), (20, 22)]


def test_random_work_in_between_never_breaks_anything():
    for seed, before, after in pairs(48):
        dice, run = random.Random(seed), make_run(before, after)
        for _ in range(4):
            for _ in range(dice.randint(1, 80)):
                run.tick(1 / 20)
            plan = run.box[0]
            playing = [e for e in plan.video if plays(e)]
            if not playing:
                continue
            clip = dice.choice(playing)
            run.box[0] = dice.choice([
                lambda: split(plan, clip.id, (clip.start + clip.end) / 2),
                lambda: remove_parts(plan, [(clip.id, clip.start, clip.start + 0.5)], "mine"),
                lambda: set_clips(plan, [clip.id], {"speed": 2}),
                lambda: move(plan, [clip.id], 0),
            ])()  # fmt: skip
            mine = run.user_changed()
            run.box[0] = mine or run.box[0]
        finish(run, dice)
        assert run.box[0].changed() == run.box[0] and Arrangement(run.box[0]).length > 0


def test_things_that_need_the_whole_video_wait_for_the_cuts():
    music = Layers(Agent.SOUND, "Adding the music", (), ((Music(start=0, end=5, settings=MusicSettings(media_id="s")), None),))
    before = EditPlan(video=(whole(),))
    cut = find_steps(before, remove_parts(before, [(before.video[0].id, 1, 2)], "x"))[0]
    assert conflict(cut, music) and music.reads[0][0] == CUTS
    zoom = Layers(Agent.EFFECTS, "Placing a zoom", (), ((Zoom(start=0, end=1.5), "m"),))
    assert not conflict(zoom, music) and conflict(cut, zoom)  # these two can be done at the same time


# Zooms, framing, music and sounds


def reel(plan, dice=None):
    """What Auto Edit adds for a reel."""
    layers = [l for l in plan.layers]
    for edit in plan.video:
        layers.append(Reframe(clip_id=edit.id, start=edit.start, end=edit.end, settings=ReframeSettings(path=(FramePoint(time=edit.start, x=0.4, y=0.5), FramePoint(time=edit.end, x=0.6, y=0.5)))))
    for clip in [e for e in plan.video if plays(e) and e.end - e.start > 1][:4]:
        layers.append(Zoom(clip_id=clip.id, start=clip.start, end=clip.start + 0.8, reason="“w3” is an important word"))
        layers.append(Sound(clip_id=clip.id, start=clip.start, end=clip.start + 0.4, settings=SoundSettings(media_id="pop")))
    layers += [Music(start=0, end=20, settings=MusicSettings(media_id="song")), Cleanup(start=0, end=20)]
    return plan.changed(layers=tuple(layers), format=Format(width=1080, height=1920, fps=30))


def film(plan, dice):
    """What Auto Edit adds for a film: also transitions where only the scene changes, so a clip is divided there."""
    clip = dice.choice([e for e in plan.video if plays(e) and e.end - e.start > 2])
    plan = split(plan, clip.id, dice.uniform(clip.start + 0.5, clip.end - 0.5))
    playing = [e for e in plan.video if plays(e)]
    for edit in dice.sample(playing[1:], min(4, len(playing) - 1)):
        plan, _ = transition_at(plan, edit.id, dice.choice(["crossfade", "whip"]), "start", dice.uniform(0.2, 1), made_by=MadeBy.AUTO, locked=False)
    plan, _ = transition_at(plan, playing[-1].id, "fade_black", "end", 1, made_by=MadeBy.AUTO, locked=False)
    plan, _ = set_color(plan, {"look": "teal_orange", "grain": 0.2}, made_by=MadeBy.AUTO, locked=False)
    plan, _ = set_color(plan, {"look": "moody"}, dice.choice(playing).id, made_by=MadeBy.AUTO, locked=False)
    plan, _ = set_bars(plan, 2.39, made_by=MadeBy.AUTO, locked=False)
    return plan.changed(format=Format(width=1920, height=1080, fps=30), genre={"id": "cinematic", "name": "Cinematic"})


def silent(plan):
    """Without the subtitles: `film` divides clips in the middle of a sentence, which Auto Edit never does."""
    return plan.changed(layers=tuple(l for l in plan.layers if l.type != "caption"))


def test_a_film_in_steps():
    for seed in range(30):
        dice = random.Random(seed)
        fresh = EditPlan(video=(whole(),))
        cut = titled(cut_up(fresh, dice))
        for before, after in ((EditPlan(), film(cut, dice)), (cut, film(cut, dice)), (film(cut, dice), cut), (film(cut, dice), film(titled(cut_up(cut, dice, 2)), dice))):
            steps = find_steps(before, after)
            assert not any(isinstance(s, _Whole) for s in steps)
            assert same_edit(carried_out(before, after), after), seed
            queue, plan = Queue(steps), before
            while queue.open:
                number = dice.choice([n for n in queue.open if queue.blocked_by(n) is None])
                plan = steps[number].do(plan)
                queue.finish(number)
            assert same_edit(silent(plan), silent(after)), seed
            run = finish(make_run(before, after), dice)
            assert run.box[0] == after and not any(e.skipped for e in run.log), seed


def test_what_the_agents_say_about_a_film():
    plan = EditPlan(video=(Clip(id="a", media_id="m", start=0, end=30), Clip(id="b", media_id="m", start=30, end=60)))
    made = film(plan, random.Random(1))
    steps = {s.text: s for s in find_steps(plan, made)}
    passing = next(f"Adding {TRANSITIONS[l.settings.kind]}" for l in made.layers if l.type == "transition")
    assert {"Going for Cinematic", "Making it wide", "Setting the colors", "Adding the black bars", passing} <= steps.keys()
    assert steps["Setting the colors"].agent == Agent.COLOR and steps["Adding the black bars"].spot(plan).track == "look"
    slider = steps["Setting the colors"].slider
    assert (slider.name, slider.was, slider.now) == ("Teal and orange", 0, 1) and steps[passing].slider is None
    darker = [find_steps(a, b)[0].slider for a, b in ((plan, set_color(plan, {"brightness": -0.5})[0]), (set_color(plan, {"brightness": -0.5})[0], plan))]
    assert [(s.name, s.was, s.now) for s in darker] == [("Brightness", 0.5, 0.25), ("Brightness", 0.25, 0.5)]
    spot = steps[passing].spot(plan)
    assert spot.track == "transitions" and spot.start < spot.end <= 61


def test_a_reel_in_steps():
    for seed in range(24):
        dice = random.Random(seed)
        fresh = EditPlan(video=(whole(),))
        cut = titled(cut_up(fresh, dice))
        for before, after in ((EditPlan(), reel(cut)), (cut, reel(cut)), (reel(cut), cut), (reel(cut), reel(titled(cut_up(cut, dice, 2))))):
            assert same_edit(carried_out(before, after), after), seed
            run = finish(make_run(before, after), dice)
            assert same_edit(run.box[0], after) and not any(e.skipped for e in run.log), seed


def test_what_the_agents_say_about_effects():
    cut = titled(cut_up(EditPlan(video=(whole(),)), random.Random(1)))
    steps = find_steps(cut, reel(cut))
    said = [(s.agent, s.text, s.spot(cut).track) for s in steps]
    assert (Agent.DIRECTOR, "Making it a vertical reel") in [s[:2] for s in said] and said.count((Agent.EFFECTS, "Following the face", "effects")) == 1
    assert (Agent.EFFECTS, "Zooming in on “w3”", "effects") in said and (Agent.SOUND, "Adding music under the video", "music") in said
    assert (Agent.SOUND, "Adding a sound effect", "sounds") in said and (Agent.SOUND, "Cleaning up the sound", "voice") in said
    back = [s.text for s in find_steps(reel(cut), cut)]
    assert "Removing the framing" in back and "Back to the shape of the original" in back


# A coding edit and a documentary


def coded(seed=1, place="new", plan=EditPlan(), **wishes):
    made = make.made(song(), Wishes(0.0, 20.0, **wishes), seed)
    return make.put(plan, made, place, Format(width=270, height=480, fps=30))


@pytest.mark.parametrize("place", ("new", "end", "over", "instead"))
def test_a_coding_edit_is_typed_line_by_line(place):
    before = EditPlan() if place == "new" else titled(EditPlan(format=Format(width=270, height=480, fps=30), video=(whole(),)))
    for seed in range(4):
        after, effect = coded(seed, place, before)
        steps = find_steps(before, after)
        assert not any(isinstance(s, _Whole) for s in steps) and same_edit(carried_out(before, after), after)
        typing = [s for s in steps if isinstance(s, Tune) and s.typed]
        lines = next(l for l in after.layers if l.id == effect).settings.code.lines
        assert tuple(line for s in typing for line in s.typed) == lines and 4 < len(typing) <= 26 and all(s.agent == Agent.SUBTITLE for s in typing)
        assert len({s.agent for s in steps}) >= 4
        plan, at = before, []
        for step in steps:
            plan = step.do(plan)
            if step in typing:
                at.append(step.spot(plan).shown)
        assert at == sorted(at) and at[-1] <= Arrangement(plan).length + 0.01 and at[-1] > at[0] + 5  # the preview goes along with the song
        run = finish(make_run(before, after), random.Random(seed))
        assert run.box[0] == after and not any(e.skipped for e in run.log)


def test_the_order_of_a_coding_edit_does_not_matter():
    after, _ = coded(5)
    for seed in range(12):
        dice = random.Random(seed)
        steps = find_steps(EditPlan(), after)
        queue, plan = Queue(steps), EditPlan()
        while queue.open:
            number = next(n for a in dice.sample(list(Agent), len(Agent)) if (n := queue.take(a)) is not None)
            plan = steps[number].do(plan)
            queue.finish(number)
        assert same_edit(plan, after)


def test_another_version_of_a_coding_edit():
    before, effect = coded(1, language="rust", skin="neon")
    now = next(l for l in before.layers if l.id == effect).settings
    said = lambda new: [s.text for s in find_steps(before, make.changed(before, effect, new))]  # noqa: E731
    assert said(now.model_copy(update={"skin": "rose"})) == ["Coloring the code: rose gold"]
    lines = list(now.code.lines)
    lines[2] = lines[2].model_copy(update={"code": "something else"})
    assert said(make.with_lines(now, lines)) == ["Changing 1 line of code"]
    assert said(now.model_copy(update={"font": "Consolas"})) == ["Changing the coding edit"]
    other, _ = coded(9, language="python", skin="ice")
    new = next(l for l in other.layers if l.type == "effect").settings
    after = make.changed(before, effect, new)
    assert said(new)[0] == "Starting again, in Python" and same_edit(carried_out(before, after), after)
    assert finish(make_run(before, after)).box[0] == after


def test_the_user_changes_the_code_while_it_is_typed():
    after, effect = coded(3)
    run = make_run(EditPlan(), after)
    while not any(l.type == "effect" and len(l.settings.code.lines) > 3 for l in run.box[0].layers):
        run.tick(0.1)
    plan = run.box[0]
    mine = next(l for l in plan.layers if l.id == effect)
    first = mine.settings.code.lines[0].model_copy(update={"code": "my own line"})
    settings = make.with_lines(mine.settings, (first, *mine.settings.code.lines[1:])).model_copy(update={"skin": "candy"})
    run.box[0] = plan.changed(layers=tuple(l.model_copy(update={"settings": settings}) if l.id == effect else l for l in plan.layers))
    run.user_changed()
    finish(run)
    done, wanted = (next(l for l in p.layers if l.id == effect).settings for p in (run.box[0], after))
    assert done.skin in ("candy", wanted.skin) and done.code.lines[0].code == "my own line" and done.code.lines[1:] == wanted.code.lines[1:]  # it goes on typing
    run = make_run(EditPlan(), after)
    while not run.box[0].layers:
        run.tick(0.1)
    run.box[0] = run.box[0].changed(layers=())  # it was deleted
    run.user_changed()
    finish(run)
    assert not run.box[0].layers


def test_every_moment_of_the_typing_can_be_seen():
    after, _ = coded(2, shape="rain")
    plan, seen = EditPlan(), []
    item = MediaItem(id="song", path=Path("song.mp3"), kind="audio", duration=40, size=1, modified=1, audio_codec="mp3", sample_rate=44100, channels=2)
    for step in find_steps(EditPlan(), after):
        plan = step.do(plan)
        if plan.layers:
            seen.append(shown(plan, [item], [round(min(step.spot(plan).shown, 19.9) * 30)], plan.format)[0].astype(float).mean())
    assert len(seen) > 8 and min(seen) > 0.05 and seen[-1] > 1


def test_a_documentary_is_made_scene_by_scene():
    _, there = ground()
    wishes = documentary.Wishes(seed=4)
    scenes, design = documentary.scenes_for(there, wishes), documentary.design_of(wishes, there.plan.format)
    after = documentary.put(there.plan, scenes, design, {"pop": ("pop", 0.3), "whoosh": ("whoosh", 0.4)}, "music")
    steps = find_steps(EditPlan(), after)
    made = [s for s in steps if s.agent == Agent.EFFECTS]
    assert steps[0].text == "Putting what is said on the timeline" and len(made) == len([s for s in scenes if s.kind != "speaker"]) and len(made) >= 4
    assert any(len(s.new) > 1 for s in made) and all("“" in s.text for s in made)
    assert [s.new[0][0].start for s in made] == sorted(s.new[0][0].start for s in made)
    plan = EditPlan()
    for step in steps:
        plan = step.do(plan)
        spot = step.spot(plan)
        if step in made:
            assert spot.start < spot.shown < spot.end
    assert finish(make_run(EditPlan(), after), random.Random(1)).box[0] == after
    again = documentary.put(after, scenes[:3], documentary.design_of(documentary.Wishes(seed=8), after.format))
    assert any(s.text.startswith("Removing") and "old scene" in s.text for s in find_steps(after, again))
    assert finish(make_run(after, again)).box[0] == again
    part = next(l for l in after.layers if l.type == "effect" and l.settings.kind != "doc_page")
    other = after.changed(layers=tuple(l.model_copy(update={"settings": l.settings.model_copy(update={"strength": 0.31})}) if l is part else l for l in after.layers))
    assert [s.text.partition(" ")[0] for s in find_steps(after, other)] == ["Changing"] and same_edit(carried_out(after, other), other)  # one part, by hand or by the AI
    fewer = after.changed(layers=tuple(l for l in after.layers if l is not part))
    assert len(find_steps(after, fewer)) == 1 and "old scene" not in find_steps(after, fewer)[0].text and same_edit(carried_out(after, fewer), fewer)
