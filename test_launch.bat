@echo off
rem AEGIS test launcher. The menu and all steps live in apps\studio\test_launch.ps1.
rem This file is kept ASCII-only on purpose: cmd.exe misreads UTF-8 (Japanese) lines in .bat files.
rem Usage: test_launch.bat [run ^| run real ^| test ^| pytest ^| reinstall ^| build]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0apps\studio\test_launch.ps1" %*
exit /b %errorlevel%
