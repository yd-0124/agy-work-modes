@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
set "PY_EXE="
if defined AGY_PYTHON_EXE set "PY_EXE=%AGY_PYTHON_EXE%"
set "PY_CONFIG=%USERPROFILE%\.gemini\antigravity\plugin_data\agy-work-modes\python-path.txt"
if defined PLUGIN_DATA set "PY_CONFIG=%PLUGIN_DATA%\python-path.txt"
if not defined PY_EXE if exist "%PY_CONFIG%" set /p "PY_EXE="<"%PY_CONFIG%"
if not defined PY_EXE for /f "delims=" %%P in ('where python.exe 2^>nul') do (
    echo "%%~P" | findstr /i "WindowsApps" >nul
    if errorlevel 1 if not defined PY_EXE set "PY_EXE=%%~P"
)
if not defined PY_EXE (
    >&2 echo [agy-work-modes] Configure Python with scripts\configure-python.ps1 or set AGY_PYTHON_EXE.
    exit /b 127
)
"%PY_EXE%" -u %*
exit /b %ERRORLEVEL%
