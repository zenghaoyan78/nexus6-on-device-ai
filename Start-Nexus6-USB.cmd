@echo off
setlocal
call "%~dp0windows-tests\Find-Python.cmd"
if errorlevel 1 exit /b 1
"%NEXUS_PY%" %NEXUS_FLAGS% -X utf8 -B -u "%~dp0Verify-Nexus6-USB.py" %*
set "RESULT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RESULT%
