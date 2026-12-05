@echo off
rem Called inside a launcher's SETLOCAL. Prefer the Windows Python Launcher.
set "NEXUS_FLAGS="
set "NEXUS_PY=py"
py -3 -c "import sys; assert sys.version_info >= (3,9)" >nul 2>nul
if not errorlevel 1 (
  set "NEXUS_FLAGS=-3"
  exit /b 0
)
set "NEXUS_PY=python"
python -c "import sys; assert sys.version_info >= (3,9)" >nul 2>nul
if not errorlevel 1 exit /b 0
set "NEXUS_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%NEXUS_PY%" exit /b 0
echo Install Python 3.9 or newer and reopen this launcher. Use 64-bit Python for Windows speech tests.
pause
exit /b 1
