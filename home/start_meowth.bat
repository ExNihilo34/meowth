@echo off
setlocal
rem Starts Meowth. The folder this file is in is Meowth's home folder (config, data, logs).
rem If a file named CURRENT is here, it names the code folder to run; otherwise this folder is used.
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
if not exist "%CODE_DIR%\meowth\__main__.py" (
    echo Meowth's code was not found.
    echo Looked in "%CODE_DIR%". The file CURRENT in "%HOME_DIR%" must hold the name of the code folder.
    goto failed
)
set "PY=%CODE_DIR%\.venv\Scripts\python.exe"
if not exist "%PY%" (
    set "PY=%HOME_DIR%\.venv\Scripts\python.exe"
)
if not exist "%PY%" (
    echo Python was not found. Expected "%CODE_DIR%\.venv\Scripts\python.exe".
    echo See README.md, section "Setup", to create it.
    goto failed
)
cd /d "%CODE_DIR%"
"%PY%" -m meowth run --home "%HOME_DIR%"
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="0" exit /b 0
if "%RESULT%"=="3" (
    echo Meowth is already running for this folder. Nothing else was started.
    echo Next step: double-click open_dashboard.bat to see it, or restart_meowth.bat to restart it.
)
if not "%RESULT%"=="3" (
    echo Meowth stopped with an error. The details are in "%HOME_DIR%\logs\meowth.log".
    echo Next step: fix what the message above names, then double-click start_meowth.bat again.
)
echo.
echo This window stays open so you can read the message above.
pause
exit /b %RESULT%

:failed
echo.
echo Meowth did not start. Read the message above; this window stays open so you can.
echo Next step: fix what it names, then double-click start_meowth.bat again.
pause
exit /b 1
