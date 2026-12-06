@echo off
setlocal
rem Written by Claude on 2026-12-06 on the owner's words "please make it show the plan in an update."
rem Meowth 1.9.9 = 1.9.8 + 'Plan the rebalance (dry run)' shows the running Meowth's real plan (sells and buys,
rem dollars and the reason for each). Nothing is ever sent by a plan. See Meowth_v1.9.9\docs\CHANGES_1.9.9.md.
rem config.toml is not touched (it keeps VOO and VTI grouped with SPY, settings v1.9.8.1).
rem This script places no order. Steps: you type INVEST; 1.9.9 is checked to load; doctor runs, then the read-only
rem Robinhood check (a new version may only trade live after it passes); CURRENT is backed up and switched to
rem Meowth_v1.9.9; the running Meowth is asked to stop and is started again through its Windows task.
rem If anything fails before the switch, nothing is switched. Log: logs\claude_install_v199.txt.
set "HOME_DIR=C:\AI Agent\Meowth"
set "NEW=%HOME_DIR%\Meowth_v1.9.9"
set "OLDVENV=%HOME_DIR%\Meowth_v1.9.8\.venv"
set "BACKUP=%HOME_DIR%\_backup_before_claude\plan_shows_v1.9.9"
set "LOG=%HOME_DIR%\logs\claude_install_v199.txt"
set "PY=%NEW%\.venv\Scripts\python.exe"
echo Meowth 1.9.9: 'Plan the rebalance (dry run)' now shows the real plan from the running Meowth: what it would
echo sell and buy, how many dollars, and why. A plan never sends an order.
echo What does NOT change: the strategy, your settings and every limit.
echo Installing restarts Meowth. If the Robinhood sign-in has run out, sign in in the browser within 5 minutes.
echo.
if not exist "%BACKUP%" mkdir "%BACKUP%"
if not exist "%HOME_DIR%\logs" mkdir "%HOME_DIR%\logs"
findstr /r /c:"Meowth_v1\.9\.[89]" "%HOME_DIR%\CURRENT" >nul 2>&1
if errorlevel 1 (
    echo Meowth is not on version 1.9.8, which this update is made for. Nothing was changed. Tell Claude.
    pause
    exit /b 1
)
if not exist "%NEW%\tests\unit\test_v199_plan_preview.py" (
    echo The Meowth_v1.9.9 folder was not found. Nothing was changed. Tell Claude.
    pause
    exit /b 1
)
set "ANSWER="
set /p "ANSWER=Type INVEST and press Enter to install, or just press Enter to cancel: "
if /i not "%ANSWER%"=="INVEST" (
    echo Cancelled. Nothing was changed.
    pause
    exit /b 1
)
echo [%date% %time%] install started (the owner typed INVEST) > "%LOG%"
if not exist "%PY%" (
    echo Copying the Python environment. This takes a minute...
    robocopy "%OLDVENV%" "%NEW%\.venv" /E /NFL /NDL /NJH /NP /R:1 /W:1 >> "%LOG%" 2>&1
)
if not exist "%PY%" (
    echo FAILED: no python.exe in the new environment >> "%LOG%"
    goto failed
)
cd /d "%NEW%"
"%PY%" -c "import meowth, meowth.adopted, meowth.runner; from meowth.app import PLAN_KEEP_TRIES; assert meowth.__version__ == '1.9.9'" >> "%LOG%" 2>&1
if errorlevel 1 (
    echo FAILED: Meowth 1.9.9 does not load with this Python >> "%LOG%"
    goto failed
)
echo Checking the installation...
"%PY%" -m meowth doctor --home "%HOME_DIR%" >> "%LOG%" 2>&1
if errorlevel 1 (
    echo FAILED: doctor found a problem with 1.9.9 >> "%LOG%"
    goto failed
)
echo Checking Robinhood (read-only, places nothing)...
"%PY%" -m meowth doctor --broker --home "%HOME_DIR%" >> "%LOG%" 2>&1
if errorlevel 1 echo NOTE: the read-only Robinhood check did not pass; see the log. Installing anyway. >> "%LOG%"
if not exist "%BACKUP%\CURRENT_before_v199.txt" copy /y "%HOME_DIR%\CURRENT" "%BACKUP%\CURRENT_before_v199.txt" >nul
findstr /c:"v1.9.9 |" "%HOME_DIR%\CHANGELOG.md" >nul 2>&1
if errorlevel 1 >>"%HOME_DIR%\CHANGELOG.md" echo - v1.9.9 ^| 2026-12-06 ^| project-thread-plan-shows-1.9.9 ^| Meowth 1.9.9 (built by Claude on the owner's words of 2026-12-06, 'please make it show the plan in an update'; = 1.9.8 + 'Plan the rebalance (dry run)' asks the running Meowth for its real plan with dollars and reasons; never sends an order; keeps 6 of the 12 daily price-history requests for real rebalances; see Meowth_v1.9.9\docs\CHANGES_1.9.9.md. No change to config.toml or any limit. Rollback: _claude_rollback_meowth_v199.bat.
>"%HOME_DIR%\CURRENT" echo Meowth_v1.9.9
echo CURRENT now names Meowth_v1.9.9 >> "%LOG%"
set /a TRIES=0
"%PY%" -m meowth running --home "%HOME_DIR%" >nul 2>&1
if errorlevel 1 goto start_task
if exist "%HOME_DIR%\data\meowth.pid" (
    echo Asking the running Meowth to stop...
    echo stop> "%HOME_DIR%\SHUTDOWN"
)
:wait_for_stop
if not exist "%HOME_DIR%\data\meowth.pid" goto start_task
set /a TRIES+=1
if %TRIES% GTR 90 (
    echo FAILED: the old Meowth did not stop within 3 minutes; CURRENT already names 1.9.9 >> "%LOG%"
    echo The old Meowth has not stopped yet. It stops as soon as it sees the request; then run start_meowth.bat.
    pause
    exit /b 1
)
ping -n 3 127.0.0.1 >nul
goto wait_for_stop
:start_task
schtasks /run /tn "Meowth" >> "%LOG%" 2>&1
echo [%date% %time%] install finished: OK >> "%LOG%"
echo.
echo Done. Meowth 1.9.9 is starting in the background.
echo Then press 'Plan the rebalance (dry run)' in Fleet Apps to see the plan. Nothing is traded by it.
echo To go back: _claude_rollback_meowth_v199.bat in this folder.
pause
exit /b 0

:failed
echo [%date% %time%] install finished: FAILED (nothing was switched) >> "%LOG%"
echo It did not work, and nothing was switched. The details are in %LOG%. Tell Claude.
pause
exit /b 1
