@echo off
setlocal
rem Opens Meowth's dashboard in your browser. Meowth must be running (start_meowth.bat).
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
"%PY%" -m meowth open --home "%HOME_DIR%"
if errorlevel 1 (
    pause
)
exit /b %ERRORLEVEL%

:failed
echo.
echo The dashboard could not be opened. Read the message above; this window stays open so you can.
pause
exit /b 1
