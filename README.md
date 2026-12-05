# Nexus 6 on-device voice assistant

**On-Device AI · Nexus 6 · English team release · 5 December 2026**

[Download the English kit with the signed APK](https://drive.google.com/file/d/1wYJ6J_psHlRcgHzTCYKArhPD0zRTtMXg/view) · [System design](windows-dev/final-project/README.md) · [Test results](verified-results/RESULTS.md) · [Next experiment](windows-dev/PLAN-DRAFT.md)

This repository contains the source and an offline preview. For the live demo, extract the full kit from the link above, or copy its Nexus6Lab-Diagnostic.apk next to the checksum file here. The APK is separate from Git.

We’re building a voice assistant you can address without a wake word. A motion alert briefly enables the proximity sensor. A new far-to-near transition can start a recording. The phone transcribes English locally with Vosk small. A computer turns accepted text into a draft and returns a notification over USB. **You review the draft. Nothing is sent automatically.**

## Start without the phone

Extract the whole ZIP. Open **Demo-Rehearsal.html** in a browser to watch sample requests and a cancellation. You need no account, microphone or software installation. The events are simulated.

## Run the live demo

Use the team’s Nexus 6, a USB data cable, Python 3.9+ and Android Platform Tools. Enable USB debugging on the phone and authorize the computer. Check that `adb -d get-state` returns `device`. The default demo works offline and needs no API key.

| Computer | Launch from the extracted folder |
| --- | --- |
| Windows | Double-click `Start-Nexus6-USB.cmd`. |
| macOS | Run `python3 windows-dev/final-project/demo/start_demo.py`. Check or install with option 3, then run it again and choose 2. |

The bundled APK is a diagnostic lab build. Its package is `edu.rutgers.ondevice.probe.diagnostic`. The original standard app can remain installed. If the computer finds a different diagnostic version, stop and coordinate with the person responsible for the shared phone. Do not uninstall it or clear its data. See [the demo guide](windows-dev/final-project/demo/README.md).

1. Open **Nexus 6 Lab Diagnostic**. Tap **USB demo (stop on FAR)**, allow microphone access and lock the phone. Uncover the top sensor, then raise the phone to your cheek.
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

We’re keeping small provisionally. Our next question is whether lowering the phone cuts off the last words. Compare **USB demo (stop on FAR)** with **USB demo (ignore FAR)** using the same sentence. FAR means the proximity sensor no longer detects an object nearby. Both modes still enforce speech and duration limits.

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

The diagnostic app now records why capture ended, keyed to each turn. The English UI, clearer save control and stop-reason logging have been built and checked on a computer. **Phone measurements in this kit came from earlier builds.** We have not tested the English APK on the Nexus 6 yet.

Pre-release checks passed for 16 Windows tool tests, 7 capture outcomes, 5 flip scenarios and 7 demo scenarios. Ten of 11 desktop Python tests passed. The remaining test needs a local HTTP connection that the build environment blocked. The macOS launcher still needs a live test.

Use a branch and a pull request for changes. The Drive kit is a dated snapshot. Keep raw recordings, traces, credentials and signing keys out of Git. See [third-party components](THIRD-PARTY.md).
