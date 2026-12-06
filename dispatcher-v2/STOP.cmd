@echo off
schtasks /End /TN UsinskDispatcher_INT205 >nul 2>nul
schtasks /Delete /TN UsinskDispatcher_INT205 /F
pause
