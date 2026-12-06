# Windows USB speech demo

Extract the complete kit on a Windows x64 computer. Use a USB data cable, 64-bit Python 3.9 or newer, and Android SDK Platform-Tools. If `adb` is outside your Android SDK, put its `platform-tools` folder on PATH. [Python for Windows](https://www.python.org/downloads/windows/) · [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools)

1. Connect the Nexus 6, unlock it and approve USB debugging for this computer. Close earlier USB demo hosts so that only one dashboard is reading the phone.
2. Double-click **Start-Desktop-Voice.cmd**. This verifies the APK, installs it if needed, opens **Nexus 6 Lab Diagnostic**, and starts the computer dashboard. If the diagnostic app is already installed, the launcher waits for the phone to be idle, then updates the app in place. Android checks the signing key and version during an update.
3. Once the dashboard reports a ready recognizer and a connected phone, tap **USB demo (Windows speech)** on the phone. Allow microphone access. Leave the top sensor uncovered, then raise the phone to your cheek. Speak naturally in English after one pulse. Lower the phone when finished. Two pulses confirm transfer of that turn to Windows for local recognition. A screen-down flip held for 350 ms before confirmation cancels it.
4. Read the transcript and draft on the dashboard. Try a second request with a different name, time or intent. Tap **Stop standby** on the phone and press **Ctrl+C** in the Windows console when done.

For a computer-only preflight, run `Start-Desktop-Voice.cmd --prepare-only` in a terminal. It verifies the APK and checks that the Windows recognizer can load. The standard setup reuses the English Vosk model inside the APK and extracts the SHA-256-verified Windows library. If the wheel is missing, the launcher downloads it from PyPI once. For offline first use, put `vosk-0.3.45-py3-none-win_amd64.whl` in the kit's `runtime-assets` folder or your Downloads folder. [Pinned Windows runtime](https://pypi.org/project/vosk/0.3.45/#files)

The optional `windows-tests/Setup-Whisper.cmd` installs and checks a local Whisper English model. A successful setup selects it on the next launch. Use `set NEXUS_ASR_BACKEND=vosk` in Command Prompt before launching to use Vosk explicitly. The dashboard runs on this computer; the default draft generator uses local templates.
