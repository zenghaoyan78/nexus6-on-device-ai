# Nexus 6 on-device voice assistant

**On-Device AI · Nexus 6 · English team release · 5 December 2026**

[Download the Windows demo kit with the signed APK](https://drive.google.com/file/d/1EJPbQpy2eGmxeBU3leA8eGnFHy11MA8s/view) · [Windows setup](Desktop-Voice.md) · [Speech benchmarks](verified-results/desktop-speech.md) · [System design](windows-dev/final-project/README.md) · [Next experiment](windows-dev/PLAN-DRAFT.md)

Use the kit for the live demo. This repository contains the source, measurements and offline preview.

Raise the phone, speak in English and review the draft on the computer. The Nexus 6 gates the microphone with motion and proximity. In **Windows speech** mode it holds the recording through the cancellation window, then hands the accepted audio to a recognizer running on the USB-connected computer. The computer displays the transcript and draft and returns a notification to the phone. The original phone-only recognition modes are also available.

## Start without the phone

Extract the whole ZIP. Open **Demo-Rehearsal.html** in a browser to watch sample requests and a cancellation. You need no account, microphone or software installation. The events are simulated.

## Run the live demo

Use the team’s Nexus 6, a USB data cable, Python 3.9+ and Android Platform Tools. Enable USB debugging on the phone and authorize the computer. Check that `adb -d get-state` returns `device`. The default demo works offline and needs no API key.

| Computer | Launch from the extracted folder |
| --- | --- |
| Windows x64, recommended for the live demo | Double-click `Start-Desktop-Voice.cmd`. See [Windows setup and preflight](Desktop-Voice.md). |
| macOS | Run `python3 windows-dev/final-project/demo/start_demo.py`. Check or install with option 3, then run it again and choose 2. |

The bundled APK is a diagnostic lab build with package `edu.rutgers.ondevice.probe.diagnostic`. The Windows speech launcher verifies its checksum and can install it or update the same signed package in place. Android enforces signing compatibility. For phone-only transcription, use the original USB launcher and [demo guide](windows-dev/final-project/demo/README.md).

1. In the Windows dashboard, wait for the USB connection and **PC speech ready**. On the phone tap **USB demo (Windows speech)**, allow microphone access and lock the phone. Uncover the top sensor, then raise the phone to your cheek.
2. After **one vibration**, say “Email Alex that I will be ten minutes late.” Lower the phone.
3. **Two vibrations** mean the cancellation window has closed. Check the draft on the computer and the notification on the phone.
4. On a second attempt, flip the phone screen down and hold it steady before the two vibrations. Expect **three vibrations**, no transcript and no new draft. Use **Stop standby** when done.

## Record a comparison sample

Use the separate **Voice trial** button. Check that the page title says **Diagnostic voice trial**. After speaking, tap **Replay**, then **Save WAV** before **Try again**. Each save replaces the last sample in the app. This foreground test does not check the locked-screen stopping rule.

For the optional two-model comparison on 64-bit Windows, first run `windows-tests/Compare-ASR-Models.cmd`. Initial setup needs network access and the Microsoft Zira Desktop voice. Run `windows-tests/Quick-Voice-Trials.cmd` and wait for READY before making three new saves. For one already saved clip, run `windows-tests/Compare-Saved-Trial.cmd`. Both comparisons decode on the computer. `Compare-Phone-ASR.cmd` benchmarks fixed inputs on the phone.

## Choose where to contribute

| If you’re working on… | Read first |
| --- | --- |
| How the Android and desktop components fit together | [System and code map](windows-dev/final-project/README.md) |
| Gesture detection, microphone timing or the next pilot | [Proposed tests](windows-dev/PLAN-DRAFT.md) |
| Results, denominators and limits | [Measurements](verified-results/RESULTS.md) |
| Building or changing code | [Development guide](windows-dev/README.md) and [team conventions](windows-dev/AGENTS.md) |

The measured Windows baseline uses a warm Vosk small English model. A separately installed local faster-whisper model is available for comparison. For the next live check, try one email and one reminder with different names and times, then discard a third turn. Check both the transcript and the draft. The dashboard reports the phone's microphone-release-to-notification interval separately from PC decoding. [Speech and noise measurements](verified-results/desktop-speech.md) · [Endpoint replay](verified-results/desktop-endpoint.md)

## Build from source

Most teammates can use the bundled APK. To check an Android code change on Windows or macOS, install JDK 17, set `ANDROID_HOME` to an Android SDK with platform 25 and build tools 33.0.2, and run the following from the extracted folder. Initial downloads require network access.

```sh
python -B windows-dev/final-project/scripts/build_probe.py --diagnostic --unsigned
python -B -m unittest discover -s windows-tests
python -B -m unittest discover -s windows-dev/final-project/demo
python -B windows-dev/final-project/benchmarks/check_demo_turn.py
```

Use `python3` on macOS or `py -3` on Windows as needed. The unsigned build in `windows-dev/.runtime/nexus6/` is for compile checks. For a signed Windows development build, run `Run-Windows-Development.cmd` and review any SDK license prompts. This also runs the Windows speech benchmarks. A new local signing key cannot update a build signed by the device owner's key. Build in a separate working copy so the demo launcher continues using the supplied APK.

## Release notes

The signed desktop-speech build was compiled for Android API 25. Checks covered acceptance, late cancellation, capture reasons, audio expiry, repeated USB delivery and creation of a draft from real offline recognition. The public results identify which tests used replay. Full gesture-to-notification timing on the new APK still needs a physical handset run. The optional HTTP draft-provider test could not connect to loopback in the build environment.

Use a branch and a pull request for changes. Keep raw recordings, traces, credentials and signing keys out of Git. See [third-party components](THIRD-PARTY.md).
