# USB speech demo benchmark

These measurements cover the Windows step from receiving a complete 16 kHz mono PCM buffer through free-form English transcription and creation of an editable draft. They exclude the microphone, endpoint detection, gesture confirmation, USB transport, browser rendering and the phone notification.

## Test recordings and noise

The paired set has 12 distinct recordings, each 2.50–3.50 seconds. Eight Microsoft Zira sentences cover email, reminders, scheduling and notes. Three additional synthetic email commands come from the existing David, Mark and Zira panel. The final clip is the public Vosk human digits recording. Nine clips have a labelled name, nine have a time expression, and eleven have an expected draft type.

Each clip was decoded clean and with four deterministic mixtures. The fan surrogate contains a 60 Hz fundamental, a 120 Hz harmonic and broadband noise. The overlapping-speech test mixes two different synthetic commands with the target. The two levels use the same noise realization. SNR is calculated over the full recording, including pauses. Common gain prevents clipping. Published PCM hashes identify each test input. The speech mixtures exercise competing voices; they are not recorded classroom ambience.

Word error rate is the total number of word insertions, deletions and substitutions divided by the 99 reference words per condition. Name and time hits require the exact normalized word sequence in the transcript. A draft type hit is an exact match to email, calendar or note. It does not grade the draft's wording. Each timing distribution contains one warm replay per clip in fixed shuffled order. P95 uses nearest rank, so on 12 clips it is the maximum observed.

## Warm desktop recognition and draft

The live configuration uses Vosk small and checks each turn for excess low-frequency energy. Windows loaded the model and prepared the first recognizer in 340 ms. The first transcription took another 535 ms. The host then prepared a fresh recognizer between accepted turns. In this run each turn had 250 ms of unmeasured idle time before the timer started. No words or names were supplied to the decoder.

| Condition | Word error rate | Name | Time | Draft type | Median | P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Clean | 5.1% | 8/9 | 9/9 | 10/11 | 543 ms | 616 ms |
| Fan, 10 dB | 6.1% | 8/9 | 8/9 | 10/11 | 557 ms | 634 ms |
| Fan, 5 dB | 9.1% | 7/9 | 8/9 | 10/11 | 523 ms | 620 ms |
| Overlapping voices, 10 dB | 53.5% | 7/9 | 8/9 | 8/11 | 636 ms | 815 ms |
| Overlapping voices, 5 dB | 72.7% | 6/9 | 7/9 | 8/11 | 729 ms | 819 ms |

The clean 3.195-second synthetic email took 535 ms to decode on Windows. The earlier phone benchmark recorded a 4,640 ms median for the exact same PCM and model (8.7× the desktop time). These are offline decoding times. The historical app could overlap parts of decoding with recording, so this ratio does not predict the user's wait. The final adaptive filter took a median 6.4 ms per turn and produced the same aggregate accuracy as raw input in each condition. [Phone baseline](nexus6-asr-controlled.json) · [Per-clip warm desktop results, raw and adaptive](desktop-speech-default.json)

## Paired filter comparison

Each cell shows word errors per 99 reference words for desktop Vosk small English 0.15. Four configurations processed the identical 60 PCM buffers on a Windows PC with an Intel Core i9-13900H. Small differences can occur on repeated native decodes of identical audio.

| Input | Raw | 100 Hz high-pass | Spectral | Adaptive high-pass |
| --- | ---: | ---: | ---: | ---: |
| Clean | 5 | 5 | 5 | 5 |
| Fan, 10 dB | 6 | 6 | 7 | 6 |
| Fan, 5 dB | 9 | 9 | 8 | 9 |
| Overlapping voices, 10 dB | 53 | 54 | 53 | 53 |
| Overlapping voices, 5 dB | 72 | 70 | 73 | 70 |

Under the loudest fan condition, spectral filtering recovered one additional name (8/9 vs. 7/9). At 5 dB competing speech, both forced filters lost one name (5/9 vs. 6/9 raw); none produced an exact sentence. The adaptive filter changed only five of the twelve loud-fan clips and passed the other 55 clips through. Median filter computation across all 60 was 0.0 ms raw, 17.9 ms forced high-pass, 3.5 ms spectral and 18.1 ms adaptive. These are the exploratory filter implementation and results. [Per-clip filter settings, transcripts and scores](desktop-speech-noise.json)

## Larger Vosk model

The Vosk English 0.22 lgraph model processed the same 12 clean and 12 strongly overlapping clips with raw input. On clean speech it reduced word errors from five to four per 99 words while matching small Vosk on names and times. Median time rose from 0.54 s to 3.14 s. At 5 dB competing speech it reduced word errors from 72 to 68 but recovered only 5/9 times and 5/11 draft types; small Vosk recovered 7/9 and 8/11. Median time rose from 0.73 s to 5.13 s. This result favors the small model for the live demo. The optional faster-whisper backend needs a separate measurement with local weights. [Larger model results](desktop-speech-lgraph.json)

## Reproduce on Windows

From the English project root, prepare the desktop Vosk assets using the USB speech launcher. The benchmark synthesizes the eight test sentences locally with the Microsoft Zira Desktop voice and reads the public digits fixture from the diagnostic APK.

```powershell
python windows-tests/benchmark_desktop_speech.py --modes raw highpass spectral auto
```

Install NumPy in the benchmark interpreter for the optional spectral mode. The default nine-clip run uses eight commands and digits; add `--name-panel PATH` to include `David-Jordan.wav`, `Mark-Sam.wav` and `Zira-Morgan.wav` from the prior synthetic panel. With no APK, use `--digits PATH` with the verified fixture WAV. Override model and DLL paths with `--vosk-model` and `--vosk-library`. For a prepared faster-whisper model, specify `--backend whisper --model-path PATH`. Results are written to `.runtime/desktop-speech.json` unless `--output` is set. The experiment does not record a microphone or call a remote speech service.
