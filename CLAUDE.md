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
- Phase 7 (AI services, keys, AI edits, chat): approved. The user connected a Claude key on 2026-12-25, but that account has no credits, so no real answer was ever seen.
- Phase 8 (live view of the agents, replay): approved.
- Phase 9 (reels, zooms, music, sound effects, sound cleanup, beats): approved.
- Phase 10 (cinematic look, transitions, genre picker with 6 genres): approved.
- Paper Collage (7th genre: paper graphics, person cut out, small subtitles), asked for by the user with a YouTube short as the example: approved. Only the style is copied, never the footage or artwork of the example.
- Overlays (pictures of what is said, with stand-ins that the user replaces), asked for by the user for every genre that suits them: approved.
- Many more effects (157 effects, 46 transitions, more looks and movements of overlays) with sliders, and saving your own, asked for by the user: approved.
- Movement and Fusion, asked for by the user: marks on settings with a graph, time remap with frame generation and motion blur, Transform X Y Z, the Layers panel with blend modes, the Fusion panel: approved.
- Resources panel (folders, stars, colors, notes, kept pieces of an edit, a shelf for every project), titles, motion graphics and 3D (72 new effects, 229 in all, and 3D files of the user), asked for by the user: approved.
- Coding edits (the words of a song typed as code, in time with the singing, each one different), asked for by the user with a TikTok as the example: committed together with the documentary, which needs its code. The user has not said yet whether it is good. Tried only with a made-up test song, never with a real one. Only the style is copied.
- Documentary (a text, a sound or a video becomes an explainer video with maps, charts, printed pictures, a voice and music, all made on this PC without an AI service), asked for by the user with a playlist of Vox as the example: approved ("put the documentary on the project so any user who downloads this will be able to use the template and add their own"). Only the style is copied: never the footage, artwork, logo or name of the example.
- Templates of the documentary (8 in the app, the user's own, files to share) and a button that downloads the natural voices, asked for by the user in the same message: approved. The full download of the voices from the internet was never run, only from a server on this PC.
- Next: the other genres of the spec, when the user asks for them. Then Phase 11.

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
- One rule decides which source frame is shown (`plan/timing.py` `source_time`), for the preview and the export. Its `TIE` settles the case where a picture starts exactly on the edge: never compare such a time without it. Subtitles are laid out once (`captions/layout.py`), then drawn by Qt in the preview and by libass in the export.
- The sound card is the clock of the preview (`playback/player.py`). `QAudioSink.error()` must be compared by name.
- `tests/test_edits.py` does thousands of random edits and checks that no moment is lost and every word stays in sync. Run it after every change of the plan code.
- An AI answers only with the JSON of `ai/schema.py`; `ai/apply.py` checks every edit and makes the new plan. `ai/view.py` decides what is sent: never file names. The chat tells the user what is sent, so `summary` must stay complete.
- API keys are only in the Windows Credential Manager (`ai/keys.py`). `core/log.py` removes them from the log. Tests use `MemoryKeys` from `tests/fake_ai.py`, a server on this PC.
- `import anthropic` takes seconds, so it is imported inside the methods that need it.
- Agents change the plan only through the steps of `live/steps.py`. All steps together must give exactly the planned edit, in any order the queue allows. A new type of layer needs an agent, a track and a text there, a page in the Inspector, a row on the timeline and a name in `plan/describe.py`.
- One `render/sound.py` `Mixer` makes the sound for the preview and the export, and one `render/geometry.py` the framing and zooms. `render/look.py` and `render/colors.py` do the same for transitions, colors, grain and black bars.
- A transition starts at the edge of its clip (source seconds), and its length is in finished-video seconds. It never changes the length of the video. `timing.passage_of` gives its place. Colors and bars of the whole video end at `WHOLE`.
- An effect or transition is one function with a line of settings in `forgecut/fx` (`@effect`, `@passing`). That line gives the names of its sliders, its normal settings and its group, and the browser, menus, Inspector, AI and tests take it from there. It gets a uint8 BGR picture that it must not change, sizes are shares of the short side, and chance comes from `dice(seed, step)`, so the preview and the export are the same. `tests/test_fx.py` checks every one, and every slider.
- In a plan, the track `effects` is zooms and framing (shown as "Zooms"), and `fx` is the video effects (shown as "Effects").
- A setting that changes has a `Curve` with `Mark`s in `settings.curves` (`plan/curves.py`). The marks of a clip hold source seconds, those of a layer count from its start (`curves.in_source`). Read settings for a moment with `curves.settled`, never directly. Only what is in `MOVES` can have marks.
- The speed of a clip can be a curve. `Placed.to_source` and `to_out` know it: never calculate with `settings.speed` yourself.
- `render/warp.py` decides which pictures of the file a remapped clip shows and makes new ones, `render/motion.py` finds the movement (optical flow of OpenCV). Both are used by the preview and the export.
- `plan/stack.py` has the order of all layers. `level` is only set when the user moved one. Blend modes are in `fx/blend.py`.
- A Fusion effect is an `Effect` with a `comp` (`Comp`: boxes and lines). `fusion/editing.py` changes it, `fusion/draw.py` draws it, `fusion/kinds.py` describes the boxes, `fusion/ready.py` has the ready-made ones. Its files count in `media_ids`, and its sounds go through `render/sound.py`. Own ones are saved without files.
- Anything new in the lower part of the window goes into `ui/bottom.py`. The main window is built inside `theme.styled_once()`, or it opens three times slower.
- The left panel is `ui/library.py`, its data is `project/resources.py`: folders, tags and `Thing`s (kept pieces and notes) are in `project.extra["resources"]`, and what is always there is in `data/resources`. A file from there gets into a project only through `MainWindow._ours`. Everything dragged from the panel comes in through `commands.fetch`, so a new place to drop on must use that. `plan/pieces.py` takes a piece out of an edit and puts it back.
- Titles, motion graphics and 3D are effects of the groups in `fx/kinds.py` `DRAWN`. Their text can have several lines, and the label of the knob says what each line is: the AI is told the same (`ai/schema.py` `kinds_with_words`). The user hears in `summary` that these words are sent.
- A coding edit is one effect of the kind `coding` with a `CodeSong` in `settings.code`, whose times are seconds in the file of the song. `timing.songs_of` tells where the song plays, so the code follows it through every cut; where it doesn't play, there is no code. `coding/make.py` makes one and puts it in an edit, `write.py` writes the lines, `typed.py` says when each letter comes, `camera.py` and `draw.py` make the picture. `tests/test_coding.py` checks that no word is lost and that each comes when it is sung: run it after every change there.
- What differs between coding edits comes from the seed and `make.remembered` (the last six), never from `random` alone: the same seed gives the same edit. What the user chose is in `Wishes`.
- A song is listened to by the analysis with `Job.song` (`analysis/singing.py`, `lyrics.py`). Words that the user gave are fitted to the singing, and are `Analysis.lyrics`. The words and the title of a coding edit never go to the AI, into the log, or into saved effects. Tests and examples use words of our own, never lyrics of real songs.
- A documentary is an ordinary plan (`documentary/`): `facts.py` finds places, years, numbers, people and quotes in a sentence by rules (English and Tagalog), `director.py` chooses a `Scene` for every `Beat` and gives its `Part`s, and `make.py` makes a layer of each one. Its layers are known by their reason, which begins with `REASON`. There is never a black moment: a page begins before the one below it ends. Chance comes only from the seed of `Wishes`.
- `captions/shown.py` `on_picture` hides subtitles while a scene of `SAYS_IT` has the same words, and gives them the color that can be read on the page. The subtitles in the plan stay as they are.
- The voice (`documentary/voice.py`: Kokoro with onnxruntime, espeak for the sounds of the letters) runs only in its own program, `documentary/speak.py`. It knows when each word is said, and saves that as a transcript with the model `READ`, so what it read is never listened to. A text without these files is read by Windows. espeak is GPL 3: the packaged .exe must ship it as a file of its own with its license.
- The voices are not in the repository (GPL, 124 MB). `documentary/getting.py` downloads them when the user presses the button: three pinned files, checked by `core/fetch.py`, which the speech models use too. Somebody who just downloaded ForgeCut has no voices, no speech model and an empty `data`: try every change of the documentary like that too.
- A template of a documentary is one JSON file (`documentary/template.py`), so a new one in `documentary/templates` needs no code. The user's own are in `data/documentaries`. What it shares with `Wishes` is in `STYLE`; a new setting of the look goes into both, into `FINE`, into `_make_finer` in `ui/documentary.py`, and into `design_of`. Files come from anywhere: they hold only choices, never names of files, and every value is checked. The pictures of the cards are painted from the example text by `documentary/sample.py`.
- The strong color can be any color of the user: on a page use `seen_on(strong, ground)` in `director.py`, so it can be read.
- The map (`world/atlas.py`, `view.py`) has its data in `assets/world`, made by `tools/build_world.py` from Natural Earth. A place that also means something else belongs in `MEANS_ELSE` of `facts.py`. The packaged .exe must include `assets/world` and `documentary/templates`.
- The effects of the documentary are the group `story` (`fx/documentary.py`, `fx/maps.py`). A new kind of scene needs a name in `KINDS`, a score, a text and parts in `director.py`, and a hint in `ui/documentary.py`.
- 3D is drawn by `space/render.py` with OpenCV and numpy, no graphics card: `mesh.py` makes shapes and letters, `skins.py` the materials, `models.py` reads the user's files. Those files can come from anywhere: read only numbers and pictures, open only files in the folder of the model, check every limit, and give a `ModelError`. `tests/test_space.py` tries damaged ones. Change `WAY` when models are read in another way.
- An effect that shows a file has it in `media_id`; `settings.files()` gives all files of an effect, also those in a Fusion effect.
- An effect without a `clip_id` is over the whole video. Effects that need the person are drawn before the paper graphics and overlays, the others after them, and all below the subtitles (`render/look.py`).
- `auto/fx.py` decides where Auto Edit puts effects: what fits a word (`SAID`), then strong moments. It never picks one that flashes more than `SAFE_FLASHES` times in a second, and no effect may do so with its normal settings.
- The user's own effects are in `data/effects` (`fx/store.py`). `fx/tryout.py` gives the seconds of the user's video in the browser.
- How overlays come, go and move is in `graphics/moves.py`, and their frames are in `graphics/frames.py`.
- No transition where the person is cut out on paper (`auto/edit.py` `_hard_cuts_on_paper`): it would go through the person only.
- A genre is one JSON file in `forgecut/genres/presets`, so a new one needs no code. The user's own are in `data/genres`, and .cube files in `data/looks`. The packaged .exe must include the presets.
- The moving samples of the genre cards are painted by `genres/sample.py`. Never use real clips. A new genre names its scenes in `sample`; `tests/test_genres_window.py` checks that every genre looks different.
- What the user sets by hand wins over the genre: `Options` holds both, and `with_genre` leaves locked edits alone.
- Faces come from MediaPipe's model, run by OpenCV (`analysis/faces.py`), and so does the cut-out person (`render/person.py`). The packaged .exe must include `forgecut/assets`.
- A graphic (paper) starts in source seconds, its length is in finished-video seconds, and the times of its texts count from its start. `timing.pages_of` says which one is seen; there is never more than one. `graphics/layout.py` places the pieces, `graphics/stage.py` draws them for the preview and the export, `auto/graphics.py` decides where they go. The words on them are always words of the speaker.
- Everything on the paper is painted by `graphics/paper.py`. It uses Qt for text, so the export program needs a QGuiApplication.
- An overlay is a file of the user (picture or clip, kind `image` or `video`) or, without a `media_id`, a stand-in drawn by `graphics/overlays.py`. `auto/things.py` holds the words that can be seen (English and Tagalog), and `auto/overlays.py` decides what is shown, when, and where nothing else is. Overlays are placed last. Never add pictures to the app: stand-ins use the emoji font of Windows, which tests can't see.
- Overlays replaced by the user are locked, and `same_thing` finds the other stand-ins of that word. The window asks for a file through `commands.file_wanted`. Stand-ins are in the list of problems, but never counted as one, and never stop an export.
- Pictures are not analyzed and can't be clips of the video track. Names of files never go to the AI, also not as the text of an overlay.
- `CaptionSettings` style `small_words` colors the words with `Word.strong`, not the spoken one.
- Music, sound effects and pictures come only from the project and folders the user chose (`auto/folders.py`: `Wanted`, `Found`, and `OwnFiles` for the AI). Never add songs, sounds or photos of others to the app. What ForgeCut makes itself with numpy (`documentary/sounds.py`) is fine.
- Qt: a painter's image, font or path must have a name of its own while it is used, or the app can crash. Text needs a QApplication: tests that run a whole `auto_edit` use the `app` fixture.
- C: is nearly full and Windows' page file is on it. A speech model needs up to 3 GB of memory, so never run several at once, also not in tests.
- The user's NVIDIA driver (566) is too old for FFmpeg's `h264_nvenc` (needs 570). Exports must test an encoder before using it, then fall back.
- The preview paints frames itself, because the live view and the handles draw over it.
- Tests write to `data/tests`, not to C: (`tests/conftest.py`): on a full drive the app makes no copies, and tests fail. A check with its own `FORGECUT_DATA` has no speech model, and starts to download 1.5 GB as soon as it has to listen: give it a saved transcript.
- `QTest.keyClicks` ends Python without a word at letters such as ñ: use `setText`.
- Tests never use the internet: `tests/fake_ytdlp.py` stands in for yt-dlp. The window fixture turns the live view off. In tests, wait with `pause`/`wait` from `tests/test_window.py`. `QTest.qWait` blocks Python's threads.
- Colors and sizes come from `ui/theme.py`. The `ui-ux-pro-max` skill has a `pyside6-qss` section.

Run: `.venv\Scripts\python -m forgecut`. Test: `.venv\Scripts\python -m pytest`.
