# ForgeCut

An AI video editor for Windows. Every automatic edit is shown on a timeline, so you can fix any mistake by hand.

ForgeCut is built one phase at a time. **Phases 1 and 2 work now:** import videos and music, download from YouTube and TikTok, preview, and save or open a project. The full plan is in [docs/SPEC.md](docs/SPEC.md).

## Start

Double-click `ForgeCut.bat`.

## Set up

You need Windows, Python 3.11 or 3.12, and FFmpeg (`winget install Gyan.FFmpeg`).

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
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
| Ctrl+N / Ctrl+O / Ctrl+S | New, open, save |
| Tab, then Enter | Move to a button, then press it |

## Downloads

Press **Download**, paste one or more links, press **Find videos**, choose a quality, then download. Only public videos work: no private videos, logins or copy-protected videos. **Only download videos you own or have permission to use.**

If downloads stop working, press **Update yt-dlp** in that window. YouTube and TikTok change often.

## Good to know

- Your original videos are never changed. A `.forgecut` project only points to them.
- Settings, thumbnails and the log are in the `data` folder here. Deleting it only resets the app.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
