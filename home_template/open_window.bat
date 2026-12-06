@echo off
setlocal
rem Opens Meowth's desktop window. It shows the running Meowth; when Meowth is not running it has a Start button.
rem Closing the window changes nothing: Meowth keeps running.
set "HOME_DIR=%~dp0"
if "%HOME_DIR:~-1%"=="\" set "HOME_DIR=%HOME_DIR:~0,-1%"
set "CODE_DIR=%HOME_DIR%"
set "CURRENT_NAME="
if exist "%HOME_DIR%\CURRENT" (
    set /p CURRENT_NAME=<"%HOME_DIR%\CURRENT"
)
rem The code folder named in CURRENT is looked for next to the home folder first, then inside it.
if defined CURRENT_NAME (
    if exist "%HOME_DIR%\%CURRENT_NAME%\meowth\__main__.py" set "CODE_DIR=%HOME_DIR%\%CURRENT_NAME%"
)
if defined CURRENT_NAME (
    if exist "%HOME_DIR%\..\%CURRENT_NAME%\meowth\__main__.py" set "CODE_DIR=%HOME_DIR%\..\%CURRENT_NAME%"
)
if not exist "%CODE_DIR%\meowth\window.py" (
    echo This version of Meowth has no desktop window yet ^(it comes with version 1.3.0^).
    echo Looked in "%CODE_DIR%". Use open_dashboard.bat until the new version is deployed.
    goto failed
)
set "PY=%CODE_DIR%\.venv\Scripts\pythonw.exe"
if not exist "%PY%" (
    set "PY=%HOME_DIR%\.venv\Scripts\pythonw.exe"
)
if not exist "%PY%" (
    echo Python was not found. Expected "%CODE_DIR%\.venv\Scripts\pythonw.exe".
    echo See README.md, section "Setup", to create it.
    goto failed
)
cd /d "%CODE_DIR%"
rem pythonw has no console window; "start" lets this black window close at once.
start "Meowth" "%PY%" -m meowth window --home "%HOME_DIR%"
exit /b 0

:failed
echo.
echo The window could not be opened. Read the message above; this window stays open so you can.
pause
exit /b 1
