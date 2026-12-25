# ForgeCut

An AI video editor for Windows. Every automatic edit is shown on a timeline, so you can fix any mistake by hand.

ForgeCut is built one phase at a time. **Phases 1 to 3 work now:** import videos and music, download from YouTube and TikTok, preview, save or open a project, and find the words, scenes and silences in a video. The full plan is in [docs/SPEC.md](docs/SPEC.md).

## Start

Double-click `ForgeCut.bat`.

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

## Good to know

- Your original videos are never changed. A `.forgecut` project only points to them.
- Settings, thumbnails, speech models, analysis results and the log are in the `data` folder here. Deleting it only resets the app.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
