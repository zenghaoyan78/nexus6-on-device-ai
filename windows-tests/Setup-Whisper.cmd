@echo off
setlocal
call "%~dp0Find-Python.cmd"
if errorlevel 1 exit /b 1
if not "%~1"=="" goto custom
echo Preparing English Whisper for the USB demo. Initial setup downloads the model and Python packages.
echo If the NVIDIA runtime is missing, setup can download about 1 GB of GPU libraries into this demo folder.
"%NEXUS_PY%" %NEXUS_FLAGS% -B "%~dp0setup_whisper.py" --with-cuda
if errorlevel 1 goto failed
choice /c RQ /n /m "Whisper is ready. R = run the live USB demo now, Q = finish setup: "
if errorlevel 2 exit /b 0
call "%~dp0..\Start-Desktop-Voice.cmd"
exit /b %ERRORLEVEL%
:custom
"%NEXUS_PY%" %NEXUS_FLAGS% -B "%~dp0setup_whisper.py" %*
set "SETUP_RESULT=%ERRORLEVEL%"
pause
exit /b %SETUP_RESULT%
:failed
echo Whisper setup did not complete. Use Start-Desktop-Voice.cmd for the Vosk desktop demo.
pause
exit /b 1
