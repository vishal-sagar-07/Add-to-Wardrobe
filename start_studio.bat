@echo off
title Add to Wardrobe Studio
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo The Python environment is missing. See README.md for setup.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" start_studio.py %*
if errorlevel 1 pause
