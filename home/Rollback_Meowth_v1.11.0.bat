@echo off
rem Undo of Install_Meowth_v1.11.0.bat (made by Claude 2026-12-20, strategy iteration 1). Type BACK.
rem It points CURRENT back at the version that ran before 1.11.0 (the installer noted it in
rem _backup_before_claude\iteration01_v1.11.0\CURRENT_before_v1110.txt), asks Meowth to stop, runs the read-only
rem Robinhood check with that version (Meowth only invests with a version that passed it; it places nothing),
rem starts Meowth again through its Windows task and waits until it reports.
rem config.toml is put back to the copy made before the install (an older Meowth refuses to start with the
rem rebalance_band setting it does not know). Settings you changed AFTER the install must be made again.
rem This file places no order. Exit code 0 when Meowth runs the version before, or was not on 1.11.0 at all.
setlocal EnableExtensions
set "RC=1"
set "HOME_DIR=C:\AI Agent\Meowth"
if not "%~1"=="" set "HOME_DIR=%~1"
set "BACKUP=%HOME_DIR%\_backup_before_claude\iteration01_v1.11.0"
set "LOG=%HOME_DIR%\logs\claude_rollback_v1110.txt"
set "TOOL=%HOME_DIR%\Meowth_v1.11.0\tools\release_tool_1110.py"
title Meowth: back from 1.11.0
if not exist "%HOME_DIR%\CURRENT" goto nohome
set "NOW="
for /f "usebackq delims=" %%v in ("%HOME_DIR%\CURRENT") do if not defined NOW set "NOW=%%v"
if /i not "%NOW%"=="Meowth_v1.11.0" goto notonit
set "OLD="
if not exist "%BACKUP%\CURRENT_before_v1110.txt" goto nonote
for /f "usebackq delims=" %%v in ("%BACKUP%\CURRENT_before_v1110.txt") do if not defined OLD set "OLD=%%v"
if /i "%OLD%"=="Meowth_v1.10.0" goto oldok
if /i "%OLD%"=="Meowth_v1.10.1" goto oldok
if /i "%OLD%"=="Meowth_v1.10.2" goto oldok
goto nonote
:oldok
set "OLDVER=%OLD:Meowth_v=%"
set "OLDDIR=%HOME_DIR%\%OLD%"
set "OLDPY=%OLDDIR%\.venv\Scripts\python.exe"
if not exist "%OLDPY%" goto noold
if not exist "%OLDDIR%\meowth\__main__.py" goto noold
if not exist "%BACKUP%\config_before_v1110.toml" goto nonote
echo This puts Meowth back to %OLD% and config.toml back to the copy from before the install.
echo Meowth is off for about a minute.
echo.
set "ANSWER="
set /p "ANSWER=Type BACK and press Enter to go back, or just press Enter to cancel: "
if /i not "%ANSWER%"=="BACK" goto cancelled
if not exist "%HOME_DIR%\logs" mkdir "%HOME_DIR%\logs"
echo [%date% %time%] rollback from 1.11.0 to %OLD% started (BACK was typed) > "%LOG%"
copy /y "%HOME_DIR%\config.toml" "%BACKUP%\config_at_rollback_v1110.toml" >nul
>"%HOME_DIR%\CURRENT" echo %OLD%
echo [%date% %time%] CURRENT names %OLD% >> "%LOG%"
cd /d "%OLDDIR%"
"%OLDPY%" -m meowth running --home "%HOME_DIR%" >nul 2>&1
if errorlevel 1 goto recheck
echo Asking Meowth to stop (it finishes what it is doing)...
echo stop> "%HOME_DIR%\SHUTDOWN"
set /a TRIES=0
:waitstop
if not exist "%HOME_DIR%\data\meowth.pid" goto recheck
set /a TRIES+=1
if %TRIES% GTR 120 goto stuck
ping -n 3 127.0.0.1 >nul
goto waitstop
:recheck
copy /y "%BACKUP%\config_before_v1110.toml" "%HOME_DIR%\config.toml" >nul
echo [%date% %time%] config.toml is the copy from before the install >> "%LOG%"
echo Checking Robinhood with %OLD% (read-only, places nothing)...
"%OLDPY%" -m meowth doctor --broker --home "%HOME_DIR%" >> "%LOG%" 2>&1
if errorlevel 1 echo NOTE: that check did not pass. %OLD% runs, but invests again only once the check passes. Tell Claude.
ping -n 4 127.0.0.1 >nul
schtasks /run /tn "Meowth" >> "%LOG%" 2>&1
echo Waiting until Meowth %OLDVER% reports (up to 5 minutes)...
set /a TRIES=0
:waitold
ping -n 6 127.0.0.1 >nul
"%OLDPY%" "%TOOL%" reports "%HOME_DIR%" %OLDVER%
if not errorlevel 1 goto done
set /a TRIES+=1
if %TRIES% LSS 60 goto waitold
echo [%date% %time%] rollback: %OLD% did not report within 5 minutes >> "%LOG%"
echo CURRENT names %OLD%, but Meowth did not report within 5 minutes.
echo NEXT: run start_meowth.bat in %HOME_DIR% and tell Claude what its window says.
goto end

:done
echo [%date% %time%] rollback finished: OK, Meowth %OLDVER% reports >> "%LOG%"
echo.
echo Done. Meowth %OLDVER% is running again. config.toml is the copy from before the install.
set "RC=0"
goto end

:nohome
echo Meowth's home folder was not found at %HOME_DIR%. Nothing was changed.
goto end

:notonit
echo Meowth is on "%NOW%", not on 1.11.0, so there is nothing to undo. Nothing was changed.
set "RC=0"
goto end

:nonote
echo The note of which version ran before 1.11.0 is missing or names an unknown version.
echo Nothing was changed. Tell Claude.
goto end

:noold
echo The folder of %OLD% or its Python environment is missing, so nothing was changed. Tell Claude.
goto end

:cancelled
echo Cancelled. Nothing was changed.
goto end

:stuck
echo [%date% %time%] rollback: Meowth did not stop within 4 minutes; CURRENT names %OLD% >> "%LOG%"
echo Meowth has not stopped yet. It stops as soon as it sees the request.
echo NEXT: when it has stopped, run start_meowth.bat in %HOME_DIR%.
goto end

:end
echo.
pause
endlocal & exit /b %RC%
