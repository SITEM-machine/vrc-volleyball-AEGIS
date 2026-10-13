@echo off
setlocal
cd /d "%~dp0apps\desktop"
if errorlevel 1 (
  echo apps\desktop に移動できませんでした。
  pause
  exit /b 1
)

where pnpm >nul 2>&1
if errorlevel 1 (
  echo pnpm が PATH にありません。Node / pnpm を入れたあと、新しいコマンドプロンプトで再実行してください。
  pause
  exit /b 1
)

where cargo >nul 2>&1
if errorlevel 1 (
  echo cargo が PATH にありません。Rust を入れたあと、新しいコマンドプロンプトで再実行してください。
  pause
  exit /b 1
)

echo [vrc-volleyball] starting Tauri app from %CD%
echo.

call pnpm tauri dev
set EXIT_CODE=%ERRORLEVEL%

echo.
if %EXIT_CODE% neq 0 (
  echo FAILED exit code %EXIT_CODE%
  pause
)
exit /b %EXIT_CODE%
