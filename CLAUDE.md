# ForgeCut

Windows video editor: Python 3.11, PySide6, FFmpeg. The full spec is `docs/SPEC.md`; read the part for the current phase first.

## How the user wants this built
- One phase at a time. After each phase: stop, say exactly what to run and click, and wait for their OK.
- Commit a phase only after they approve it. Never start a later phase early.
- Short explanations, working results.

## Status
- Phase 1 (window, import, preview, save/open): approved.
- Phase 2 (downloader): approved.
- Phase 3 (analysis: transcript, scenes, silences, PC check): approved.
- Phase 4 (Auto Cut, Auto Subtitles, export): approved.
- Phase 5 (timeline, subtitle editor, undo, autosave): approved.
- Phase 6 (Inspector, Edit List, transcript editing, review, problem check, versions, before/after): approved.
- Phase 7 (AI services, keys, AI edits, chat): approved. Never tried with a real service: the user has no key here.
- Phase 8 (live view of the agents, replay): approved.
- Phase 9 (reels, zooms, music, sound effects, sound cleanup, beats): approved.
- Next: Phase 10 (cinematic look, transitions).

## Rules that are easy to break
- `forgecut/plan/schema.py` is the only description of an edit. Its docstring explains clip time and finished-video time. Plans are immutable: make a new one.
- FFmpeg arguments are a list, through `core/ffmpeg.py`. Never run code or commands an AI wrote.
- Slow work goes to a background thread and comes back through a Qt signal.
- App data goes in `data/` beside the app, not AppData: the user's C: drive is nearly full. Install with `pip --no-cache-dir`.
- Don't use QProcess, QNetworkAccessManager, or `deleteLater()` on objects tied to Python callbacks: each crashed the app on close. Use a Python thread and a signal, like `core/process.py` and `media/importer.py`.
- Downloads are public videos only: never pass yt-dlp cookies, logins or impersonation. Links are rebuilt in `downloader/links.py` first.
- The Update yt-dlp button runs pip. The packaged .exe (Phase 12) has no pip, so it needs another way.
- The analysis runs as its own program (`analysis/worker.py`), so it can be stopped and a graphics driver crash can't close the app. The export is one too (`render/worker.py`). The packaged .exe needs a way to start both.
- Speech settings in `analysis/speech.py` were chosen by measuring (words found, word times). Don't change the example text, VAD or context settings without measuring again with every model.
- Layers with a `clip_id` (subtitles, zooms, framing, sound effects) hold source seconds and belong to one Clip or Cut. Music and cleanup have none and use finished-video seconds. `timing.span` gives the place in the finished video for all of them. After any change of the clips, `plan/layers.py` `settle` gives every word to the edit that has its moment now. All edits by hand are in `plan/edits.py` and `captions/edits.py`; the window reaches them only through `ui/commands.py`, which respects locked tracks.
- What the user restores is remembered in `EditPlan.kept`, and Auto Cut spares it. Hand changes are `made_by=MANUAL, locked=True`.
- One rule decides which source frame is shown (`plan/timing.py` `source_time`), for the preview and the export. Subtitles are laid out once (`captions/layout.py`), then drawn by Qt in the preview and by libass in the export.
- The sound card is the clock of the preview (`playback/player.py`). `QAudioSink.error()` must be compared by name.
- `tests/test_edits.py` does thousands of random edits and checks that no moment is lost and every word stays in sync. Run it after every change of the plan code.
- An AI answers only with the JSON of `ai/schema.py`; `ai/apply.py` checks every edit and makes the new plan. `ai/view.py` decides what is sent: never file names. The chat tells the user what is sent, so `summary` must stay complete.
- API keys are only in the Windows Credential Manager (`ai/keys.py`). `core/log.py` removes them from the log. Tests use `MemoryKeys` from `tests/fake_ai.py`, a server on this PC.
- `import anthropic` takes seconds, so it is imported inside the methods that need it.
- Agents change the plan only through the steps of `live/steps.py`. All steps together must give exactly the planned edit, in any order the queue allows. A new type of layer needs an agent, a track and a text there, a page in the Inspector, a row on the timeline and a name in `plan/describe.py`.
- One `render/sound.py` `Mixer` makes the sound for the preview and the export, and one `render/geometry.py` the framing and zooms.
- Faces come from MediaPipe's model, run by OpenCV (`analysis/faces.py`). The packaged .exe must include `forgecut/assets`.
- Music and sound effects come only from folders the user chose (`auto/folders.py`). Never add songs or sounds to the app.
- Qt: a painter's image, font or path must have a name of its own while it is used, or the app can crash. Text needs a QApplication: tests that run a whole `auto_edit` use the `app` fixture.
- C: is nearly full and Windows' page file is on it. A speech model needs up to 3 GB of memory, so never run several at once, also not in tests.
- The user's NVIDIA driver (566) is too old for FFmpeg's `h264_nvenc` (needs 570). Exports must test an encoder before using it, then fall back.
- The preview paints frames itself, because the live view and the handles draw over it.
- Tests never use the internet: `tests/fake_ytdlp.py` stands in for yt-dlp. The window fixture turns the live view off. In tests, wait with `pause`/`wait` from `tests/test_window.py`. `QTest.qWait` blocks Python's threads.
- Colors and sizes come from `ui/theme.py`. The `ui-ux-pro-max` skill has a `pyside6-qss` section.

Run: `.venv\Scripts\python -m forgecut`. Test: `.venv\Scripts\python -m pytest`.
