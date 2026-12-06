@echo off
setlocal
rem Stops the running Meowth politely (it finishes what it is doing), then starts it again.
rem If Meowth is not running (also after a crash, a closed window or a power cut) it is simply started.
set "HOME_DIR=%~dp0"
if "%HOME_DIR:~-1%"=="\" set "HOME_DIR=%HOME_DIR:~0,-1%"
set "PID_FILE=%HOME_DIR%\data\meowth.pid"
if not exist "%PID_FILE%" goto start_again
rem Find the code folder and its Python the same way start_meowth.bat does.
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
set "PY=%CODE_DIR%\.venv\Scripts\python.exe"
if not exist "%PY%" (
    set "PY=%HOME_DIR%\.venv\Scripts\python.exe"
)
rem Without the code or Python nothing can be checked: start_meowth.bat explains what is missing.
if not exist "%CODE_DIR%\meowth\__main__.py" goto start_again
if not exist "%PY%" goto start_again
cd /d "%CODE_DIR%"
rem Is a Meowth really running? Exit code 0 = yes. 1 = no: the left-over process file was removed.
"%PY%" -m meowth running --home "%HOME_DIR%" >nul 2>&1
if errorlevel 1 goto start_again
echo Asking Meowth to stop...
echo stop> "%HOME_DIR%\SHUTDOWN"
set /a TRIES=0
:wait_for_stop
if not exist "%PID_FILE%" goto start_again
set /a TRIES+=1
if %TRIES% GTR 60 goto check_again
ping -n 2 127.0.0.1 >nul
goto wait_for_stop
:check_again
"%PY%" -m meowth running --home "%HOME_DIR%"
if errorlevel 1 goto start_again
:still_running
echo.
echo The running Meowth has not stopped yet, so a second copy was NOT started.
echo The stop request stays in place: the old Meowth stops as soon as it sees it.
echo Next step: close the old Meowth window, then double-click restart_meowth.bat again.
pause
exit /b 1
:start_again
call "%HOME_DIR%\start_meowth.bat"
exit /b %ERRORLEVEL%
