"""AI settings, the chat, and Auto Edit with an AI, in the real window. The AI is a small web server on this PC."""

import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forgecut.ai import keys
from forgecut.ai.choice import save_choice
from forgecut.ai.provider import AIModel
from forgecut.ai.providers import all_providers
from forgecut.plan.schema import MadeBy
from forgecut.plan.timing import Arrangement
from forgecut.project.store import open_project, save_project
from forgecut.ui.ai_settings import AISettings
from forgecut.ui.chat import ChangeRow, Bubble

from .fake_ai import KEY
from .test_analysis import fake  # noqa: F401
from .test_auto_window import auto, ready  # noqa: F401
from .test_editor_window import spoken  # noqa: F401
from .test_timeline import LEFT, edit  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401


@pytest.fixture
def service(ai, monkeypatch):
    """OpenAI, but on this PC."""
    monkeypatch.setattr(all_providers()["openai"], "base_url", ai.url + "/v1")
    monkeypatch.setattr(all_providers()["custom"], "base_url", ai.url + "/local/v1")
    return ai


def connect(window):  # noqa: F811
    keys.save_key("openai", KEY)
    save_choice(window.settings, "openai", AIModel("model-a", "Model A", False))
    window.assistant.refresh()


@pytest.fixture
def chat(edit, spoken, service):  # noqa: F811
    """Three clips of 0.5 s that say: zero one | (two three) | four five | six seven."""
    connect(edit)
    edit.open_chat()
    pause(0.3)
    return edit.side.chat


def ask(chat, text, *answers):
    chat.fake.answers = list(answers)
    chat.input.setPlainText(text)
    QTest.keyClick(chat.input, Qt.Key.Key_Return)
    wait(lambda: not chat.session.busy)
    pause()


def bubbles(chat):
    return [chat._column.itemAt(n).widget() for n in range(chat._column.count() - 1)]


def cut(line, words="", reason="Not needed"):
    return {"op": "cut", "first": line, "last": line, "words": words, "kind": "off_topic", "reason": reason}


@pytest.fixture(autouse=True)
def with_server(request):
    if "chat" in request.fixturenames:
        request.getfixturevalue("chat").fake = request.getfixturevalue("service")


# Settings


def test_connect_an_ai(window, service):  # noqa: F811
    assert window.side.chat.pages.currentIndex() == window.side.chat.NONE
    dialog = AISettings(window.assistant, window)
    dialog.service.setCurrentIndex(dialog.service.findData("openai"))
    dialog.test.click()
    assert "Paste your API key" in dialog.notice.text() and not service.paths
    assert dialog.key.echoMode() == dialog.key.EchoMode.Password
    dialog.show_key.click()
    assert dialog.key.echoMode() == dialog.key.EchoMode.Normal
    QTest.keyClicks(dialog.key, "wrong-key-99")
    dialog.test.click()
    wait(lambda: dialog.test.isEnabled())
    assert "does not accept this API key" in dialog.notice.text() and dialog.model.count() == 0
    dialog.save.click()
    assert window.assistant.choice is None  # nothing was saved
    dialog.key.clear()
    QTest.keyClicks(dialog.key, KEY)
    dialog.test.click()
    wait(lambda: dialog.test.isEnabled())
    assert "It works. 2 models" in dialog._result.text() and dialog.notice.isHidden()
    dialog.model.setCurrentIndex(1)
    dialog.limit.setValue(50_000)
    dialog.save.click()
    assert window.assistant.choice.model.id == "model-b" and window.assistant.usage.limit == 50_000 and window.side.chat.pages.currentIndex() == window.side.chat.TALKING
    assert KEY not in json.dumps(window.settings.get("ai")) and keys.load_key("openai") == KEY
    again = AISettings(window.assistant, window)
    assert again.service.currentData() == "openai" and again.key.text() == KEY and again.model.currentData().id == "model-b"
    again.forget.click()
    assert keys.load_key("openai") == "" and window.assistant.choice is None and again.key.text() == ""


def test_an_ai_on_this_pc_needs_no_key(window, service):  # noqa: F811
    dialog = AISettings(window.assistant, window)
    assert dialog.url.isHidden()
    dialog.service.setCurrentIndex(dialog.service.findData("custom"))
    assert not dialog.url.isHidden() and dialog.get_key.isHidden() and dialog.url.text() == all_providers()["custom"].base_url
    dialog.test.click()
    wait(lambda: dialog.test.isEnabled())
    assert "It works. 3 models" in dialog._result.text()
    dialog.save.click()
    assert window.assistant.choice.name.endswith("model-a")
    service.close()
    dialog = AISettings(window.assistant, window)
    dialog.test.click()
    wait(lambda: dialog.test.isEnabled())
    assert "Nothing answers at" in dialog.notice.text()


# The chat


def test_ask_for_a_change_and_take_it_back(chat, edit):  # noqa: F811
    before = edit.project.plan
    assert "tokens" in chat.cost.text() and not chat.ideas.isHidden()
    ask(chat, "Remove the last part", {"say": "I removed the end.", "edits": [cut(4)]})
    after = edit.project.plan
    assert len(Arrangement(after).clips) == 2 and edit.editor.undo_label == "AI edit" and edit.project.versions[-1].name == "Before AI edit"
    mine, answer = bubbles(chat)
    assert mine.text.text() == "Remove the last part" and answer.text.text() == "I removed the end."
    rows = answer.findChildren(ChangeRow)
    assert rows and "Off topic" in rows[0].accessibleName() and "Not needed" in rows[0].accessibleName()
    new = next(e for e in after.video if e.made_by == MadeBy.AI)
    assert edit.timeline.canvas.glow and new.id in edit.timeline.canvas.glow
    rows[0].click()
    assert edit.editor.selected == {new.id}
    assert edit.project.extra["tokens"] == 1000 and edit.assistant.usage.used == 1000
    answer.undo.click()
    assert edit.project.plan == before and not edit.timeline.canvas.glow and answer.undo.text() == "Taken back" and not answer.undo.isEnabled()


def test_a_follow_up_knows_what_was_said(chat, edit, service):  # noqa: F811
    ask(chat, "Remove the last part", {"say": "I removed the end.", "edits": [cut(4)]})
    ask(chat, "Now the first one too", {"say": "Done.", "edits": [cut(1, "zero")]})
    sent = service.asked[-1]["messages"][-1]["content"]
    assert "User: Remove the last part" in sent and "You: I removed the end. (You changed: Off topic" in sent and "(x) six seven" in sent
    first, second = [b for b in bubbles(chat) if b.undo]
    assert not first.undo.isEnabled() and second.undo.isEnabled()
    edit.commands.select_all()
    edit.commands.delete()
    assert not second.undo.isEnabled()  # other changes came after it


def test_the_selection_limits_the_instruction(chat, edit, service):  # noqa: F811
    assert chat.chip.isHidden()
    edit.editor.select(["b"])
    assert not chat.chip.isHidden() and "selected item" in chat.chip.text()
    ask(chat, "Remove this and the rest", {"say": "ok", "edits": [cut(3), cut(4)]})
    assert "[selected] four five" in service.asked[-1]["messages"][-1]["content"]
    clips = [c.id for c in Arrangement(edit.project.plan).clips]
    assert clips == ["a", "c"] and any("outside of what you selected" in l.text() for l in bubbles(chat)[-1].findChildren(type(chat.busy.children()[1])))
    edit.editor.select(["a"])
    chat.chip.click()
    assert not edit.editor.selected and chat.chip.isHidden()


def test_locked_items_need_permission(chat, edit):  # noqa: F811
    edit.commands.lock(["c"], True)
    ask(chat, "Remove the last part", {"say": "ok", "edits": [cut(4)]})
    assert len(Arrangement(edit.project.plan).clips) == 3
    chat.unlock.click()
    ask(chat, "Do it anyway", {"say": "ok", "edits": [cut(4)]})
    assert len(Arrangement(edit.project.plan).clips) == 2


def test_problems_and_limits_in_the_chat(chat, edit, service):  # noqa: F811
    ask(chat, "Hi", (401, {"error": {"message": "no"}}))
    assert "does not accept this API key" in bubbles(chat)[-1].text.text()
    ask(chat, "Hi", (429, {"error": {"message": "slow down"}}))
    service.answers = [{"say": "Now it works", "edits": []}]
    next(b for b in bubbles(chat)[-1].findChildren(type(chat.send)) if b.text() == "Try again").click()
    wait(lambda: not chat.session.busy)
    assert bubbles(chat)[-1].text.text() == "Now it works" and not bubbles(chat)[-1].undo
    edit.assistant.usage.set_limit(1100)
    count = len(service.asked)
    ask(chat, "Hi", {"say": "x", "edits": []})
    assert len(service.asked) == count and "of your limit for this month" in bubbles(chat)[-1].text.text()


def test_stop_and_edits_made_while_waiting(chat, edit, service):  # noqa: F811
    service.answers = [{"say": "Late", "edits": [cut(4)]}]
    service.wait.clear()
    chat.ask("Remove the last part")
    wait(lambda: service.asked)
    assert not chat.busy.isHidden() and not chat.send.isEnabled()
    chat.stop.click()
    service.wait.set()
    pause(0.4)
    assert chat.busy.isHidden() and len(Arrangement(edit.project.plan).clips) == 3 and len(bubbles(chat)) == 1


def test_what_is_sent_can_be_read_first(chat, edit, service):  # noqa: F811
    chat.input.setPlainText("Make it shorter")
    chat.show_sent()
    window = next(w for w in chat.children() if w.isWidgetType() and w.windowTitle() == "What is sent")
    text = window.findChild(type(chat.input).__mro__[1]).toPlainText()
    assert "zero one" in text and "Make it shorter" in text and "normal's" not in text and not service.asked
    window.accept()


def test_small_pictures_go_only_to_models_that_see(chat, edit, service):  # noqa: F811
    assert chat.pictures.isHidden()
    save_choice(edit.settings, "openai", AIModel("model-b", "Model B", True))
    edit.assistant.refresh()
    assert not chat.pictures.isHidden()
    ask(chat, "Hi", {"say": "ok", "edits": []})
    assert isinstance(service.asked[-1]["messages"][-1]["content"], str)
    chat.pictures.click()
    ask(chat, "Hi", {"say": "ok", "edits": []})
    parts = service.asked[-1]["messages"][-1]["content"]
    assert [p["type"] for p in parts] == ["text", "image_url"] and "PICTURES" in parts[0]["text"]


def test_the_chat_is_saved_with_the_project(chat, edit, tmp_path):  # noqa: F811
    ask(chat, "Remove the last part", {"say": "I removed the end.", "edits": [cut(4)]})
    save_project(edit.project, tmp_path / "talk.forgecut")
    assert KEY.encode() not in (tmp_path / "talk.forgecut").read_bytes()
    edit.new_project() if not edit.project.dirty else None
    edit._use(open_project(tmp_path / "talk.forgecut"))
    assert [b.text.text() for b in bubbles(chat)] == ["Remove the last part", "I removed the end."] and not any(b.undo for b in bubbles(chat))


# Auto Edit


def test_auto_edit_with_an_ai(ready, service):  # noqa: F811
    ready.open_auto_edit()
    assert not ready.auto.best.isEnabled() and not ready.auto._connect.isHidden()
    ready.auto.close()
    connect(ready)
    service.answers = [{"say": "Only the goodbye", "edits": [cut(1, reason="Just a greeting")]}]
    dialog = auto(ready, best=True)
    assert dialog.pages.currentIndex() == dialog.DONE and dialog._ai_told.isHidden()
    plan = ready.project.plan
    mine = [e for e in plan.video if e.type == "cut" and e.made_by == MadeBy.AI]
    assert [c.reason for c in mine] == ["Just a greeting"] and not mine[0].locked and any(e.type == "cut" and e.made_by == MadeBy.AUTO for e in plan.video)
    assert [" ".join(w.text for w in l.settings.words) for l in plan.layers if Arrangement(plan).clip(l.clip_id)] == ["Bye"]
    assert ready.project.extra["tokens"] == 1000 and len(service.asked) == 1


def test_auto_edit_goes_on_when_the_ai_fails(ready, service):  # noqa: F811
    connect(ready)
    service.answers = [(402, {"error": {"message": "no credits"}})]
    dialog = auto(ready, best=True)
    assert dialog.pages.currentIndex() == dialog.DONE and "no credits left" in dialog._ai_told.text() and ready.project.plan.video
    assert not any(e.made_by == MadeBy.AI for e in ready.project.plan.video)
