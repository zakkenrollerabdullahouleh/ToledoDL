@echo off
cd /d "%~dp0"
REM Prefer a stable Python (3.13 or 3.12); fall back to whatever "python" is.
set PY=
py -3.13 --version >nul 2>nul
if not errorlevel 1 set PY=py -3.13
if not defined PY (
  py -3.12 --version >nul 2>nul
  if not errorlevel 1 set PY=py -3.12
)
if not defined PY set PY=python
echo Using: %PY%
%PY% --version

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist ToledoDL.spec del ToledoDL.spec
if exist .buildenv rmdir /s /q .buildenv

%PY% -m venv .buildenv
if errorlevel 1 (echo Could not create the build environment. & pause & exit /b 1)
call .buildenv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install playwright requests pyinstaller
python -m PyInstaller --noconfirm --onedir --windowed --name ToledoDL --collect-all playwright toledo_dl.py
if errorlevel 1 (echo Build failed. & pause & exit /b 1)

echo.
if exist dist\ToledoDL\_internal\python*.dll (echo Python DLL found - good.) else (echo WARNING: no python DLL in dist\ToledoDL\_internal)
echo Done. Your app is in dist\ToledoDL\  (zip that whole folder and share it)
pause
