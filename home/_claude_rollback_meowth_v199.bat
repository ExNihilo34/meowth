@echo off
setlocal
rem Written by Claude on 2026-12-06. Undoes _claude_install_meowth_v199.bat: switches CURRENT back to the version
rem that ran before 1.9.9 (Meowth_v1.9.8 unless the installer noted another) and restarts Meowth. config.toml is not
rem touched. This script itself places no order. Log: logs\claude_rollback_v199.txt.
set "HOME_DIR=C:\AI Agent\Meowth"
set "BACKUP=%HOME_DIR%\_backup_before_claude\plan_shows_v1.9.9"
set "LOG=%HOME_DIR%\logs\claude_rollback_v199.txt"
set "OLD=Meowth_v1.9.8"
if exist "%BACKUP%\CURRENT_before_v199.txt" for /f "usebackq delims=" %%v in ("%BACKUP%\CURRENT_before_v199.txt") do set "OLD=%%v"
set "PY=%HOME_DIR%\%OLD%\.venv\Scripts\python.exe"
echo This puts Meowth back to %OLD%. Your settings stay as they are.
set "ANSWER="
set /p "ANSWER=Type BACK and press Enter to go back, or just press Enter to cancel: "
if /i not "%ANSWER%"=="BACK" (
    echo Cancelled. Nothing was changed.
    pause
    exit /b 1
)
if not exist "%HOME_DIR%\logs" mkdir "%HOME_DIR%\logs"
echo [%date% %time%] rollback started (the owner typed BACK) > "%LOG%"
if not exist "%PY%" (
    echo FAILED: the %OLD% folder or its Python environment is missing >> "%LOG%"
    echo The %OLD% folder is not complete, so nothing was changed. Tell Claude.
    pause
    exit /b 1
)
>"%HOME_DIR%\CURRENT" echo %OLD%
echo CURRENT names %OLD% >> "%LOG%"
set /a TRIES=0
"%PY%" -m meowth running --home "%HOME_DIR%" >nul 2>&1
if errorlevel 1 goto start_task
if exist "%HOME_DIR%\data\meowth.pid" echo stop> "%HOME_DIR%\SHUTDOWN"
:wait_for_stop
if not exist "%HOME_DIR%\data\meowth.pid" goto start_task
set /a TRIES+=1
if %TRIES% GTR 90 (
    echo FAILED: Meowth did not stop within 3 minutes >> "%LOG%"
    echo Meowth has not stopped yet. When it has, run start_meowth.bat.
    pause
    exit /b 1
)
ping -n 3 127.0.0.1 >nul
goto wait_for_stop
:start_task
schtasks /run /tn "Meowth" >> "%LOG%" 2>&1
echo [%date% %time%] rollback finished: OK >> "%LOG%"
echo Done. Meowth %OLD% is starting in the background.
pause
exit /b 0
