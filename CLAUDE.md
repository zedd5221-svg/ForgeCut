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

## Rules that are easy to break
- `forgecut/plan/schema.py` is the only description of an edit. Its docstring explains clip time and finished-video time. Plans are immutable: make a new one.
- FFmpeg arguments are a list, through `core/ffmpeg.py`. Never run code or commands an AI wrote.
- Slow work goes to a background thread and comes back through a Qt signal.
- App data goes in `data/` beside the app, not AppData: the user's C: drive is nearly full. Install with `pip --no-cache-dir`.
- Don't use QProcess, QNetworkAccessManager, or `deleteLater()` on objects tied to Python callbacks: each crashed the app on close. Use a Python thread and a signal, like `core/process.py` and `media/importer.py`.
- Downloads are public videos only: never pass yt-dlp cookies, logins or impersonation. Links are rebuilt in `downloader/links.py` first.
- The Update yt-dlp button runs pip. The packaged .exe (Phase 12) has no pip, so it needs another way.
- The analysis runs as its own program (`analysis/worker.py`), so it can be stopped and a graphics driver crash can't close the app. The packaged .exe needs a way to start it too.
- Speech settings in `analysis/speech.py` were chosen by measuring (words found, word times). Don't change the example text, VAD or context settings without measuring again with every model.
- Beats, motion and sampled frames from the spec's analysis list are not done yet: they come with the phases that use them (4, 7, 9). Preview quality is only stored so far; the preview copies come in Phase 5.
- C: is nearly full and Windows' page file is on it. A speech model needs up to 3 GB of memory, so never run several at once, also not in tests.
- The user's NVIDIA driver (566) is too old for FFmpeg's `h264_nvenc` (needs 570). Exports must test an encoder before using it, then fall back.
- The preview paints frames itself, because the live view (Phase 8) must draw over it.
- Tests never use the internet: `tests/fake_ytdlp.py` stands in for yt-dlp. In tests, wait with `pause`/`wait` from `tests/test_window.py`. `QTest.qWait` blocks Python's threads.
- Colors and sizes come from `ui/theme.py`. The `ui-ux-pro-max` skill has a `pyside6-qss` section.

Run: `.venv\Scripts\python -m forgecut`. Test: `.venv\Scripts\python -m pytest`.
