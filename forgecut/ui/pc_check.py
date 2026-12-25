"""What this PC can do, and the choices that follow from it. The user can change them."""

import os
import shutil

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QFormLayout, QHBoxLayout, QVBoxLayout

from ..analysis.models import MODELS, SpeechModel, find_model, gpu_folders, recommend, uses_card
from ..core.paths import data_dir, models_dir
from ..core.pc import GB, PC, check_pc, preview_for
from ..core.settings import Settings
from .widgets import Button, file_size, label

PREVIEWS = (("1080", "Sharp (1080p)"), ("720", "Medium (720p)"), ("540", "Light (540p)"))


class Choices:
    """The settings that depend on the PC. Nothing is stored until the user changes something,
    so a better graphics card later also gives a better recommendation."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self.pc: PC = check_pc()
        self.card = uses_card(self.pc)
        self.best_model = recommend(self.pc, self.card)
        self.best_preview = preview_for(self.pc)

    @property
    def model(self) -> SpeechModel:
        return find_model(self._settings.get("speech_model", "")) or self.best_model

    @property
    def preview(self) -> str:
        return self._settings.get("preview_quality") or self.best_preview

    def set_model(self, model_id: str) -> None:
        self._settings.set("speech_model", None if model_id == self.best_model.id else model_id)

    def set_preview(self, quality: str) -> None:
        self._settings.set("preview_quality", None if quality == self.best_preview else quality)


class PCCheck(QDialog):
    changed = Signal()

    def __init__(self, choices: Choices, parent=None):
        super().__init__(parent)
        self.choices = choices
        self.setWindowTitle("PC check")
        self.setMinimumWidth(520)

        facts = QFormLayout()
        facts.setHorizontalSpacing(20)
        facts.setVerticalSpacing(8)
        facts.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self._facts = {}
        for name, value in pc_facts(choices.pc, choices.card):
            self._facts[name] = label(value, wrap=True)
            facts.addRow(label(name, "muted"), self._facts[name])

        self.models = QComboBox()
        self.models.setAccessibleName("Speech model")
        for model in MODELS:
            self.models.addItem(f"{model.name} ({file_size(model.size)}){self._mark(model is choices.best_model)}", model.id)
        self.models.setCurrentIndex(self.models.findData(choices.model.id))
        self.models.currentIndexChanged.connect(self._model_chosen)
        self._about = label(name="hint", wrap=True)

        self.previews = QComboBox()
        self.previews.setAccessibleName("Preview quality")
        for quality, name in PREVIEWS:
            self.previews.addItem(name + self._mark(quality == choices.best_preview), quality)
        self.previews.setCurrentIndex(self.previews.findData(choices.preview))
        self.previews.currentIndexChanged.connect(lambda: self.choices.set_preview(self.previews.currentData()))

        done = Button("Done", primary=True)
        done.clicked.connect(self.accept)
        done.setDefault(True)
        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(done)

        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(8)
        column.addWidget(label("Your PC", "emptyTitle"))
        column.addLayout(facts)
        column.addSpacing(12)
        column.addWidget(label("Speech model", "emptyTitle"))
        column.addWidget(label("Turns speech into words on this PC. Bigger models make fewer mistakes, but take longer.", "hint", wrap=True))
        column.addWidget(self.models)
        column.addWidget(self._about)
        column.addSpacing(12)
        column.addWidget(label("Preview quality", "emptyTitle"))
        column.addWidget(label("For smooth playback while editing. Exports always use full quality. It takes effect with the timeline in Phase 5.", "hint", wrap=True))
        column.addWidget(self.previews)
        column.addSpacing(8)
        column.addLayout(bottom)
        self._describe()

    @staticmethod
    def _mark(best: bool) -> str:
        return " · best for this PC" if best else ""

    def _model_chosen(self) -> None:
        self.choices.set_model(self.models.currentData())
        self._describe()
        self.changed.emit()

    def _describe(self) -> None:
        model = self.choices.model
        self._about.setText(f"{model.about} {'It is on your PC.' if model.ready else 'It downloads once, the first time you analyze a video.'}")

    def showEvent(self, event):
        self._describe()  # it may have been downloaded meanwhile
        for name, value in pc_facts(self.choices.pc, self.choices.card):
            self._facts[name].setText(value)
        super().showEvent(event)


def free_space() -> str:
    text = f"{file_size(shutil.disk_usage(models_dir()).free)} on {data_dir().drive or 'this drive'}"
    windows = os.environ.get("SystemDrive", "C:")
    left = shutil.disk_usage(windows + os.sep).free
    if left < 5 * GB:  # Windows puts memory there when the RAM is full, and speech to text needs up to 3 GB
        text += f"\n{file_size(left)} on {windows}, which is almost full. Restart the PC or free some space if an analysis fails."
    return text


def pc_facts(pc: PC, card: bool) -> list[tuple[str, str]]:
    cards = [c.name + (f", {file_size(c.memory)}" if c.memory else "") for c in pc.cards]
    if card:
        speech = "Graphics card (fast)"
    elif any(c.nvidia for c in pc.cards) and not gpu_folders():
        speech = "Processor. Your NVIDIA card can do it much faster: see “Faster speech” in README.md."
    else:
        speech = "Processor"
    return [
        ("Processor", f"{pc.cpu}, {pc.cores} cores"),
        ("Memory", file_size(pc.memory)),
        ("Graphics", "\n".join(cards) or "Not found"),
        ("Free space", free_space()),
        ("Speech runs on", speech),
    ]
