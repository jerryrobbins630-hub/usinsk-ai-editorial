@echo off
setlocal
set "ROOT=%LOCALAPPDATA%\UsinskDispatcher"
if not exist "%ROOT%\dispatcher.py" (
    echo Existing dispatcher installation was not found.
    echo Run START.cmd for the first installation.
    pause
    exit /b 2
)
schtasks.exe /End /TN "UsinskDispatcher_INT205" >nul 2>&1
copy /Y "%~dp0dispatcher.py" "%ROOT%\dispatcher.py.new" >nul
if errorlevel 1 (
    echo Could not stage the update.
    pause
    exit /b 3
)
move /Y "%ROOT%\dispatcher.py.new" "%ROOT%\dispatcher.py" >nul
if errorlevel 1 (
    echo Could not replace dispatcher.py.
    pause
    exit /b 4
)
echo Dispatcher code updated. Local state.sqlite3 and reports were not changed.
schtasks.exe /Run /TN "UsinskDispatcher_INT205" >nul 2>&1
if errorlevel 1 (
    echo Scheduled task was not started. Run START.cmd if scheduling is missing.
) else (
    echo Scheduled dispatcher restarted.
)
pause
