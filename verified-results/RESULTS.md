# What the Nexus 6 tests show

For the current USB-connected demo, see the [Windows ASR and noise measurements](desktop-speech.md) and [phone endpoint replay](desktop-endpoint.md). The measurements below describe the earlier phone-only baseline.

**Keep Vosk small 0.15 for the next pilot.** On the Nexus 6, both models transcribed two fixed recordings correctly. The larger model took 4.9 times as long to decode the email command. The next pilot should check whether people can reliably start a recording and finish a sentence while lowering the phone.

These measurements come from earlier builds. The English build and its new capture diagnostics still need a locked-screen test.

## Speech recognition on the phone

One fresh process loaded a model and decoded the same clip three times as fast as possible. All 12 decodes had zero word errors, across only **two distinct recordings**. Model loading is listed separately. The timings exclude recording, waiting for the end of speech and delivering a notification.

| Recording | Vosk model | Load (s) | Median decode (s) | Peak process memory (MiB) |
| --- | --- | ---: | ---: | ---: |
| Public digits, 3.500 s | small 0.15 | 2.291 | 3.915 | 155.9 |
| Public digits, 3.500 s | lgraph 0.22 | 5.403 | 16.986 | 357.3 |
| Synthetic email, 3.195 s | small 0.15 | 2.255 | 4.640 | 157.5 |
| Synthetic email, 3.195 s | lgraph 0.22 | 5.368 | 22.779 | 371.2 |

The [phone measurements](nexus6-asr-controlled.json) include each trial. Peak memory is the largest resident set size (RSS) during the process. Real-time factor (RTF) is decode time divided by clip length. Word error rate (WER) counts insertions, deletions and substitutions per reference word.

The [Windows test](windows-asr-name-panel.json) used three synthetic voices and five names. Both models recognized all 15 names. Small got the whole sentence right 15/15 times and lgraph 14/15. One clip overlaps the [Windows baseline](windows-asr-controlled.json). In the latest human pilot, the participant reported three attempts, but no saved recordings reached the comparison tool. Human name accuracy remains unverified in that pilot.

## When should the microphone open?

The [window comparison](../windows-dev/final-project/runs/nexus6-window-replay-20261204.json) replayed seven outings from one participant, P01. The table uses the 22 confirmed attempts and excludes pending labels. There were 64.329 minutes of ordinary activity.

| Replayed rule | Intended raises detected | Candidate events during ordinary activity | Proximity sensor active |
| --- | ---: | ---: | ---: |
| Fixed 3 s | 17/22 | 7 | 28.01% |
| Extend to 2.5 s after each motion, capped at 4 s overall | 18/22 | 7 | 34.22% |
| Same extension, no overall cap | 20/22 | 7 | 38.76% |

Three of the five misses with a fixed 3 s window followed a second motion that the rule ignored. Extending the window recovered those three in replay. It also kept proximity sensing active longer. Sensor activity is measured as a share of recording time. Battery use and actual microphone openings cannot be inferred from this replay.

An [orientation check](historical-start-orientation.json) left the 17 hits and 7 ordinary events unchanged. In a separate [left-hand test](face-table-development.json), all three accepted raises and all three face-down table placements triggered the sensor rule. The microphone stayed off. The last usable orientation before the proximity event distinguished the two actions in all six cases. Three additional raise attempts were excluded as repeats. These counts describe one development session.

## What is in the data

The [older run summaries](../windows-dev/final-project/runs/) cover device capabilities, gesture collection, timing and demo tests. The [Windows build record](windows-build.json) and APK hashes describe the versions used for those tests. Use the release checksum for the English APK.

Session and benchmark IDs have consistent aliases. Private trace hashes, wall-clock times and temporary report names have been removed. The historical archive hash is empty, so the bundled replay reference cannot authenticate the original archive. Counts and timings are unchanged. The only transcripts included are from the public digits and synthetic commands. The raw sensor traces and microphone recordings are excluded.
