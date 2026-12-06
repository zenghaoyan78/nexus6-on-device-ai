# When the Nexus 6 stops recording

The Windows speech capture mode detects the end of a sentence on the phone. Its detector suppresses low-frequency rumble in its energy measurement, estimates the starting noise floor, accepts brief gaps between voiced frames and closes the microphone after 700 ms of quiet. The recording transferred for ASR retains the original PCM. The same 350 ms FAR hold and 1.6 s flip-to-cancel window still apply.

## Acoustic replay

The Java benchmark feeds 20 ms PCM frames to the production Android endpoint classes using a host JDK. The first set contained 15 synthetic email recordings with three voices and five names. After choosing parameters on that set, we ran the unchanged detector on eight separately generated sentences with different commands. One sentence uses the same wording as the development set. For each recording, we varied the delay before speech (0 or 350 ms) and added either silence or simulated fan noise at 10 or 5 dB SNR.

| Separate eight-command set | Replays | Baseline reached natural stop | Windows mode reached natural stop | Baseline median after reference speech | Windows mode median after reference speech |
| --- | ---: | ---: | ---: | ---: | ---: |
| Clean | 16 | 16 | 16 | 1,000 ms | 705 ms |
| Fan, 10 dB | 16 | 0 | 16 | — | 635 ms |
| Fan, 5 dB | 16 | 0 | 16 | — | 605 ms |

All 48 Windows-mode replays detected speech and closed after the reference speech extent. With the old endpoint a steady fan kept the microphone open throughout the two seconds of appended background. In three separate four-second noise-only controls (silence and two noise levels), the old endpoint falsely started twice and Windows mode never started. The 15-recording tuning set also produced 90/90 complete Windows-mode captures. These are repeated acoustic conditions, not 138 independently spoken utterances.

The speech-end reference is the last 20 ms clean frame with RMS energy above 3% of that clip's peak frame RMS or 65 PCM counts, whichever is higher. It approximates the end of voiced audio. A human listener has not marked word boundaries. The test excludes sensor events, room acoustics, overlapping speakers, network transport, recognition and notification. Slow speech with a long hesitation can expire the 700 ms window.

## Reproduce

With JDK 17 on PATH and NumPy installed, run the command below from the project root. Supply a directory of mono 16 kHz PCM16 WAVs. The separately generated command set can be produced with `windows-tests/benchmark_desktop_speech.py --prepare-only`. Only aggregate results are written to standard output.

```sh
python windows-dev/final-project/benchmarks/check_desktop_endpoint.py PATH_TO_WAV_DIRECTORY
```
