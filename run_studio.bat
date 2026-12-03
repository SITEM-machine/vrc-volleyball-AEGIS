@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0apps\studio"
where python >nul 2>&1
if errorlevel 1 (
  echo python が PATH にありません。Python 3.10 以上を入れてから再実行してください。
  pause
  exit /b 1
)
where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo ffmpeg が PATH にありません。winget install Gyan.FFmpeg などで入れてから再実行してください。
  pause
  exit /b 1
)
python -c "import PySide6, cv2, scipy" >nul 2>&1
if errorlevel 1 (
  echo 必要なライブラリを入れます…
  python -m pip install -r requirements.txt
)
python run_studio.py
if errorlevel 1 pause
