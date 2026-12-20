@echo off
rem Install Meowth 1.11.0 (made by Claude 2026-12-20, strategy iteration 1). It sits in
rem C:\AI Agent\_staging\strategy_iteration_01_2026-12-20; double-click it and type INVEST.
rem 1.11.0 = 1.10.2 + the quiet rebalance: a holding that is off its target by less than 1% of the pot is left
rem alone (no small trims; small top-ups only from money that is really free). WHICH funds Meowth picks does not
rem change. See Meowth_v1.11.0\docs\CHANGES_1.11.0.md.
rem   1. unpacks Meowth_v1.11.0 into Meowth's home folder (from backups\Meowth) and checks every file
rem   2. copies the Python environment from the running version; checks that 1.11.0 loads; runs doctor
rem   3. the read-only Robinhood check (places nothing). Meowth only invests with a version that passed it.
rem      If it does not pass, NOTHING is switched: the check is run again with the version you have.
rem   4. copies CURRENT and config.toml to _backup_before_claude\iteration01_v1.11.0, adds the line
rem      rebalance_band = 0.01 to config.toml (left alone if you already set one), checks the settings again,
rem      points CURRENT at 1.11.0, asks the running Meowth to stop (it finishes what it is doing), starts it again
rem      through its Windows task
rem   5. waits until Meowth reports 1.11.0; if it does not, the version before AND config.toml are put back
rem NOT touched: every limit, the list, the monthly rule, the Event guard, the file that allows real-money
rem investing, positions, orders, logs, keys. This file places no order.
rem Exit code 0 only when Meowth runs 1.11.0 (or already did). Undo: Rollback_Meowth_v1.11.0.bat (next to this file)
setlocal EnableExtensions
set "RC=1"
set "HOME_DIR=C:\AI Agent\Meowth"
if not "%~1"=="" set "HOME_DIR=%~1"
set "ZIP=C:\AI Agent\backups\Meowth\Meowth_v1.11.0_release_2026-12-20.zip"
if not "%~2"=="" set "ZIP=%~2"
set "HANDSFREE="
if "%TANK%"=="1" set "HANDSFREE=1"
set "NEWNAME=Meowth_v1.11.0"
set "NEW=%HOME_DIR%\%NEWNAME%"
set "BACKUP=%HOME_DIR%\_backup_before_claude\iteration01_v1.11.0"
set "LOG=%HOME_DIR%\logs\claude_install_v1110.txt"
set "PY=%NEW%\.venv\Scripts\python.exe"
set "TOOL=%NEW%\tools\release_tool_1110.py"
title Install Meowth 1.11.0
if not exist "%HOME_DIR%\CURRENT" goto nohome
set "OLD="
for /f "usebackq delims=" %%v in ("%HOME_DIR%\CURRENT") do if not defined OLD set "OLD=%%v"
if /i "%OLD%"=="%NEWNAME%" goto already
if /i "%OLD%"=="Meowth_v1.10.0" goto oldok
if /i "%OLD%"=="Meowth_v1.10.1" goto oldok
if /i "%OLD%"=="Meowth_v1.10.2" goto oldok
goto wrongversion
:oldok
set "OLDDIR=%HOME_DIR%\%OLD%"
set "OLDPY=%OLDDIR%\.venv\Scripts\python.exe"
if not exist "%OLDPY%" goto noold
if exist "%TOOL%" goto intro
if not exist "%ZIP%" goto nopackage
:intro
echo.
echo   Meowth 1.11.0
echo   -------------
echo   What changes:  the quiet rebalance. A holding that is off its target by
echo                  less than 1%% of the pot is left alone: no small trims, and
echo                  small top-ups only from money that is really free.
echo                  (2026-12-15: a 100 dollar deposit set off 16 orders. Now: 2.)
echo                  One line is added to config.toml: rebalance_band = 0.01
echo   What does NOT change: which funds Meowth picks, every limit, the list,
echo                  the Event guard, positions and orders.
echo.
echo   Installing restarts Meowth. It is off for about a minute.
echo.
set "ANSWER="
set /p "ANSWER=  Type INVEST and press Enter to install, or just press Enter to cancel: "
if /i not "%ANSWER%"=="INVEST" goto cancelled
echo.
if not exist "%BACKUP%" mkdir "%BACKUP%"
if not exist "%HOME_DIR%\logs" mkdir "%HOME_DIR%\logs"
echo [%date% %time%] install of Meowth 1.11.0 started (INVEST was typed), over %OLD% > "%LOG%"
if exist "%TOOL%" goto unpacked
echo Unpacking Meowth 1.11.0...
"%OLDPY%" -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "%ZIP%" "%HOME_DIR%" >> "%LOG%" 2>&1
:unpacked
if not exist "%TOOL%" goto unpackfailed
echo Checking every file of Meowth 1.11.0...
"%OLDPY%" "%TOOL%" check
if errorlevel 1 goto notasbuilt
echo Copying the Python environment from %OLD%. This can take a minute...
robocopy "%OLDDIR%\.venv" "%NEW%\.venv" /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 >> "%LOG%" 2>&1
if not exist "%PY%" goto novenv
cd /d "%NEW%"
"%PY%" -c "import meowth, meowth.drift, meowth.adopted, meowth.runner, meowth.newsdesk, meowth.news_side, meowth.commands, meowth.window, meowth.mcp_client; assert meowth.__version__ == '1.11.0'; import meowth.roundtable as r; assert r.REVISION == 4 and 'news' in r.COMMAND_WORDS" >> "%LOG%" 2>&1
if errorlevel 1 goto loadfailed
echo Checking the installation...
"%PY%" -m meowth doctor --home "%HOME_DIR%" >> "%LOG%" 2>&1
if errorlevel 1 goto doctorfailed
"%PY%" "%TOOL%" signin "%HOME_DIR%"
if not errorlevel 1 goto brokercheck
if defined HANDSFREE goto signinout
echo If a Robinhood sign-in page opens in your browser now, sign in there within 5 minutes.
:brokercheck
echo Checking Robinhood (read-only, places nothing)...
"%PY%" -m meowth doctor --broker --home "%HOME_DIR%" >> "%LOG%" 2>&1
if errorlevel 1 goto brokerfailed
copy /y "%HOME_DIR%\CURRENT" "%BACKUP%\CURRENT_before_v1110.txt" >nul
copy /y "%HOME_DIR%\config.toml" "%BACKUP%\config_before_v1110.toml" >nul
if not exist "%BACKUP%\CURRENT_before_v1110.txt" goto backupfailed
if not exist "%BACKUP%\config_before_v1110.toml" goto backupfailed
"%PY%" "%TOOL%" band "%HOME_DIR%" 0.01
if errorlevel 1 goto bandfailed
"%PY%" -m meowth doctor --home "%HOME_DIR%" >> "%LOG%" 2>&1
if errorlevel 1 goto bandfailed
findstr /c:"v1.11.0 |" "%HOME_DIR%\CHANGELOG.md" >nul 2>&1
if errorlevel 1 >>"%HOME_DIR%\CHANGELOG.md" echo - v1.11.0 ^| 2026-12-20 ^| project-thread-strategy-iteration-01 ^| Meowth 1.11.0, built by Claude as strategy iteration 1 (owner's words of 2026-12-20: 'rethink the designs of Meowth and Zapp and make them more efficient and effective with every iteration'); = 1.10.2 + the quiet rebalance (meowth\drift.py): a holding off its target by less than rebalance_band of the pot is left alone, small top-ups only from free money; config.toml: rebalance_band = 0.01 added. The monthly rule, the list and every limit are unchanged; see Meowth_v1.11.0\docs\CHANGES_1.11.0.md. Rollback: Rollback_Meowth_v1.11.0.bat in C:\AI Agent\_staging\strategy_iteration_01_2026-12-20.
>"%HOME_DIR%\CURRENT" echo %NEWNAME%
echo [%date% %time%] CURRENT now names %NEWNAME% >> "%LOG%"
"%PY%" -m meowth running --home "%HOME_DIR%" >nul 2>&1
if errorlevel 1 goto starttask
echo Asking the running Meowth to stop (it finishes what it is doing)...
echo stop> "%HOME_DIR%\SHUTDOWN"
set /a TRIES=0
:waitstop
if not exist "%HOME_DIR%\data\meowth.pid" goto starttask
set /a TRIES+=1
if %TRIES% GTR 120 goto oldnotstopped
ping -n 3 127.0.0.1 >nul
goto waitstop
:starttask
ping -n 4 127.0.0.1 >nul
schtasks /run /tn "Meowth" >> "%LOG%" 2>&1
echo Waiting until Meowth 1.11.0 reports (up to 5 minutes)...
set /a TRIES=0
:waitnew
ping -n 6 127.0.0.1 >nul
"%PY%" "%TOOL%" reports "%HOME_DIR%" 1.11.0
if not errorlevel 1 goto installed
set /a TRIES+=1
if %TRIES% LSS 60 goto waitnew
goto newnotreporting

:installed
echo [%date% %time%] install finished: OK, Meowth 1.11.0 reports >> "%LOG%"
echo.
echo ================================================================
echo  Meowth 1.11.0 is installed and running. One setting was added
echo  (rebalance_band = 0.01); everything else is as you left it.
echo  To go back: Rollback_Meowth_v1.11.0.bat in this folder.
echo ================================================================
set "RC=0"
goto end

:already
echo Meowth is already on 1.11.0, so there is nothing to install. Nothing was changed.
set "RC=0"
goto end

:nohome
echo Meowth's home folder was not found at %HOME_DIR%. Nothing was changed.
goto end

:wrongversion
echo Meowth is on "%OLD%". This update is made for 1.10.0, 1.10.1 and 1.10.2. Nothing was changed. Tell Claude.
goto end

:noold
echo The Python environment of %OLD% was not found. Nothing was changed. Tell Claude.
goto end

:nopackage
echo The Meowth 1.11.0 package was not found:
echo   %ZIP%
echo Nothing was changed. Tell Claude.
goto end

:cancelled
echo Cancelled. Nothing was changed.
goto end

:unpackfailed
echo [%date% %time%] FAILED: the package could not be unpacked >> "%LOG%"
echo Meowth 1.11.0 could not be unpacked. Meowth runs as before. The details are in %LOG%. Tell Claude.
goto end

:notasbuilt
echo [%date% %time%] FAILED: the files of 1.11.0 are not as built >> "%LOG%"
echo Meowth runs as before. Tell Claude.
goto end

:novenv
echo [%date% %time%] FAILED: no python.exe in the new environment >> "%LOG%"
echo The Python environment could not be copied. Meowth runs as before. The details are in %LOG%. Tell Claude.
goto end

:loadfailed
echo [%date% %time%] FAILED: Meowth 1.11.0 does not load with this Python >> "%LOG%"
echo Meowth 1.11.0 does not load. Nothing was switched; Meowth runs as before. The details are in %LOG%. Tell Claude.
goto end

:doctorfailed
echo [%date% %time%] FAILED: doctor found a problem with 1.11.0 >> "%LOG%"
echo The installation check found a problem. Nothing was switched; Meowth runs as before.
echo The details are in %LOG%. Tell Claude.
goto end

:signinout
echo [%date% %time%] STOPPED: the Robinhood sign-in has run out; the Robinhood check was not started >> "%LOG%"
echo The Robinhood sign-in has run out, and nobody is here to sign in. Nothing was switched.
echo NEXT: run sign_in_again_meowth.bat in %HOME_DIR%, sign in, then this update can run again.
goto end

:brokerfailed
echo [%date% %time%] the read-only Robinhood check did not pass for 1.11.0; nothing is switched >> "%LOG%"
echo The read-only Robinhood check did not pass for 1.11.0, so nothing was switched.
echo Running the same check with %OLD%, so that it can carry on as before...
cd /d "%OLDDIR%"
"%OLDPY%" -m meowth doctor --broker --home "%HOME_DIR%" >> "%LOG%" 2>&1
if errorlevel 1 goto brokerboth
echo [%date% %time%] %OLD% passes the check: it is as it was >> "%LOG%"
echo %OLD% passes the check, so Meowth is exactly as it was. The details are in %LOG%. Tell Claude.
goto end

:brokerboth
echo [%date% %time%] %OLD% does not pass the check either >> "%LOG%"
echo %OLD% does not pass the check right now either. The usual reasons: the Robinhood sign-in
echo has run out, or the internet is down. Meowth carries on as it is now. After its next restart
echo it invests again only once the check passes.
echo NEXT: if the sign-in ran out, run sign_in_again_meowth.bat in %HOME_DIR%. Then run this file again.
goto end

:bandfailed
echo [%date% %time%] FAILED: the rebalance_band setting could not be added or the settings do not check out >> "%LOG%"
copy /y "%BACKUP%\config_before_v1110.toml" "%HOME_DIR%\config.toml" >nul
echo The new setting could not be added, so nothing was switched. config.toml is as it was;
echo Meowth runs as before. The details are in %LOG%. Tell Claude.
goto end

:backupfailed
echo [%date% %time%] FAILED: CURRENT could not be copied to the backup folder >> "%LOG%"
echo The safety copy of CURRENT could not be made, so nothing was switched.
goto putbackcheck

:oldnotstopped
echo [%date% %time%] FAILED: the running Meowth did not stop within 4 minutes >> "%LOG%"
echo The running Meowth did not stop within 4 minutes. Putting things back to %OLD%...
goto putback

:newnotreporting
echo [%date% %time%] FAILED: Meowth 1.11.0 did not report within 5 minutes >> "%LOG%"
echo Meowth 1.11.0 did not report within 5 minutes. Putting %OLD% back...
goto putback

:putback
>"%HOME_DIR%\CURRENT" echo %OLD%
copy /y "%BACKUP%\config_before_v1110.toml" "%HOME_DIR%\config.toml" >nul
echo [%date% %time%] config.toml is the copy from before the install again >> "%LOG%"
echo [%date% %time%] CURRENT names %OLD% again >> "%LOG%"
cd /d "%OLDDIR%"
"%OLDPY%" -m meowth running --home "%HOME_DIR%" >nul 2>&1
if errorlevel 1 goto putbackcheck
echo stop> "%HOME_DIR%\SHUTDOWN"
set /a TRIES=0
:putbackwait
if not exist "%HOME_DIR%\data\meowth.pid" goto putbackcheck
set /a TRIES+=1
if %TRIES% GTR 120 goto putbackstuck
ping -n 3 127.0.0.1 >nul
goto putbackwait
:putbackcheck
echo Running the read-only Robinhood check with %OLD%, so that it can carry on as before...
cd /d "%OLDDIR%"
"%OLDPY%" -m meowth doctor --broker --home "%HOME_DIR%" >> "%LOG%" 2>&1
if errorlevel 1 echo NOTE: that check did not pass. %OLD% runs, but invests again only once the check passes.
"%OLDPY%" -m meowth running --home "%HOME_DIR%" >nul 2>&1
if not errorlevel 1 goto putbackdone
ping -n 4 127.0.0.1 >nul
schtasks /run /tn "Meowth" >> "%LOG%" 2>&1
:putbackdone
echo [%date% %time%] install finished: FAILED, %OLD% was put back >> "%LOG%"
echo The update was NOT installed. Meowth %OLD% is running again. The details are in %LOG%. Tell Claude.
goto end

:putbackstuck
echo [%date% %time%] FAILED: Meowth has not stopped; CURRENT names %OLD% >> "%LOG%"
echo Meowth has not stopped yet. It stops as soon as it sees the request.
echo NEXT: when it has stopped, run start_meowth.bat in %HOME_DIR%. Tell Claude.
goto end

:end
echo.
pause
endlocal & exit /b %RC%
