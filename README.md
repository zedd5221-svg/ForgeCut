# ForgeCut

An AI video editor for Windows. Every automatic edit is shown on a timeline, so you can fix any mistake by hand.

ForgeCut is built one phase at a time. **Phases 1 to 5 work now:** import or download videos, cut silences and filler words automatically, add subtitles, fix everything by hand on a timeline, and export an MP4. The full plan is in [docs/SPEC.md](docs/SPEC.md).

## Start

Double-click `ForgeCut.bat`.

![ForgeCut with an edit on the timeline](docs/phase5.png)

## Set up

You need Windows, Python 3.11 or 3.12, and FFmpeg (`winget install Gyan.FFmpeg`).

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### Faster speech

With an NVIDIA graphics card (2 GB or more), also run this. It downloads 1.3 GB, and turning speech into words becomes several times faster.

```powershell
.venv\Scripts\python -m pip install --no-cache-dir -r requirements-gpu.txt
```

## Shortcuts

| Key | What it does |
| --- | --- |
| Space | Play or pause |
| Left / Right | One frame back or forward |
| Home / End | Go to the start or end |
| M | Mute |
| Ctrl+I | Import media |
| Ctrl+D | Download videos |
| J / K / L | Play backward, pause, play. Press J or L again to go faster |
| S | Split at the playhead |
| Delete | Delete the selected clips or subtitle |
| Ctrl+X / Ctrl+C / Ctrl+V | Cut, copy, paste clips |
| Ctrl+Shift+D | Duplicate |
| Ctrl+Z / Ctrl+Y | Undo, redo |
| + / - / Shift+Z | Zoom the timeline in, out, or show everything |
| Ctrl+E | Auto Edit |
| Ctrl+Shift+E | Export |
| Ctrl+T | Analyze the selected file |
| Ctrl+N / Ctrl+O / Ctrl+S | New, open, save |
| Tab, then Enter | Move to a button, then press it |

## Downloads

Press **Download**, paste one or more links, press **Find videos**, choose a quality, then download. Only public videos work: no private videos, logins or copy-protected videos. **Only download videos you own or have permission to use.**

If downloads stop working, press **Update yt-dlp** in that window. YouTube and TikTok change often.

## Analysis

Select a file, open the **Analysis** tab, and press **Analyze**. It finds the words with their times, the scene changes and the silences. Click any of them to jump there. The bar under the video shows scenes as lines and silences in green.

- Everything happens on your PC. Only the speech model is downloaded, once.
- Results are saved, so the same video is never analyzed twice, even if you move or rename it.
- If the language is detected wrong, choose it below the results and press **Listen again**. Use **Tagalog or Taglish** for mixed speech.
- **Tools > PC check** shows which speech model suits your PC. You can pick another one.

## Auto Edit

Select a video and press **Auto Edit**. It removes silences, filler words and repeated sentences, and adds subtitles. Everything runs on your PC, with no account or AI key.

- Undo takes the whole Auto Edit back in one step.
- If you run it again, it asks whether to keep what you changed by hand.
- **Tools > Names and words** is for names and words that are always written wrong.

## Timeline

- **Clips:** drag to move them, drag an edge to trim. Hold Alt to turn snapping off for a moment.
- **Removed parts** are the striped marks between clips. Click one to see it, double-click to bring it back, or drag it to bring back only a bit.
- **Several clips:** Ctrl+click or Shift+click.
- **Tracks:** the buttons beside a track hide, mute or lock it. A hidden or muted track is also left out of the exported video.
- **Subtitles:** double-click one to fix its text. The **Subtitles** tab also changes the time and the look, splits, merges, and finds and replaces a word everywhere.

ForgeCut keeps a copy of unsaved work every minute. If it stops unexpectedly, it offers that work the next time you start it.

## Export

Press **Export** and choose a size. The video is saved as an MP4. Subtitles can be on the video, in a separate `.srt` file, or both. Your graphics card is used when it works, and otherwise the processor.

## Good to know

- Your original videos are never changed. A `.forgecut` project only points to them.
- Settings, preview copies, speech models, analysis results, unsaved work and the log are in the `data` folder here. Deleting it only resets the app.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
