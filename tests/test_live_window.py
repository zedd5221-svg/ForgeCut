"""The live view in the window: the agents, their controls, and a user who works at the same time."""

import cv2
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from forgecut.captions.edits import set_text
from forgecut.live.run import INSTANT, Worker
from forgecut.plan.edits import delete, remove_parts, set_clips
from forgecut.plan.effects import set_bars, set_color, transition_at
from forgecut.plan.schema import Agent, Clip, EditPlan, Music, MusicSettings, Zoom
from forgecut.plan.timing import Arrangement
from forgecut.project.model import Project
from forgecut.ui.activity import ActivityPanel
from forgecut.ui.replay import ReplayWindow

from .test_ai_window import ask, chat, connect, cut, service, with_server  # noqa: F401
from .test_auto_window import auto, fake, ready  # noqa: F401
from .test_coding_window import listens  # noqa: F401
from .test_documentary_window import made, no_windows_voices, opened  # noqa: F401
from .test_editor_window import spoken  # noqa: F401
from .test_timeline import edit, spot  # noqa: F401
from .test_window import pause, wait, window  # noqa: F401


@pytest.fixture
def live(edit):  # noqa: F811
    edit.settings.set("live", True)
    edit.settings.set("live_calm", False)
    edit.live.set_speed(1.0)
    return edit


def planned(window):  # noqa: F811
    """Something for the Cutter and something for the Subtitle agent."""
    plan = window.project.plan
    line = next(l for l in plan.layers if l.start > 1)
    return delete(set_text(plan, [line.id], "goodbye my friend"), ["b"])


def go(window, after, label="AI edit"):  # noqa: F811
    window.told_of = []
    before = window.project.plan
    window._carry_out(before, after, label, window.told_of.append)
    return before


def test_the_agents_do_the_work_one_step_at_a_time(live):
    after = planned(live)
    before = go(live, after)
    assert live.live.busy and live.project.plan == before and live._left.currentWidget() is live.activity
    wait(lambda: len(live.overlay.pointers) == 2)
    cutter = next(p for p in live.overlay.pointers if p.agent == Agent.CUTTER)
    assert cutter.text.startswith("Removing") and not live.overlay.isHidden()
    assert live.childAt(QPoint(round(cutter.x), round(cutter.y))) is not live.overlay  # the mouse goes through it
    x = cutter.x
    pause(0.15)
    assert next(p for p in live.overlay.pointers if p.agent == Agent.CUTTER).x != x
    wait(lambda: live.told_of)
    assert live.project.plan == after and live.told_of[0].finished and live.overlay.isHidden()
    assert [entry.agent for entry in live.live.run.log].count(Agent.CUTTER) == 1 and live.activity.log.rows.rowCount() == 2
    assert live.editor.undo_label == "AI edit"
    live.editor.undo()
    assert live.project.plan == before and live.editor.undo_label == "test"


def test_every_cursor_is_where_the_change_is(live):
    go(live, planned(live))
    wait(lambda: any(w.state == "working" for w in live.live.run.workers))
    worker = next(w for w in live.live.run.workers if w.state == "working")
    pointer = next(p for p in live.overlay.pointers if p.agent == worker.agent)
    canvas, place = live.timeline.canvas, live.live.run.spot_of(worker)
    left = canvas.viewport().mapTo(live, QPoint(round(canvas._x(place.start)), 0)).x()
    right = canvas.viewport().mapTo(live, QPoint(round(canvas._x(place.end)), 0)).x()
    assert left - 8 <= pointer.x <= right + 8 and pointer.target is not None
    row = canvas.rows["subtitles" if worker.agent == Agent.SUBTITLE else "video"]
    top = canvas.viewport().mapTo(live, row.topLeft().toPoint()).y()
    assert top <= pointer.y <= top + row.height()


def test_the_agents_make_a_film(live):
    """Transitions, colors and black bars: every cursor is on the row that changes, and the slider moves to the real value."""
    plan = live.project.plan
    first, second = [e.id for e in plan.video if e.type == "clip"][:2]
    after, _ = transition_at(plan, second, "crossfade", made_by="auto", locked=False)
    after, _ = set_color(after, {"look": "teal_orange", "intensity": 0.8}, made_by="auto", locked=False)
    after, _ = set_color(after, {"contrast": 0.5}, first, made_by="auto", locked=False)
    after = set_bars(after, 2.39, made_by="auto", locked=False)[0].changed(genre={"id": "cinematic", "name": "Cinematic"})
    go(live, after, "Change the genre")
    seen, sliders = {}, {}
    canvas = live.timeline.canvas

    def ended():
        for one in live.overlay.pointers:
            if one.press:
                seen[one.text] = one.agent, canvas.viewport().mapFrom(live, QPoint(round(one.x), round(one.y))).y()
                if one.slider:
                    sliders.setdefault(one.slider[0], []).append(one.slider[1])
        return live.told_of

    wait(ended)
    assert live.project.plan == after and {"Setting the colors", "Adding Crossfade", "Adding the black bars", "Going for Cinematic"} <= seen.keys()
    for text, row in (("Setting the colors", "look"), ("Adding the black bars", "look"), ("Adding Crossfade", "transitions")):
        agent, y = seen[text]
        assert canvas.rows[row].top() <= y <= canvas.rows[row].bottom() and agent == (Agent.EFFECTS if row == "transitions" else Agent.COLOR)
    assert sliders["Teal and orange"] == sorted(sliders["Teal and orange"]) and 0 < sliders["Teal and orange"][-1] <= 0.8 and sliders["Contrast"][-1] <= 0.75


def test_pause_speed_skip_and_stop(live):
    after = planned(live)
    before = go(live, after)
    live.activity.pause.click()
    pause(0.1)
    here = [(p.x, p.y) for p in live.overlay.pointers]
    pause(0.3)
    assert live.live.paused and live.activity.pause.text() == "Resume" and [(p.x, p.y) for p in live.overlay.pointers] == here
    live.activity.pause.click()
    live.activity.speeds.button(2).click()
    assert live.live.run.speed == 5 and live.settings.get("live_speed") == 5
    live.activity.skip.click()
    assert live.project.plan == after and live.told_of and not live.live.busy
    live.editor.undo()
    live.live.set_speed(2.0)
    go(live, after)
    wait(lambda: len(live.live.run.log) == 1)
    live.activity.stop.click()
    stopped = live.project.plan
    assert stopped not in (before, after) and live.told_of[0].stopped and "Stopped after 1 edit" in live.activity.status.text()
    live.editor.undo()
    assert live.project.plan == before


def test_instant_and_without_the_live_view_give_the_same(live):
    after = planned(live)
    live.live.set_speed(INSTANT)
    go(live, after)
    assert live.project.plan == after and live.told_of and live.overlay.isHidden() and len(live.live.run.log) == 2
    live.editor.undo()
    live.live.set_on(False)
    live._show_library()
    go(live, after)
    assert live.project.plan == after and live._left.currentWidget() is live.library


def test_reduced_motion_shows_highlights_only(live):
    live.live.set_calm(True)
    go(live, planned(live))
    wait(lambda: any(p.press for p in live.overlay.pointers))
    assert all(not p.cursor for p in live.overlay.pointers) and any(p.target for p in live.overlay.pointers)


def test_the_user_works_at_the_same_time(live):
    """What the user touches stays as it is, and is locked. Undo takes that back first, then the whole run."""
    after = planned(live)
    before = go(live, after)
    wait(lambda: live.overlay.pointers)
    live.editor.apply(set_clips(live.project.plan, ["b"], {"volume": 0.3}), "volume")
    mine = next(e for e in live.project.plan.video if e.id == "b")
    assert mine.locked and live.live.busy
    wait(lambda: live.told_of)
    done = live.project.plan
    b = next(e for e in done.video if e.id == "b")
    assert b.enabled and b.type == "clip" and b.settings.volume == 0.3 and done != after
    assert any(l.settings.words[0].text == "goodbye" for l in done.layers)  # the other agent went on
    assert any(e.skipped for e in live.live.run.log) and any(e.agent is None for e in live.live.run.log)
    live.editor.undo()
    assert live.project.plan == before


def test_undo_during_a_run(live):
    after = planned(live)
    before = go(live, after)
    live.editor.apply(set_clips(before, ["b"], {"volume": 0.3}), "volume")
    live.editor.undo()  # only what the user did
    assert live.live.busy and next(e for e in live.project.plan.video if e.id == "b").settings.volume == 1
    live.live.skip()
    assert live.project.plan == after
    live.editor.undo()
    go(live, after)
    wait(lambda: len(live.live.run.log) == 1)
    live.editor.undo()  # nothing of the user: the whole run
    assert live.project.plan == before and not live.live.busy and live.editor.undo_label == "test" and live.told_of[0].stopped


def test_a_drag_is_not_disturbed(live, monkeypatch):
    go(live, planned(live))
    monkeypatch.setattr("forgecut.ui.live.QApplication.mouseButtons", lambda: Qt.MouseButton.LeftButton)
    pause(0.1)
    plan = live.project.plan
    pause(1.4)
    assert live.project.plan is plan and live.live.busy
    monkeypatch.undo()
    wait(lambda: live.told_of)


def test_follow_and_the_log(live):
    go(live, planned(live))
    rows = live.activity._rows
    assert live.live.follow == Agent.CUTTER and rows[Agent.CUTTER].follow.isChecked()
    rows[Agent.SUBTITLE].follow.click()
    assert live.live.follow == Agent.SUBTITLE and not rows[Agent.CUTTER].follow.isChecked()
    live.timeline.canvas.seek.emit(0.2)
    assert live.live.follow is None
    wait(lambda: live.told_of)
    entry = next(e for e in live.live.run.log if e.agent == Agent.SUBTITLE)
    live.activity.entry_clicked.emit(entry)
    line = next(l for l in live.project.plan.layers if l.id in live.editor.selected)
    assert line.settings.words[0].text == "goodbye"


def test_the_checker_goes_to_the_problems(live):
    live.settings.set("live_speed", 5)
    plan = live.project.plan
    late = plan.changed(layers=tuple(l.model_copy(update={"settings": l.settings.model_copy(update={"size": 0.2, "y": 0.99})}) for l in plan.layers))
    live._carry_out(plan, late, "Auto Edit", live._auto_done)
    wait(lambda: live.live.check is not None)
    wait(lambda: not live.live.moving)
    seen = [e for e in live.live.run.log if e.agent == Agent.CHECKER]
    problems = live.side.edits.problems.problems
    assert seen and (not problems or seen[0].text == problems[0].title) and Agent.CHECKER in live.activity._rows


def test_nothing_in_the_panel_is_squeezed(live):
    """With a long result there is no room for the agents and the list. When they are finished, the list is what stays."""
    go(live, planned(live))
    wait(lambda: live.told_of and not live.live.moving)
    panel = live.activity
    panel.can_go_again, panel.result = True, "What came out of it, with a lot of words. " * 9
    for high in (1000, 700, 560, 460):
        panel.setFixedHeight(high)
        panel.refresh()
        pause(0.05)
        rows = [r for r in panel._rows.values() if r.isVisibleTo(panel)]
        assert all(r.height() >= r.minimumSizeHint().height() for r in rows) and (rows or panel.log.isVisibleTo(panel) or high < 500), high


def test_a_long_edit_stays_quick(live):
    """100 cuts: the window must stay quick, and nothing is lost."""
    media = live.project.media[0].id
    clip = Clip(id="long", media_id=media, start=0, end=2)
    before = EditPlan(video=(clip,))
    live.editor.apply(before, "long")
    after = remove_parts(before, [("long", n * 0.018 + 0.01, n * 0.018 + 0.016) for n in range(100)], "x")
    live.live.set_speed(5.0)
    go(live, after)
    wait(lambda: live.told_of, 20)
    assert live.project.plan == after


def test_other_things_wait_for_no_agent(live):
    """Export, saving and another project need the finished edit."""
    after = planned(live)
    go(live, after)
    live.open_auto_edit()
    assert not live.live.busy and live.project.plan == after
    live.auto.close()
    live.editor.undo()
    go(live, after)
    live._use(Project())
    assert not live.live.busy and live.live.run is None and not live.project.plan.video and live._left.currentWidget() is live.library


# Auto Edit and the chat


def test_auto_edit_in_the_live_view(ready):  # noqa: F811
    ready.live.set_on(True)
    ready.live.set_speed(5.0)
    dialog = auto(ready)
    assert dialog.isHidden() and ready.live.run is not None
    wait(lambda: not ready.live.busy)
    assert ready.project.plan == ready.live.run.after and ready.preview.editing and "→" in ready.activity.status.text()
    assert ready.live.run.log[0].agent == Agent.DIRECTOR and ready.editor.undo_label == "Auto Edit"
    ready.activity.again.click()
    assert not ready.auto.isHidden() and not ready.project.plan.video


def test_the_chat_in_the_live_view(chat, live, service):  # noqa: F811
    service.wait.clear()
    service.answers = [{"say": "I removed the end.", "edits": [cut(4)]}]
    chat.input.setPlainText("Remove the last part")
    QTest.keyClick(chat.input, Qt.Key.Key_Return)
    wait(lambda: live.live.thinking)
    assert [p.agent for p in live.overlay.pointers] == [Agent.DIRECTOR] and "Director is thinking" in live.activity.status.text()
    assert live.live.run is None  # nothing is shown that isn't there
    live.editor.apply(set_clips(live.project.plan, ["a"], {"volume": 0.5}), "volume")  # the user goes on meanwhile
    service.wait.set()
    wait(lambda: live.live.run is not None and live.live.run.finished)
    assert not live.live.thinking and len(Arrangement(live.project.plan).clips) == 2
    assert next(e for e in live.project.plan.video if e.id == "a").settings.volume == 0.5  # and that stays
    live.editor.undo()
    assert len(Arrangement(live.project.plan).clips) == 3 and live.editor.undo_label == "volume"


def test_team_mode_shows_its_price(chat, live, service):  # noqa: F811
    live.live.set_on(False)
    chat.input.setPlainText("Remove the last part")
    pause(0.4)
    one = live.assistant.estimate(chat._ask_about("Remove the last part"))
    live.assistant.set_team(True)
    pause(0.4)
    assert live.assistant.estimate(chat._ask_about("Remove the last part")) > 1.8 * one and "5 requests" in chat.cost.text()
    ask(chat, "Remove the last part", {"say": "Done.", "edits": [cut(4)]}, {"say": "", "edits": []})
    assert len(service.asked) == 5 and len(Arrangement(live.project.plan).clips) == 2


# The replay


def test_replay_and_its_video(live, tmp_path):
    after = planned(live)
    live.live.set_speed(INSTANT)
    go(live, after)
    plan = live.project.plan
    live.replay()
    window = live.findChildren(ReplayWindow)[-1]  # noqa: F811
    window.speeds.button(2).click()
    wait(lambda: window.stage.finished)
    assert window.stage.plan == after and window.view.image.width() == 1280 and live.project.plan is plan
    window.record(live.project.media[0].path)
    assert window.recorder is None and "your own videos" in window.note.text()  # the original is never touched
    out = tmp_path / "behind & scenes.mp4"
    window.record(out)
    wait(lambda: window.recorder is None, 20)
    video = cv2.VideoCapture(str(out))
    assert video.get(cv2.CAP_PROP_FRAME_WIDTH) == 1280 and 45 < video.get(cv2.CAP_PROP_FRAME_COUNT) < 200
    video.release()
    window.record(tmp_path / "other.mp4")
    window.cancel.click()
    wait(lambda: window.recorder is None, 20)
    assert not list(tmp_path.glob("other*"))
    window.close()


# Zooms, framing and sound


def test_the_agents_fit_into_a_low_window(live):
    panel = ActivityPanel(live.live)
    five = [Worker(a, 2, 5, state="") for a in (Agent.DIRECTOR, Agent.CUTTER, Agent.SUBTITLE, Agent.EFFECTS, Agent.SOUND)]
    panel._show_agents(five, "")
    panel.controls.setVisible(True)
    seen = []
    for height in (640, 480, 400):
        panel.resize(300, height)
        panel.show()
        pause(0.05)
        rows = list(panel._rows.values())
        assert panel.height() == height and all(r.height() >= r.minimumSizeHint().height() for r in rows)
        seen.append((not rows[0].task.isHidden(), not panel.log.isHidden()))
    assert seen == [(True, True), (False, True), (False, False)]


def test_all_rows_are_there_while_the_agents_work(live):
    after = planned(live)
    clip = Arrangement(after).clips[0].edit
    after = after.changed(layers=(*after.layers, Zoom(clip_id=clip.id, start=clip.start, end=clip.start + 0.5, reason="“word” is important"), Music(start=0, end=2, settings=MusicSettings(media_id=clip.media_id))))
    before = live.timeline.minimumHeight()
    live.live.set_speed(1.0)
    go(live, after)
    assert "music" in live.timeline.canvas.rows and "effects" in live.timeline.canvas.rows and live.timeline.minimumHeight() == before + 2 * 28
    live.live.skip()
    wait(lambda: live.told_of)
    assert {l.type for l in live.project.plan.layers} >= {"zoom", "music"}


# The coding edit and the documentary


def follow_it(window):  # noqa: F811
    """What the cursors said and where the preview went, until it is done."""
    said, places = set(), []
    go_to = window.live._go_to
    window.live._go_to = lambda at: (places.append(at), go_to(at))
    try:
        while window.live.moving:
            said |= {(p.agent, p.text.partition(" ")[0]) for p in window.overlay.pointers}
            pause(0.02)
    finally:
        window.live._go_to = go_to
    return said, places


def test_the_cursors_type_the_coding_edit(window, clips, listens):  # noqa: F811
    window.import_media([clips / "song.mp3"])
    wait(lambda: window.project.media)
    window.open_coding()
    wait(lambda: window.coding.now is not None)
    wanted = window.coding.now
    window.settings.set("live", True)
    window.settings.set("live_calm", False)
    window.live.set_speed(5.0)
    window.coding.use.click()
    assert window.live.moving and not window.coding.isVisible() and window._left.currentWidget() is window.activity and not window.project.plan.video
    wait(lambda: any(l.type == "effect" for l in window.project.plan.layers))
    assert next(l for l in window.project.plan.layers if l.type == "effect").settings.code.lines != wanted.code.lines  # not all at once
    said, places = follow_it(window)
    code = next(l for l in window.project.plan.layers if l.type == "effect")
    assert code.settings == wanted and (Agent.SUBTITLE, "Typing") in said and len({agent for agent, _ in said}) >= 3 and places == sorted(places)
    assert window.editor.undo_label == "coding edit" and window.editor.selected == {code.id} and "coding edit is on the timeline" in window.activity._status()
    assert window._ran.title == "coding edit" and window._ran.steps
    window.commands.code_wanted.emit(code.id, True)  # another one, from the Inspector
    assert window.live.moving
    window.live.skip()
    assert window.editor.undo_label == "another coding edit" and len(window.project.plan.layers) == 1
    window.editor.undo()
    window.editor.undo()
    assert not window.project.plan.video and not window.project.plan.layers


def test_the_cursors_make_the_documentary(window, made):  # noqa: F811
    scenes = len(made.now.scenes)
    window.settings.set("live", True)
    window.settings.set("live_calm", False)
    window.live.set_speed(5.0)
    made.use.click()
    assert window.live.moving and not made.isVisible() and window.live.follow == Agent.EFFECTS and not window.project.plan.layers
    said, places = follow_it(window)
    entries = [e for e in window.live.run.log if e.agent == Agent.EFFECTS]
    assert len(entries) == scenes and any(e.text.startswith("Chapter title: “The sea") for e in entries) and places == sorted(places) and len(places) > 2
    assert {Agent.EFFECTS, Agent.SUBTITLE, Agent.SOUND} <= {agent for agent, _ in said}
    assert window.editor.undo_label == "documentary" and "documentary is on the timeline" in window.activity._status()
    window.replay()
    replay = window.findChildren(ReplayWindow)[-1]
    replay.speeds.button(2).click()
    wait(lambda: replay.stage.finished, 30)
    assert replay.stage.plan == window.project.plan
    replay.close()
    window.editor.undo()
    assert not window.project.plan.video and not window.project.plan.layers
