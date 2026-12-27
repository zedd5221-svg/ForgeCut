"""The Extras menu: shorts, many videos, templates, the style of a reel, the brand, the texts of a post, and the thumbnail.
Each window is made when it is first opened."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from ..captions.edits import restyle
from ..captions.layout import fits
from ..core.shelf import ShelfError
from ..extras.brand import branded, load, open_kit
from ..extras.making import Maker
from ..extras.post import about, saved
from ..extras.shorts import Moment
from ..extras.style import STYLES, Style, from_edit
from ..extras.thumbnail import Design
from ..genres.store import all_genres, resolve
from ..plan.brand import apart, has_brand
from ..plan.schema import CleanupSettings, Clip, EditPlan, MadeBy
from ..plan.timing import Arrangement, format_of
from ..project.model import MediaItem
from .analysis import ready
from .auto_edit import Target
from .batch import BatchWindow
from .brand import BrandWindow
from .post import PostWindow
from .reference import ReferenceWindow
from .shorts import ShortsWindow
from .styles import StylesWindow
from .thumbnail import ThumbnailWindow

if TYPE_CHECKING:
    from .main_window import MainWindow


class Extras:
    def __init__(self, main: MainWindow):
        self._main = main
        self.maker = Maker(main.analyzer, ready, main)
        self.shorts: ShortsWindow | None = None
        self.batch: BatchWindow | None = None
        self.styles: StylesWindow | None = None
        self.reference: ReferenceWindow | None = None
        self.brand: BrandWindow | None = None
        self.post: PostWindow | None = None
        self.thumbnail: ThumbnailWindow | None = None

    def fill(self, menu) -> None:
        for text, slot in (
            ("&Shorts from a long video…", self.open_shorts), ("&Many videos at once…", self.open_batch), (None, None),
            ("Style &templates…", self.open_styles), ("The style of a &reel you like…", self.open_reference), ("My &brand…", self.open_brand), (None, None),
            ("Titles, &caption and hashtags…", self.open_post), ("Thumb&nail…", self.open_thumbnail),
        ):  # fmt: skip
            self._main._action(menu, text, None, slot) if text else menu.addSeparator()

    def close(self) -> None:
        self.maker.close()
        for window in (self.shorts, self.batch, self.styles, self.reference, self.brand, self.post, self.thumbnail):
            if window:
                window.forget_work()
                window.hide()

    def _pause(self) -> None:
        self._main.live.finish()
        self._main.preview.pause()

    # Many videos

    def open_shorts(self, item: MediaItem | None = None) -> None:
        """Of this file, or of the selected one."""
        main = self._main
        now = item or main.preview.item
        item = now if now and now.kind == "video" else next((i for i in main.project.media if i.kind == "video"), None)
        if item is None or (item := main._ours(item)) is None:
            main.library.notice.show_text("Import a long video first, then open this.")
            return
        if gone := main._missing_files((item.id,)):
            main.library.notice.show_text(f"{gone[0]} was not found. Select it and choose Locate file.")
            return
        self._pause()
        if self.shorts is None:
            self.shorts = ShortsWindow(main.settings, main.assistant, main.analyzer, self.maker, lambda: main.choices.model, lambda: main.choices.card, main)
            self.shorts.play_wanted.connect(self._play_moment)
            self.shorts.edit_wanted.connect(self._edit_moment)
        self.shorts.open_for(item)

    def _play_moment(self, item: MediaItem, moment: Moment) -> None:
        main = self._main
        if item.id not in main._media():
            return
        main.live.finish()
        main.library.select(item.id)
        main.preview.play_file(moment.start, moment.end)

    def _edit_moment(self, item: MediaItem, moment: Moment) -> None:
        """It becomes the edit of the project. What was there stays as a version."""
        main = self._main
        if (item := main._ours(item)) is None:
            return
        self._pause()
        if self.shorts:
            self.shorts.hide()
        if main.project.plan.video:
            main.editor.keep_version("Before the short", auto=True)
        part = EditPlan(video=(Clip(media_id=item.id, start=moment.start, end=moment.end, made_by=MadeBy.AUTO),))
        main.editor.apply(part, "short")
        main.preview.show_mode(True)
        main._start_auto(Target(part, {item.id: item}))
        if main.auto.shape != "reel" and main.auto.isVisible():
            main.auto._go_to_shape("reel")

    def open_batch(self, style: Style | None = None) -> None:
        main = self._main
        if self.batch is None:
            self.batch = BatchWindow(main.settings, self.maker, lambda: main.choices.model, lambda: main.choices.card, main)
            self.batch.open_wanted.connect(main.open_path)
        self.batch.open_for(style)

    # Templates

    def _style_now(self) -> Style | None:
        plan = self._main.project.plan
        if not Arrangement(plan).clips:
            return None
        media, asked = self._main._media(), self._main.settings.get("auto_edit", {})
        style = from_edit(plan, resolve(plan.genre, all_genres()), format_of(plan, media.get))
        # A video without silences or without sound has nothing to cut or to clean. That is not a choice of the user.
        if not style.cut and asked.get("cut", True):
            style = style.model_copy(update={"cut": True})
        if style.cleanup is None and asked.get("clean", True) and not any(media[m].has_audio for m in {e.media_id for e in plan.video} if m in media):
            style = style.model_copy(update={"cleanup": CleanupSettings()})
        return style

    def open_styles(self) -> None:
        self._pause()
        if self.styles is None:
            self.styles = StylesWindow(self._main)
            self.styles.use_wanted.connect(self.use_style)
            self.styles.batch_wanted.connect(self.open_batch)
            self.styles.reference_wanted.connect(self._reference_from_styles)
        self.styles.open_for(self._style_now())

    def _reference_from_styles(self) -> None:
        self.styles.hide()
        self.open_reference()

    def use_style(self, style: Style) -> None:
        """Auto Edit opens with everything from the template. The user presses the button."""
        self._main.open_auto_edit()
        if self._main.auto.isVisible():
            self._main.auto.use_style(style)

    def open_reference(self) -> None:
        self._pause()
        if self.reference is None:
            self.reference = ReferenceWindow(self._main.analyzer, self._main)
            self.reference.saved.connect(self._keep_reference)
        self.reference.open_for(self._can_edit())

    def _can_edit(self) -> bool:
        main = self._main
        return bool(main.project.plan.video) or bool(main.preview.item and main.preview.item.plays)

    def _keep_reference(self, style: Style, name: str, use: bool) -> None:
        try:
            made = STYLES.save(style, name, style.about)
        except ShelfError as e:
            self._main.library.notice.show_text(str(e))
            return
        if use:
            self.use_style(made)
        else:
            self.open_styles()
            self.styles.load(made.id)

    # The brand

    def open_brand(self) -> None:
        self._pause()
        main = self._main
        if self.brand is None:
            self.brand = BrandWindow(main)
            self.brand.put_on.connect(self.put_brand_on)
            self.brand.taken_off.connect(self.take_brand_off)
            self.brand.changed.connect(main.auto.show_brand)
        plan = main.project.plan
        shape = format_of(plan, main._media().get)
        self.brand.open_for(shape.height > shape.width, bool(plan.video), has_brand(plan))

    def put_brand_on(self) -> None:
        main, known = self._main, list(self._main.project.media)
        self.brand.on.setEnabled(False)

        def then(kit, problem: str) -> None:
            self.brand.on.setEnabled(True)
            if problem:
                self.brand.notice.show_text(problem)
                return
            plan, media = main.project.plan, main._media()
            if not plan.video:
                return
            after = branded(plan, media | {i.id: i for i in kit.items}, kit)
            if kit.brand.look and not plan.tracks.subtitles.locked:
                after = restyle(after, kit.brand.look, format_of(after, media.get), fits)
            if after == plan:
                self.brand.notice.show_text("This edit has your brand already.")
                return
            self.brand.hide()
            main._add_files([i for i in kit.items if i.id in after.media_ids()])
            main._carry_out(plan, after, "Your brand", main._auto_done)

        self.brand.run(lambda *_: open_kit(load(), known), then)

    def take_brand_off(self) -> None:
        main = self._main
        plan = main.project.plan
        after, _ = apart(plan)
        if after.format is not None and after.format == format_of(after.changed(format=None), main._media().get):
            after = after.changed(format=None)
        if after != plan:
            self.brand.hide()
            main._carry_out(plan, after, "Without your brand", main._auto_done)

    # The post and the thumbnail

    def _has_video(self) -> bool:
        main = self._main
        if not Arrangement(main.project.plan).clips:
            main.library.notice.show_text("Make an edit first, then open this.")
            return False
        self._pause()
        return True

    def open_post(self) -> None:
        main = self._main
        if not self._has_video():
            return
        if self.post is None:
            self.post = PostWindow(main.assistant, main)
            self.post.changed.connect(lambda one: main.editor.remember("post", one.model_dump(mode="json")))
            self.post.settings_wanted.connect(main.open_ai_settings)
        plan = main.project.plan
        found = {m: main.analyzer.result(m) for m in {e.media_id for e in plan.video}}
        fixes = {k.lower(): v for k, v in main.settings.get("dictionary", {}).items()}
        self.post.open_for(about(plan, found, lambda text: fixes.get(text.strip().lower(), text)), saved(main.project.extra))

    def open_thumbnail(self) -> None:
        main = self._main
        if not self._has_video():
            return
        plan = main.project.plan
        if gone := main._missing_files(plan.media_ids()):
            main.library.notice.show_text(f"{gone[0]} was not found. Select it and choose Locate file.")
            return
        if self.thumbnail is None:
            self.thumbnail = ThumbnailWindow(main)
            self.thumbnail.designed.connect(self._keep_design)
        brand = load()
        self.thumbnail.open_for(plan, main._media(), main.preview.edit_position, self._design(brand), brand)

    def _design(self, brand) -> Design:
        """The one of this project, or else the look that was used last, or else the look of the brand."""
        main = self._main
        for known in (main.project.extra.get("thumbnail"), main.settings.get("thumbnail", None)):
            if known:
                try:
                    return Design.model_validate(known)
                except ValidationError:
                    pass
        return Design(**({"font": brand.font} if brand.font else {}) | ({"accent": brand.accent} if brand.accent else {}))

    def _keep_design(self, design: Design) -> None:
        main = self._main
        if design.text.strip() or "thumbnail" in main.project.extra:
            main.editor.remember("thumbnail", design.model_dump(mode="json"))
            main.settings.set("thumbnail", design.model_dump(mode="json", exclude={"text", "x", "y"}))
