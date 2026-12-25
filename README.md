# ForgeCut

An AI video editor for Windows. Every automatic edit is shown on a timeline, so you can fix any mistake by hand.

ForgeCut is built one phase at a time. **Phase 1 works now:** import videos and music, preview them, and save or open a project. The full plan is in [docs/SPEC.md](docs/SPEC.md).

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
| Ctrl+N / Ctrl+O / Ctrl+S | New, open, save |
| Tab, then Enter | Move to a button, then press it |

## Good to know

- Your original videos are never changed. A `.forgecut` project only points to them.
- Settings, thumbnails and the log are in the `data` folder here. Deleting it only resets the app.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
