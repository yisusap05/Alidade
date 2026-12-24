@echo off
cd /d "%~dp0"
set PYTHONHASHSEED=0
echo Building Alidade...
".venv\Scripts\pyinstaller.exe" Alidade.spec --clean --noconfirm || goto failed
echo Done: dist\Alidade\Alidade.exe

set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
    echo Inno Setup 6 isn't installed, so there are no installers.
    exit /b 0
)
"%ISCC%" /Q Alidade.iss || goto failed
"%ISCC%" /Q /DSmall Alidade.iss || goto failed
echo Done: installer\Alidade-Setup and installer\Alidade-Update. Upload both to the release.
exit /b 0

:failed
echo Build FAILED
exit /b 1
