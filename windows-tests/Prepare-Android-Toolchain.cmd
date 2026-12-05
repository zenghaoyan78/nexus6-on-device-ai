@echo off
setlocal
call "%~dp0Find-Python.cmd"
if errorlevel 1 exit /b 1
"%NEXUS_PY%" %NEXUS_FLAGS% -X utf8 -B -u "%~dp0prepare_android_toolchain.py" %*
set "RESULT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RESULT%
