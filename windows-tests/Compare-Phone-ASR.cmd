@echo off
setlocal
call "%~dp0Find-Python.cmd"
if errorlevel 1 exit /b 1
set "INSTALL_OPTION="
if "%~1"=="" set "INSTALL_OPTION=--install-diagnostic"
:retry
"%NEXUS_PY%" %NEXUS_FLAGS% -X utf8 -B -u "%~dp0compare_nexus_asr.py" %INSTALL_OPTION% %*
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="130" exit /b 130
if not "%RESULT%"=="0" if defined INSTALL_OPTION (
  choice /c RQ /m "R = retry   Q = exit"
  if errorlevel 2 exit /b %RESULT%
  goto retry
)
if "%~1"=="" pause
exit /b %RESULT%
