@echo off
chcp 65001 >nul
setlocal EnableExtensions
rem ===========================================================================
rem AEGIS を手元のソースからテスト起動する（動作確認用）。
rem   ダブルクリック                : メニューから選ぶ
rem   test_launch.bat run          : テスト用データで起動
rem   test_launch.bat run real     : ふだんの試合・設定（%LOCALAPPDATA%\AEGIS）で起動
rem   test_launch.bat test         : テストを走らせ、通れば起動
rem   test_launch.bat pytest       : テストだけ
rem   test_launch.bat reinstall    : 依存を入れ直す
rem   test_launch.bat build        : 配布版をビルド（packaging\build.ps1）
rem 依存は apps\studio\.venv-dev に、CI・配布版と同じ固定版（packaging\requirements-lock.txt）で入れる。
rem テスト用データは %LOCALAPPDATA%\AEGIS-dev（AEGIS_HOME で差し替え可）。ふだんの試合や設定には触れない。
rem ===========================================================================

set "STUDIO=%~dp0apps\studio"
set "VENV=%STUDIO%\.venv-dev"
set "PY=%VENV%\Scripts\python.exe"
set "LOCK=%STUDIO%\packaging\requirements-lock.txt"
set "STAMP=%VENV%\installed-lock.txt"
set "PYTHONUTF8=1"
set "MODE=%~1"
set "DATA=dev"
if /i "%~2"=="real" set "DATA=real"
set "INTERACTIVE="
cd /d "%STUDIO%"

if not "%MODE%"=="" goto :dispatch
set "INTERACTIVE=1"
echo.
echo   AEGIS テスト起動
echo   ----------------------------------------
echo   1  起動する（テスト用データ）
echo   2  テストを走らせて、通れば起動する
echo   3  テストだけ走らせる
echo   4  起動する（ふだんの試合・設定を使う）
echo   5  依存を入れ直す
echo   6  配布版をビルドする
echo   0  やめる
echo.
set "PICK="
set /p "PICK=番号を入れて Enter: "
if "%PICK%"=="1" set "MODE=run"
if "%PICK%"=="2" set "MODE=test"
if "%PICK%"=="3" set "MODE=pytest"
if "%PICK%"=="4" (set "MODE=run" & set "DATA=real")
if "%PICK%"=="5" set "MODE=reinstall"
if "%PICK%"=="6" set "MODE=build"
if "%MODE%"=="" exit /b 0

:dispatch
if /i "%MODE%"=="build" goto :build
if /i "%MODE%"=="reinstall" if exist "%VENV%" rmdir /s /q "%VENV%"
call :setup || goto :fail
if /i "%MODE%"=="reinstall" goto :done
if /i "%MODE%"=="pytest" goto :pytest
if /i "%MODE%"=="test" goto :pytest
if /i "%MODE%"=="run" goto :run
echo 知らない指定です: %MODE%
echo 使えるもの: run / run real / test / pytest / reinstall / build
goto :fail

rem ---------------------------------------------------------------- テスト
:pytest
echo.
echo テストを走らせています…
"%PY%" -m pytest -q tests
if errorlevel 1 (
  echo.
  echo テストが通りませんでした。上の結果を見てください。
  goto :fail
)
if /i "%MODE%"=="pytest" goto :done

rem ---------------------------------------------------------------- 起動
:run
tasklist /fi "imagename eq AEGIS.exe" 2>nul | find /i "AEGIS.exe" >nul
if not errorlevel 1 (
  echo インストール版の AEGIS が起動中です。AEGIS は一つしか開けないので、閉じてからもう一度実行してください。
  goto :fail
)
call :find_ffmpeg
if /i not "%DATA%"=="real" if not defined AEGIS_HOME set "AEGIS_HOME=%LOCALAPPDATA%\AEGIS-dev"
set "LOGHOME=%AEGIS_HOME%"
if not defined LOGHOME set "LOGHOME=%LOCALAPPDATA%\AEGIS"
echo データの置き場: %LOGHOME%
echo AEGIS を起動します。このウィンドウにはログとエラーが出ます。
"%PY%" run_studio.py
if errorlevel 1 (
  echo.
  echo AEGIS がエラーで終わりました。上の出力と %LOGHOME%\logs\aegis.log を見てください。
  goto :fail
)
goto :done

rem ---------------------------------------------------------------- 配布版のビルド
:build
powershell -NoProfile -ExecutionPolicy Bypass -File "%STUDIO%\packaging\build.ps1"
if errorlevel 1 goto :fail
echo できたもの: %STUDIO%\dist
goto :done

rem ---------------------------------------------------------------- 仮想環境と依存
:setup
if exist "%PY%" goto :deps
call :find_python || exit /b 1
echo 仮想環境を作っています（%VENV%）…
%BASEPY% -m venv "%VENV%"
if errorlevel 1 (
  echo 仮想環境を作れませんでした。
  exit /b 1
)
:deps
if exist "%STAMP%" fc /b "%LOCK%" "%STAMP%" >nul 2>&1 && exit /b 0
echo 依存ライブラリを入れています（初回や更新後だけ。数分かかります）…
"%PY%" -m pip install --disable-pip-version-check -q -r "%LOCK%"
if errorlevel 1 (
  echo 依存を入れられませんでした。ネットにつながっているか、Python の版が 3.10〜3.13 かを確かめてください。
  exit /b 1
)
copy /y "%LOCK%" "%STAMP%" >nul
exit /b 0

rem 固定版の依存（numpy 2.2 など）が揃う Python 3.10〜3.13 を探す
:find_python
set "BASEPY="
where py >nul 2>&1
if not errorlevel 1 (
  for %%V in (3.12 3.11 3.13 3.10) do (
    if not defined BASEPY py -%%V -c "" >nul 2>&1 && set "BASEPY=py -%%V"
  )
)
if defined BASEPY exit /b 0
where python >nul 2>&1
if not errorlevel 1 (
  python -c "import sys; sys.exit(not (3, 10) <= sys.version_info[:2] <= (3, 13))" >nul 2>&1 && set "BASEPY=python"
)
if defined BASEPY exit /b 0
echo Python 3.10〜3.13 が見つかりません。https://www.python.org/ から入れて、もう一度実行してください。
exit /b 1

rem ffmpeg / ffprobe: 環境変数 → PATH → ビルド用に取った写し → インストール版の同梱物
:find_ffmpeg
if defined AEGIS_FFMPEG exit /b 0
where ffmpeg >nul 2>&1
if not errorlevel 1 exit /b 0
for %%D in ("%STUDIO%\packaging\ffmpeg" "%LOCALAPPDATA%\Programs\AEGIS\_internal\ffmpeg") do (
  if not defined AEGIS_FFMPEG if exist "%%~D\ffmpeg.exe" if exist "%%~D\ffprobe.exe" (
    set "AEGIS_FFMPEG=%%~D\ffmpeg.exe"
    set "AEGIS_FFPROBE=%%~D\ffprobe.exe"
  )
)
if defined AEGIS_FFMPEG (
  echo ffmpeg: %AEGIS_FFMPEG%
  exit /b 0
)
echo 注意: ffmpeg が見つかりません。取り込みと解析は動きません（winget install Gyan.FFmpeg で入れられます）。
exit /b 0

:fail
echo.
pause
exit /b 1

:done
if defined INTERACTIVE pause
exit /b 0
