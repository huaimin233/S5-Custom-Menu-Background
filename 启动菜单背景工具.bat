@echo off
setlocal
cd /d "%~dp0"

set "PY="

where python >nul 2>&1
if not errorlevel 1 (
    python -c "import PIL" >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if defined PY goto :launch

where py >nul 2>&1
if not errorlevel 1 (
    py -3 -c "import PIL" >nul 2>&1
    if not errorlevel 1 set "PY=py -3"
)
if defined PY goto :launch

where python >nul 2>&1
if not errorlevel 1 (
    python --version >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if defined PY goto :install_deps

where py >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto :install_deps

echo [ERROR] Python 3 not found. Please install Python 3.10+ and add it to PATH.
pause
exit /b 1

:install_deps
echo Pillow not found. Installing dependencies from requirements.txt...
%PY% -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo [ERROR] Failed to install Pillow. Run: %PY% -m pip install -r requirements.txt
    pause
    exit /b 1
)

:launch
%PY% "menu_bg_gui.py"
if errorlevel 1 pause
