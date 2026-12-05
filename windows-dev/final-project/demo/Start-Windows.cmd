@echo off
setlocal
cd /d "%~dp0"
py -3 -c "import sys; sys.exit(sys.version_info[:2] < (3, 9))" >nul 2>&1
if errorlevel 1 goto python
py -3 -B -X utf8 start_demo.py
goto done
:python
python -c "import sys; sys.exit(sys.version_info[:2] < (3, 9))" >nul 2>&1
if errorlevel 1 goto missing
python -B -X utf8 start_demo.py
goto done
:missing
echo Install Python 3.9 or newer to start the USB demo.
echo For the offline preview, open Demo-Rehearsal.html in your browser.
pause
exit /b 1
:done
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
