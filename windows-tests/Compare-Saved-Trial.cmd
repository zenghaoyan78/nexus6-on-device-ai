@echo off
setlocal
call "%~dp0Find-Python.cmd"
if errorlevel 1 exit /b 1
"%NEXUS_PY%" %NEXUS_FLAGS% -X utf8 -B -u "%~dp0compare_asr_models.py" --saved-trial %*
set "RESULT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RESULT%
