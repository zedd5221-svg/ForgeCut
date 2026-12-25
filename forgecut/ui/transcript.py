"""The transcript: the spoken words in the order of the edit. Selecting words and pressing Delete
cuts that part out of the video. Removed words stay, crossed out, and can come back."""

from bisect import bisect_right
from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QTextEdit, QVBoxLayout, QWidget

from ..captions.transcript import Spoken, parts_to_bring_back, parts_to_remove, spoken_words
from ..plan.timing import Arrangement
from . import theme
from .commands import Commands
from .widgets import Button, Empty, label

PAUSE = 1.0  # seconds; a longer one starts a new paragraph


class WordText(QTextEdit):
    clicked = Signal(int)  # a place in the text
    delete_pressed = Signal()

    def __init__(self):
        super().__init__(readOnly=True)
        self.setAccessibleName("Transcript")
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.setUndoRedoEnabled(False)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.textCursor().hasSelection():
            self.clicked.emit(self.cursorForPosition(event.position().toPoint()).position())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_pressed.emit()
        else:
            super().keyPressEvent(event)


class Transcript(QStackedWidget):
    analyze_clicked = Signal()

    def __init__(self, commands: Commands, words: Callable[[str], list]):
        """`words` gives the words of a media file, already corrected with the user's dictionary."""
        super().__init__()
        self._do, self._words = commands, words
        self.words: list[Spoken] = []
        self._starts: list[int] = []  # the place of every word in the text
        self._times: list[tuple[float, float, int]] = []  # when the words that play are spoken, in the finished video
        self._stale, self._now = True, -1
        self.text = WordText()
        self.text.clicked.connect(self._clicked)
        self.text.delete_pressed.connect(self.remove)
        self.text.selectionChanged.connect(self._show_buttons)
        self.remove_button = Button("Remove from the video", tip="Cut the selected words out of the video (Del)")
        self.back_button = Button("Bring back", tip="The selected crossed-out words play again")
        self.remove_button.clicked.connect(self.remove)
        self.back_button.clicked.connect(self.bring_back)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.remove_button, 3)
        row.addWidget(self.back_button, 2)
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(label("Select words, then press Delete to cut that part out.", "hint", wrap=True))
        column.addWidget(self.text, 1)
        column.addLayout(row)
        analyze = Button("Analyze", "words", primary=True)
        analyze.clicked.connect(self.analyze_clicked)
        self.addWidget(Empty("words", "No words yet", "Auto Edit writes the spoken words down. Or do only that.", analyze))
        self.addWidget(page)

    def showEvent(self, event):
        super().showEvent(event)
        if self._stale:
            self.refresh()

    def refresh(self) -> None:
        self._stale = not self.isVisible()
        if self._stale:
            return
        words = spoken_words(self._do.plan, self._words)
        order = Arrangement(self._do.plan)
        clips = {clip.id: clip for clip in order.clips}
        self._times = [(clips[w.edit_id].to_out(w.start), clips[w.edit_id].to_out(w.end), n) for n, w in enumerate(words) if w.on]
        if words != self.words:
            self._write(words)
        self.setCurrentIndex(1 if words else 0)
        self._show_buttons()

    def _write(self, words: list[Spoken]) -> None:
        bar, cursor = self.text.verticalScrollBar(), self.text.textCursor()
        place, chosen, same = bar.value(), (cursor.anchor(), cursor.position()), [w.text for w in words] == [w.text for w in self.words]
        self.words, self._starts, self._now = words, [], -1
        plain, gone = QTextCharFormat(), QTextCharFormat()
        plain.setForeground(QColor(theme.TEXT))
        gone.setForeground(QColor(theme.DISABLED))
        gone.setFontStrikeOut(True)
        space = QTextBlockFormat()
        space.setBottomMargin(8)
        space.setLineHeight(125, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        self.text.setUpdatesEnabled(False)
        self.text.blockSignals(True)
        self.text.clear()
        write = QTextCursor(self.text.document())
        write.beginEditBlock()
        write.setBlockFormat(space)
        at, run, last = 0, [], None
        for word in words:
            fresh = last is not None and (word.start - last.end > PAUSE or word.start < last.start or (last.text[-1:] in ".?!" and word.start - last.end > 0.6))
            if last is not None and (fresh or word.on != last.on):
                write.insertText("".join(run), plain if last.on else gone)
                run = []
            if fresh:
                write.insertBlock(space)
                at += 1
            self._starts.append(at)
            run.append(word.text + " ")
            at += len(word.text) + 1
            last = word
        if last:
            write.insertText("".join(run), plain if last.on else gone)
        write.endEditBlock()
        if same and chosen[0] != chosen[1]:  # only crossed out or back: keep what was selected
            cursor = self.text.textCursor()
            cursor.setPosition(min(chosen[0], at))
            cursor.setPosition(min(chosen[1], at), QTextCursor.MoveMode.KeepAnchor)
            self.text.setTextCursor(cursor)
        self.text.blockSignals(False)
        self.text.setUpdatesEnabled(True)
        bar.setValue(place)

    def _word_at(self, place: int) -> int:
        return bisect_right(self._starts, place) - 1

    def chosen(self) -> list[int]:
        """The numbers of the selected words. A word that is only touched counts too."""
        cursor = self.text.textCursor()
        if not cursor.hasSelection() or not self.words:
            return []
        first, last = self._word_at(cursor.selectionStart()), self._word_at(cursor.selectionEnd() - 1)
        first = max(0, first)
        if cursor.selectionStart() >= self._starts[first] + len(self.words[first].text):  # it starts in the space after that word
            first += 1
        return list(range(first, last + 1))

    def _show_buttons(self) -> None:
        chosen = [self.words[n] for n in self.chosen()]
        self.remove_button.setEnabled(any(w.on for w in chosen))
        self.back_button.setEnabled(any(not w.on for w in chosen))

    def remove(self) -> None:
        self._do.remove_words(parts_to_remove(self._do.plan, self.words, self.chosen()))

    def bring_back(self) -> None:
        self._do.bring_back(parts_to_bring_back(self._do.plan, self.words, self.chosen()))

    def _clicked(self, place: int) -> None:
        """Show the moment of this word. A removed one shows the cut it is in."""
        number = self._word_at(place)
        if not 0 <= number < len(self.words):
            return
        word = self.words[number]
        clip = Arrangement(self._do.plan).clip(word.edit_id)
        if clip:
            self._do.go_to.emit(clip.to_out(max(word.start, clip.edit.start)))
        else:
            self._do.jump([word.edit_id])

    def follow(self, seconds: float) -> None:
        """Mark the word that is spoken now."""
        if not self.isVisible() or not self._times:
            return
        place = bisect_right(self._times, seconds + 0.02, key=lambda t: t[0]) - 1
        number = self._times[place][2] if place >= 0 and seconds < self._times[place][1] + 0.3 else -1
        if number == self._now:
            return
        self._now = number
        marks = []
        if number >= 0:
            mark = QTextEdit.ExtraSelection()
            mark.cursor = QTextCursor(self.text.document())
            mark.cursor.setPosition(self._starts[number])
            mark.cursor.setPosition(self._starts[number] + len(self.words[number].text), QTextCursor.MoveMode.KeepAnchor)
            mark.format.setBackground(QColor(theme.ACCENT_SOFT))
            mark.format.setForeground(QColor(theme.ACCENT))
            marks.append(mark)
            box = self.text.cursorRect(mark.cursor)
            if not self.text.underMouse() and not self.text.viewport().rect().adjusted(0, 10, 0, -10).contains(box.center()):
                bar = self.text.verticalScrollBar()
                bar.setValue(bar.value() + box.top() - self.text.viewport().height() // 3)
        self.text.setExtraSelections(marks)
