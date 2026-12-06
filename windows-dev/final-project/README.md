# Nexus 6 engineering guide

The prototype lets a user raise a phone and speak without a wake word. The phone decides when to open the microphone and when a recording is accepted. In Windows speech mode the computer transcribes the confirmed recording offline. Other modes use the phone's recognizer. The computer builds a reviewable draft and sends a notification back to the phone.

Target hardware is a Nexus 6 running Android 7.1.1 (API 25, 32-bit ARM). The team build uses package `edu.rutgers.ondevice.probe.diagnostic`. For installation and the first live turn, use the [demo guide](demo/README.md).

## Where to work

The four teammates can share three technical areas.

| Area | Code | What it produces |
| --- | --- | --- |
| Sensing and gesture decisions | `Standby.java`, `SensorCapture.java`, `PosePilot.java`, `DailyWalk.java`, `DemoFlip.java` | Trigger decisions and timestamped sensor traces. A deliberate flip can cancel a demo turn. |
| Speech and user feedback | `SpeechWindow.java`, `VoiceEngine.java`, `DemoTurn.java`, `DemoResultReceiver.java`, [desktop demo](demo/) | An offline transcript after acceptance, a draft for review and a notification receipt. |
| Evaluation | [Benchmarks](benchmarks/), [analysis scripts](scripts/), [Windows tools](../../windows-tests/) | Controlled speech comparisons, gesture counts, stop reasons and latency measurements. |

The Java files are in [the Android source directory](android/src/edu/rutgers/ondevice/probe/). A learned pose model and general recognition of questions, tasks and ideas remain proposals.

## Choose a phone mode

| Button | Trigger and behavior |
| --- | --- |
| **Voice trial** | A change from far to near starts a foreground recording. Replay or manually save the clip on the diagnostic screen. |
| **Standby A (proximity)** | Keeps proximity detection enabled. A fresh transition from far to near starts recording. |
| **Standby B (motion + proximity)** | Pickup or tilt enables proximity detection for up to three seconds. A fresh far-to-near transition within the window starts recording. |
| **USB demo (stop on FAR)** | Uses the B trigger. Moving away for 350 ms requests an early stop. A stable flip can discard the turn. |
| **USB demo (ignore FAR)** | Uses the same trigger and cancellation gesture. Moving away does not request a stop. |
| **USB demo (Windows speech)** | The same motion and proximity trigger starts capture. A sustained FAR signal or a speech endpoint closes the microphone. Two pulses confirm the private USB audio handoff. The Windows host runs the recognizer. |
| **Pose trial** or **Walk trial** | Collects labeled sensor data and records potential triggers without opening the microphone. |

Stop an active mode before switching. Standby can work with the screen off and must be armed again after a reboot or process restart. A phone already covered when proximity detection begins needs a fresh far-to-near transition.

## Data and timing

- **Audio.** The phone reads 16 kHz mono PCM16 in 20 ms frames. Both routes allow about 3.5 s for speech to begin and cap capture at 8 s. Windows speech uses an adaptive noise floor and 700 ms of quiet for endpoint detection. The phone recognizer uses its original one-second endpoint. The FAR gesture can close either stop-on-FAR mode earlier.
- **Desktop handoff.** Events in the app's private `files/demo/events/` directory carry an event ID, utterance ID, kind and timestamp. The terminal commit carries text for a phone decode or a bounded mono PCM buffer for a Windows decode. Audio stays in memory until acceptance. The phone cleans its private audio copy after draft delivery, when standby is stopped, or when a running cleanup sweeps a five-minute-old entry. The host stores text and stage timings in SQLite and keeps raw audio in memory. The host returns one draft per utterance ID.
- **Diagnostic logging.** The English source adds `files/demo/captures/<utterance_id>.json` for each recorded demo turn. Match the ID to `demo_outcome` in `files/demo/traces/`. The trace records the FAR policy, stop request and terminal outcome. The capture file records the stop branch actually taken. Neither contains speech content. A process kill or setup failure can leave a missing record.

| Capture field | Interpretation |
| --- | --- |
| `stop` | `FAR_BEFORE_START`, `FAR`, `SILENCE`, `NO_SPEECH_TIMEOUT`, `LIMIT`, `CAPTURE_ERROR` or `ABORT`. Check the outcome separately for a cancellation after capture. |
| `near_boottime_ns` | Proximity event time in nanoseconds since boot. |
| `first_read_ms` | Time from the near event to the first microphone read. |
| `mic_open_ms`, `mic_release_ms` | Milliseconds since boot. Subtract to estimate how long the microphone was active. |
| `audio_ms`, `speech_confirmed_audio_ms` | Duration of sampled audio and the offset when the rule first confirmed speech. A negative timing value indicates that the event was unavailable. |

## Check a change

From this directory, run the following with Python 3.9 or newer. Use `python3` on macOS or `py -3` on Windows if needed.

```sh
python -B -m unittest discover -s demo -v
python -B benchmarks/check_demo_turn.py
```

One Python test needs local HTTP on the loopback interface. The second command needs a JDK with `java` and `javac` on PATH. It tests the production demo logic with simulated sensors and USB. For diagnostic builds, use the procedure in the [team guide](../../README.md). The legacy `scripts/read_trials.py` reads the standard package and uses a 2.5 s reference window. It cannot export the team app's trial data without adaptation.

Keep historical device measurements separate from tests of this English build. See [results and limitations](../../verified-results/RESULTS.md) and the [next experiment](../PLAN-DRAFT.md).
