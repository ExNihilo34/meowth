@echo off
REM First-time setup for Meowth. Safe to run again: tests run in dry-run mode with your keys removed.
cd /d "%~dp0"
where python >nul 2>nul || (echo Python not found. Install Python 3.11+ from python.org and tick 'Add python.exe to PATH'. & pause & exit /b 1)
if not exist .venv (python -m venv .venv || (echo Could not create .venv & pause & exit /b 1))
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
if exist requirements.txt python -m pip install -r requirements.txt
python -m pip install pytest >nul
REM A previous run that was closed early may have left the keys file parked: put it back first.
REM (no .env: restore; an empty .env left by that run: replace it; an edited .env: keep it, save the old copy)
if exist .env.parked if not exist .env ren .env.parked .env
if exist .env.parked for %%A in (.env) do if %%~zA==0 (del .env & ren .env.parked .env)
if exist .env.parked (ren .env.parked .env.previous & echo Found .env and a parked copy from an interrupted run: kept .env and saved the older copy as .env.previous.)
if not exist .env if exist .env.example (copy .env.example .env >nul & echo Created .env - open it in Notepad and add your keys.)
echo Running the agent's tests in DRY-RUN mode (no real actions; your .env is parked and your keys are not visible to the tests)...
setlocal
set DRY_RUN=1
set TRIUMVIRATE_SANDBOX=1
for /f "tokens=1 delims==" %%k in ('set') do (echo %%k | findstr /i "KEY TOKEN SECRET PASSWORD CREDENTIAL WEBHOOK" >nul && set "%%k=")
REM Park the real .env while the tests run and leave an empty one, so a .env loader in the code finds nothing.
if exist .env ren .env .env.parked
type nul > .env
REM --import-mode=importlib: the same way Triumvirate ran them; two test files may share a name (tests\acceptance\test_core.py and tests\unit\test_core.py)
python -m pytest tests --import-mode=importlib -p no:cacheprovider
if errorlevel 1 (echo. & echo SOME TESTS FAILED. The agent may still run, but show this window to your assistant before relying on it. & set RESULT=1) else (set RESULT=0)
if exist evals\heldout (
  python -m pytest evals\heldout --import-mode=importlib -p no:cacheprovider
  if errorlevel 1 (echo. & echo SOME HIDDEN CHECKS FAILED. Show this window to your assistant. & set RESULT=1)
)
del .env
if exist .env.parked ren .env.parked .env
endlocal & set RESULT=%RESULT%
echo.
if "%RESULT%"=="0" (echo Setup finished: all tests passed.) else (echo Setup finished with test failures - see above.)
echo To run commands later, open a command window in this folder and type:  .venv\Scripts\activate.bat
pause
