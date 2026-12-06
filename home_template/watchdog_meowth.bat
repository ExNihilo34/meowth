@echo off
setlocal
rem Meowth's watchdog: checks once and ends. If Meowth is not running (crash, closed window, power cut)
rem and was not stopped on purpose, it starts Meowth. It never starts a second copy.
rem Meant to be run every few minutes by Windows Task Scheduler (see the user guide, section 13).
rem What it found is written to logs\watchdog.log.
set "HOME_DIR=%~dp0"
if "%HOME_DIR:~-1%"=="\" set "HOME_DIR=%HOME_DIR:~0,-1%"
set "CODE_DIR=%HOME_DIR%"
set "CURRENT_NAME="
if exist "%HOME_DIR%\CURRENT" (
    set /p CURRENT_NAME=<"%HOME_DIR%\CURRENT"
)
if defined CURRENT_NAME (
    if exist "%HOME_DIR%\%CURRENT_NAME%\meowth\__main__.py" set "CODE_DIR=%HOME_DIR%\%CURRENT_NAME%"
)
if defined CURRENT_NAME (
    if exist "%HOME_DIR%\..\%CURRENT_NAME%\meowth\__main__.py" set "CODE_DIR=%HOME_DIR%\..\%CURRENT_NAME%"
)
if not exist "%CODE_DIR%\meowth\__main__.py" exit /b 1
set "PY=%CODE_DIR%\.venv\Scripts\python.exe"
if not exist "%PY%" (
    set "PY=%HOME_DIR%\.venv\Scripts\python.exe"
)
if not exist "%PY%" exit /b 1
cd /d "%CODE_DIR%"
"%PY%" -m meowth watchdog --home "%HOME_DIR%"
exit /b %ERRORLEVEL%
