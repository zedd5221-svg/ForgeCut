@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo ForgeCut is not set up yet. Follow "Set up" in README.md.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m forgecut %*
