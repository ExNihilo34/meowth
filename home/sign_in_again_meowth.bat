@echo off
setlocal
rem Written by Claude on 2026-12-02 (Meowth 1.9.7) on the owner's words "Have meowth give me reminders to re perform
rem a live login 24 hours in advance".
rem Renews Meowth's Robinhood sign-in now, so it does not run out while you are away.
rem 1) the saved sign-in file is copied to _backup_before_claude\sign_in_backups
rem 2) only the old sign-in (not the app registration) is removed from it
rem 3) Meowth is restarted; it opens the Robinhood sign-in page in your browser
rem 4) you sign in there within 5 minutes. The new sign-in lasts about a week.
rem This places no order and changes no setting.
set "HOME_DIR=%~dp0"
if "%HOME_DIR:~-1%"=="\" set "HOME_DIR=%HOME_DIR:~0,-1%"
set "AUTH=%HOME_DIR%\data\mcp_auth.json"
set "BK=%HOME_DIR%\_backup_before_claude\sign_in_backups"
set "CURRENT_NAME="
if exist "%HOME_DIR%\CURRENT" set /p CURRENT_NAME=<"%HOME_DIR%\CURRENT"
set "PY=%HOME_DIR%\%CURRENT_NAME%\.venv\Scripts\python.exe"
echo This renews Meowth's Robinhood sign-in.
echo Meowth restarts and a Robinhood sign-in page opens in your browser.
echo You then have 5 minutes to sign in. If you miss it, just run this file again.
echo.
set "ANSWER="
set /p "ANSWER=Type SIGNIN and press Enter to go ahead, or just press Enter to cancel: "
if /i not "%ANSWER%"=="SIGNIN" (
    echo Cancelled. Nothing was changed.
    pause
    exit /b 1
)
if not exist "%PY%" (
    echo Meowth's Python was not found, so nothing was changed. Tell Claude.
    pause
    exit /b 1
)
cd /d "%HOME_DIR%\%CURRENT_NAME%"
if exist "%AUTH%" (
    if not exist "%BK%" mkdir "%BK%"
    for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HHmmss"') do copy /y "%AUTH%" "%BK%\mcp_auth_%%t.json" >nul
    "%PY%" -c "import sys; from pathlib import Path; from meowth.login_watch import forget_login; forget_login(Path(sys.argv[1]))" "%HOME_DIR%\data"
)
echo Restarting Meowth...
set /a TRIES=0
"%PY%" -m meowth running --home "%HOME_DIR%" >nul 2>&1
if errorlevel 1 goto start_task
if exist "%HOME_DIR%\data\meowth.pid" echo stop> "%HOME_DIR%\SHUTDOWN"
:wait_for_stop
if not exist "%HOME_DIR%\data\meowth.pid" goto start_task
set /a TRIES+=1
if %TRIES% GTR 90 (
    echo Meowth has not stopped yet. It stops as soon as it sees the request; then run this file again.
    pause
    exit /b 1
)
ping -n 3 127.0.0.1 >nul
goto wait_for_stop
:start_task
schtasks /run /tn "Meowth" >nul
echo.
echo Meowth is starting in the background. In a few seconds the Robinhood sign-in page opens in your browser.
echo Sign in there within 5 minutes. That's it: the new sign-in lasts about a week, and Meowth reminds you
echo on Discord a day before it runs out next time.
pause
exit /b 0
