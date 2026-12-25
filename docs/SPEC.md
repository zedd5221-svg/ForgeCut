Build me a Windows desktop app in Python called "ForgeCut": an AI video editor. The user imports or downloads a video, picks a genre, clicks "Auto Edit", and watches AI agents edit it live on the timeline with automatic cuts, effects, and subtitles. Every automatic edit is visible on a timeline, so the user can fix any mistake by hand. They can add their own AI API key for smarter edits and ask for changes by chat.

HOW I WANT YOU TO WORK
- Build ONE phase at a time. After each phase, stop, tell me exactly what to run and click to test it, and wait for my OK.
- Keep explanations short. Show me working results instead of long text.
- Before Phase 1, check that Python and FFmpeg are installed and help me install what is missing, one step at a time.
- Use git and commit after every phase that I approve, so we can go back if something breaks.

TECH STACK
- Python 3.11 or 3.12, PySide6 (UI), FFmpeg/ffprobe (cutting, effects, rendering)
- yt-dlp (downloads), faster-whisper (local speech-to-text with word timestamps)
- PySceneDetect (scene cuts), OpenCV + MediaPipe (face tracking), librosa (music beats)
- ASS subtitles rendered by FFmpeg/libass (animated captions)
- pydantic (validating AI output), keyring (API key storage), SQLite (projects/settings)

CORE DESIGN (important)
The AI never edits the video file directly. The flow is:
1. Analyze locally: transcript with timestamps, scene cuts, silences, loudness, beats, and a few sampled frames. Save the results so the same video is never analyzed twice.
2. Send that data plus the user's instruction to the selected AI.
3. The AI returns ONLY a JSON edit plan matching a pydantic schema: clips (source, start, end), order, speed, crop/reframe, zooms, transitions, captions, color look, music, sound effects, volume.
4. Validate the plan. If it is invalid, send the errors back to the AI, with a maximum of 2 retries.
5. FFmpeg renders the plan. Never execute code or shell commands written by the AI.
If the chosen model cannot accept images, use the transcript and scene data only.

One edit plan for everything:
- Local edits, AI edits, and manual edits all change this same edit plan. The timeline, the edit list, the preview, and the export all read from it, so they always match.
- Every edit in the plan has: a unique ID, type, start and end time, settings, who made it (Auto, AI, or Manual), which agent made it, a short reason, on/off, and locked/unlocked.

FEATURE 1: ONE-CLICK AUTO EDIT (main feature, highest priority)
A big "Auto Edit" button that needs no typing. Choosing a genre first is optional. It runs three steps, each with its own on/off switch.

Auto Cut
- Remove silences, long pauses, filler words ("um", "uh", "ano" when used as filler), repeated takes, and mistakes.
- With an AI key: also keep the best parts and drop boring or off-topic parts.
- Never cut in the middle of a word. Leave about 0.1 seconds of padding around speech.
- Strength: Light, Normal, Aggressive.
- Target length: 15/30/60/90 seconds, or keep full length.
- If there is no speech, cut using scene changes, motion, and music beats.

Auto Effects
- Punch-in zooms on important words, transitions only where the scene changes, color look, plus music and sound effects from the user's own folders.
- The style comes from the chosen genre (Feature 3). If no genre is chosen, use a simple Clean style.
- Maximum of one strong effect every 2-3 seconds.

Auto Subtitles
- Word-level timing, recalculated AFTER the cuts so it always matches the audio.
- Auto-detect the language. Support English, Tagalog, and mixed Taglish.
- Optional translation, for example Tagalog speech with English subtitles (needs an AI key).
- Styles: word-by-word highlight, bold reel, simple bottom, cinematic.
- User can change font, size, color, outline, and position.
- Maximum of 2 lines, inside the safe area, not covering the face.
- Custom dictionary for names and words that are often misheard.
- Export burned in, as a separate .srt file, or both.

After Auto Edit
- Show original length, new length, and number of cuts.
- Open the result in the manual editor (Feature 2) with a "Review edits" button.
- With no API key or internet, silence cutting, basic effects, and subtitles must still work.

FEATURE 2: MANUAL EDITOR (the user can see and fix every edit)
Nothing the app does may be hidden. Every cut, zoom, transition, subtitle, color, music, and sound edit must be visible, selectable, and editable by hand.

Screen layout
- Dark, clean, modern UI
- Left: media library. Center: video preview. Right: tabs for Inspector, Edit List, and AI Chat. Bottom: full-width timeline.
- Import by button or drag and drop

Multi-track timeline
- Separate tracks, each with its own color: Video, Effects and Zooms, Transitions, Subtitles, Voice (with waveform), Music (with waveform and beat marks), Sound Effects.
- Each track has hide, mute, and lock buttons.
- Time ruler, playhead, zoom in/out, fit to screen, and scrolling.
- Snap to cuts, words, beats, and the playhead. Hold Alt to turn snapping off.
- Drag to move, drag the edges to trim, split at the playhead, reorder, duplicate, copy/paste, and delete.
- Select several items at once and move, delete, or turn them off together.
- Frame-by-frame stepping for exact cuts.
- Show removed parts as thin faded blocks between clips. Click one to preview it, restore all of it, or drag its edge to restore only part of it.
- When a clip is moved, trimmed, or restored, its subtitles, zooms, and sound effects must move with it and stay in sync.

Inspector (settings of the selected item)
- Clip: start, end, speed, volume, crop, position, scale, rotation
- Zoom/effect: type, strength, start, end, focus point that can be dragged on the preview
- Transition: type and length
- Subtitle: text, timing for each word, font, size, color, position, and "apply this style to all"
- Audio: volume, fade in, fade out, amount of music lowering
- Color: look, intensity, brightness, contrast, saturation, temperature
- Every change shows in the preview quickly, and each setting has a reset button.

Edit List (every edit in one table)
- One row per edit: time, type, short description, made by (Auto, AI, or Manual), and reason, for example "Removed 2.1s silence".
- Click a row to jump to that moment and select it on the timeline.
- Each row has on/off, edit, lock, and delete.
- Filter by type and by who made it. Search by text.
- "Turn off all" for one type, for example all zooms.

Subtitle and transcript editor
- Subtitle list: click a line to jump there, fix the text, change the timing, split, merge, add, or delete lines.
- Find and replace for a word that was misheard many times.
- Transcript view: select words and press Delete to cut that part from the video. Removed words appear crossed out and can be restored.

Review mode and problem checker
- "Review edits" plays about 2 seconds around each edit, one by one, with Keep, Fix, and Remove buttons.
- "Check for problems" lists possible errors and jumps to each one when clicked: cut inside a word, subtitle out of sync, overlapping subtitles, text outside the safe area or covering a face, low-confidence words, black or frozen frames, very short clips, sudden volume jumps, missing files.

Protecting the user's work
- Manual edits are locked automatically. AI chat and Auto Edit must not change locked items unless the user allows it.
- Running Auto Edit again asks first: "Keep my manual edits" (default) or "Start over".
- Unlimited undo/redo for the session, including AI edits.
- Version history: save a named version, and automatically save one before every Auto Edit or AI edit. The user can preview and restore any version.
- Before/after preview toggle.
- Autosave every minute and recover the project after a crash.
- Never modify the original video files.

Performance and shortcuts
- Use low-resolution proxy files so playback is smooth. Full quality is used only on export.
- Re-render only the part that changed, not the whole preview.
- Space to play, J/K/L for playback, Left/Right for one frame, S to split, Delete, Ctrl+C/V, Ctrl+Z, Ctrl+Y, Ctrl+S, + and - to zoom the timeline.

FEATURE 3: GENRE PICKER (the user chooses what type of video they want)
Gallery
- A visual gallery of genre cards. Each card has a name, a one-line description, and a short looping sample that plays on hover.
- Make the samples inside the app from simple generated or royalty-free footage. Do not use clips from real movies or creators.
- Search, favorites, and recently used.

Genres to include
- Social: Vlog, Hype Reel, Comedy/Meme, Motivational, Storytime
- Film: Cinematic, Action, Horror/Thriller, Romance, Drama, Documentary, Retro/VHS
- Topic: Travel, Food, Gaming, Sports, Fashion/Beauty, Music Video, Event/Wedding
- Work and school: Tutorial, Podcast/Interview, Product Ad, School Project

What a genre controls
- Cut speed, zoom style, transitions, color look, subtitle style, music mood, sound effects, and pacing from start to end.
- Example: Horror = slow cuts, cold dark color, few subtitles, tense quiet music, sudden cut on the scare. Comedy = fast cuts, sudden zooms, big bold captions, pauses kept before the punchline.
- Each genre is one JSON preset file, so adding a genre needs no code change.
- The genre sets the feeling. Reel or Cinematic mode sets the shape and size of the video. Any setting the user changes by hand always wins.

Choosing
- "Try on my video": show a 5-10 second preview of the user's own clip in up to 3 genres side by side.
- "Suggest a genre": recommend the best 3 for this video, each with a short reason.
- Intensity slider: Light, Normal, Strong.
- Mix two genres, for example 70% Travel and 30% Cinematic.
- Changing the genre later updates only unlocked edits and saves a version first.
- "Save as my genre" turns the current style into a new card.

FEATURE 4: LIVE AI EDITING VIEW (watch the agents work)
When Auto Edit or an AI edit runs, the user watches it happen on the real editor screen.

Agents
- Director (reads the video and makes the plan), Cutter, Subtitle, Effects, Color, Sound, and Checker (looks for problems at the end).
- Each agent has its own colored cursor with a name tag, such as "Cutter".
- Agents work at the same time on different tracks where possible, so it looks like a team moving around the software.

What the user sees
- Each cursor glides to the real clip, track, or setting it is changing, then does the action: splits a clip, drags an edge, types a subtitle, places a zoom, moves a color slider.
- The changed item glows in the agent's color, and the timeline and preview update right away.
- A small bubble beside the cursor says what it is doing, for example "Removing 1.8s silence".
- An activity panel lists every agent, its current task, its progress, and a log. Click a log line to jump to that edit.
- While waiting for the AI's answer, show "Director is thinking" honestly. Never show fake edits or fake progress.

Controls
- Pause, Resume, Stop, and speed: 1x, 2x, 5x, Instant.
- "Skip animation" finishes at once with exactly the same result.
- "Follow" moves the view along with one chosen agent.
- The user can click in and edit at any time. Agents leave that item alone and it becomes locked.
- Stopping keeps the finished edits. One Undo can remove the whole AI run.
- A setting turns the live view off, and "Reduced motion" shows only highlights with no moving cursors.
- "Replay" plays the last AI run again, and can be exported as a behind-the-scenes video.

How it must be built
- Every cursor action must match a real change in the edit plan. The animation displays real edits and is not a separate fake show.
- Draw the cursors on a transparent overlay inside the app window. Never move or control the user's real mouse or keyboard, or anything outside the app.
- The overlay must not block clicks. Target 60 FPS and lower the effects automatically on slow PCs.
- Send edits through one queue so two agents can never change the same item at once.
- Default "Saver" mode: one AI request makes the full plan, and the agents carry out their parts. This costs the same as normal AI editing.
- Optional "Team" mode: each agent makes its own AI request for better detail. Warn that it uses more tokens, and show the estimate first.
- With no AI key, the same view shows the local cuts, subtitles, and effects being applied.

FEATURE 5: EDIT MODES AND AI CHAT
Reel mode
- 9:16, 1080x1920, strong hook in the first 3 seconds
- Auto-reframe that smoothly follows the face, and can be corrected by hand by dragging the frame
- Animated captions, punch-in zooms, cuts synced to the beat

Cinematic mode
- 16:9 or 2.39:1 with letterbox
- Looks: teal-orange, warm film, moody, black and white, plus custom .cube LUT import
- Slow motion, slow push-in zooms, crossfades, fade to black, optional grain and vignette

AI chat
- Accept instructions such as "make a 30-second reel from the best parts" or "bigger subtitles".
- If something is selected on the timeline, the instruction applies only to that selection.
- Follow-ups modify the existing edit plan. They never start over.
- Chat edits also appear in the live view.
- After each AI edit, list what changed and highlight those items on the timeline, with Undo.

FEATURE 6: SMART EXTRAS
- Long video to shorts: find the 3-10 best moments in a long video, show each with a title and the reason it was picked, and let the user choose which to make into reels.
- Reference style: the user imports a reel they like. Analyze its cut speed, zoom frequency, caption position, and colors, then apply a similar style. Do not copy its footage or music.
- Audio cleanup: reduce background noise, even out the voice, lower music when someone speaks, and normalize final loudness to about -14 LUFS.
- Post helper: suggest 3 titles, a caption, and hashtags in the video's language.
- Thumbnail maker: pick the 5 clearest frames, let the user choose one, and add text.
- Templates: save the current style (captions, colors, effects, music settings) and reuse it on other videos.
- Brand kit: save a logo, fonts, colors, watermark position, intro, and outro.
- Batch mode: apply one template to many videos in a queue.

FEATURE 7: AI PROVIDERS
- Support Claude (Anthropic), OpenAI, Google Gemini, OpenRouter, and any custom OpenAI-compatible URL, including local Ollama.
- One common provider interface, so adding another provider only needs one new file.
- API key field with show/hide, a "Test connection" button, and a model dropdown loaded from the provider's model list, not hardcoded.
- Store keys with keyring. Never put them in code, logs, or project files.
- Before sending, show what will be sent and the estimated tokens.
- Track tokens used per project and let the user set a monthly token limit. Warn at 80% and stop at 100%.
- Show clear errors for a wrong key, no credits, rate limit, and no internet.

FEATURE 8: DOWNLOADER
- Paste one or more YouTube or TikTok links and press Download.
- Show title, thumbnail, and duration first, then quality choices: best, 1080p, 720p, audio only.
- Default folder: Videos/ForgeCut/Downloads. A "Change folder" button lets the user pick any path, and the app remembers it.
- Queue with progress, speed, cancel, and retry.
- Option to add the finished file straight into the current project.
- Only public videos. No bypassing DRM, private videos, or logins. Show a short note: "Only download videos you own or have permission to use."
- Add an "Update yt-dlp" button, because downloads break when sites change.

FEATURE 9: EXPORT
- Presets: TikTok/Reels/Shorts, YouTube 1080p, YouTube 4K, custom
- MP4 H.264 + AAC, with GPU encoding if available and CPU fallback
- Run "Check for problems" before export and let the user fix or ignore each result.
- Export the full video or only a selected range.
- Progress bar, estimated time left, cancel, choose output folder, "Open folder" when done
- Check free disk space before exporting

QUALITY RULES
- Run all long tasks in background threads so the UI never freezes.
- On first run, check the PC's RAM, CPU, and GPU, then choose a suitable Whisper model size and preview quality. Let the user change them.
- Pass FFmpeg arguments as a list, never as a joined shell string. Handle spaces and special characters in file names.
- Handle videos with no audio, vertical videos, and variable frame rate.
- The exported video must match the preview: same cuts, timing, subtitles, and effects.
- Keep UI, AI, agents, live view, genres, analysis, timeline, rendering, and downloader in separate modules.
- Save a log file with no API keys in it, and show simple error messages to the user.
- Write tests for the edit plan schema, subtitle timing after cuts, moving/trimming/restoring clips, undo/redo, locked items, the agent edit queue, genre preset files, and the FFmpeg command builder. Also test that Instant and 1x live view give the same edit plan.
- Include requirements.txt and a short README.

PHASES
1. App window, media import, video preview, save/open project
2. Downloader with folder picker
3. Analysis: transcript, scenes, silences, PC check
4. Auto Cut, Auto Subtitles, and basic MP4 export, all local with no AI key
5. Manual editor part 1: Video, Subtitles, and Voice tracks, trim/split/move/delete, restore removed parts, subtitle editor, undo/redo, autosave
6. Manual editor part 2: Inspector, Edit List, locking, transcript editing, review mode, problem checker, version history, before/after
7. AI providers, API key storage, AI edit plan, and AI chat
8. Live AI editing view: agent cursors, activity panel, pause/speed/skip, used for cuts and subtitles first
9. Auto Effects and Reel mode: reframe, zooms, beat sync, audio cleanup, plus the Effects, Music, and Sound Effects tracks
10. Cinematic mode (color, letterbox, Transitions track) and the genre picker: start with 6 genres (Vlog, Hype Reel, Cinematic, Comedy, Horror, Tutorial), then add the rest after I approve
11. Smart extras: long video to shorts, reference style, post helper, thumbnails, templates, brand kit, batch mode
12. Export presets, then package as a Windows .exe with PyInstaller

From Phase 9 onward, every new effect must be editable by hand on the timeline, in the Inspector, and in the Edit List, and must appear in the live view, before its phase counts as done.

Do not start a later phase early. Start by showing me the folder structure and the edit plan schema in short form, then build Phase 1 only.
