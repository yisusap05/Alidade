@echo off

cd /d "%~dp0"
set ACTION=--install-menu
if /i "%~1"=="remove" set ACTION=--remove-menu

".venv\Scripts\python.exe" main.py %ACTION%
if %errorLevel% equ 0 (
    echo Done. In Windows 11 it is under "Show more options".
) else (
    echo The menu could not be changed.
)
pause
