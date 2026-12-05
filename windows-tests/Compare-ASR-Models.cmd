@echo off
setlocal
call "%~dp0Find-Python.cmd"
if errorlevel 1 exit /b 1
echo Downloads missing Vosk models and the Windows wheel for offline replay.
"%NEXUS_PY%" %NEXUS_FLAGS% -X utf8 -B -u "%~dp0compare_asr_models.py" --fetch %*
set "RESULT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RESULT%
