# ForgeCut

Windows video editor: Python 3.11, PySide6, FFmpeg. The full spec is `docs/SPEC.md`; read the part for the current phase first.

## How the user wants this built
- One phase at a time. After each phase: stop, say exactly what to run and click, and wait for their OK.
- Commit a phase only after they approve it. Never start a later phase early.
- Short explanations, working results.

## Status
- Phase 1 (window, import, preview, save/open): approved.
- Phase 2 (downloader): approved.
- Phase 3 (analysis: transcript, scenes, silences, PC check): in progress.

## Rules that are easy to break
- `forgecut/plan/schema.py` is the only description of an edit. Its docstring explains clip time and finished-video time. Plans are immutable: make a new one.
- FFmpeg arguments are a list, through `core/ffmpeg.py`. Never run code or commands an AI wrote.
- Slow work goes to a background thread and comes back through a Qt signal.
- App data goes in `data/` beside the app, not AppData: the user's C: drive is nearly full. Install with `pip --no-cache-dir`.
- Don't use QProcess, QNetworkAccessManager, or `deleteLater()` on objects tied to Python callbacks: each crashed the app on close. Use a Python thread and a signal, like `downloader/run.py` and `media/importer.py`.
- Downloads are public videos only: never pass yt-dlp cookies, logins or impersonation. Links are rebuilt in `downloader/links.py` first.
- The Update yt-dlp button runs pip. The packaged .exe (Phase 12) has no pip, so it needs another way.
- The preview paints frames itself, because the live view (Phase 8) must draw over it.
- Tests never use the internet: `tests/fake_ytdlp.py` stands in for yt-dlp. In tests, wait with `pause`/`wait` from `tests/test_window.py`. `QTest.qWait` blocks Python's threads.
- Colors and sizes come from `ui/theme.py`. The `ui-ux-pro-max` skill has a `pyside6-qss` section.

Run: `.venv\Scripts\python -m forgecut`. Test: `.venv\Scripts\python -m pytest`.
