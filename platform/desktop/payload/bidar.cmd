@echo off
rem Bidar desktop launcher: starts the local API + UI on 127.0.0.1 and opens a browser.
rem Customer data is in %LOCALAPPDATA%\Bidar, never in this folder, so a re-install
rem (unzipping a newer build over this one) cannot touch the database.
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "EDITION=desktop"
set "APP_ENV=production"
cd /d "%~dp0"
"%~dp0python.exe" -X utf8 "%~dp0platform\desktop\bidar_desktop.py" supervisor
if errorlevel 1 (
    echo.
    echo Bidar stopped with an error. Screenshot this window and send it to support.
    pause
)
endlocal
