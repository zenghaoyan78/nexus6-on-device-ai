# Next experiment on the shared Nexus 6

**Question.** Can someone raise a locked phone, say a sentence and lower it naturally without losing the last words? Keep Vosk small and the three-second motion window fixed for this comparison. The longer-term goal is to distinguish questions, tasks and ideas that deserve attention without recording continuously.

## 1. Check why capture ends

Use the diagnostic USB demo with **stop on FAR** and **ignore FAR**. FAR means the phone's proximity sensor reports that the area in front of it is clear. Both modes retain the same speech endpoint and flip-to-discard gesture. Only the first asks the microphone to stop after 350 ms of continuous FAR.

1. For each mode, say “Email Alex that I will be ten minutes late.” once while holding the phone steady and once while moving it slightly away during “ten minutes late.” Start after one pulse. Alternate which mode goes first across participants.
2. Match the phone's capture record and demo trace by utterance ID. Count requests for FAR closure separately from actual FAR closures. Flag recordings shorter than one second for review.
3. Record the spoken words, displayed text and whether the phone was still recording at the end. Use a consented independent timing reference if evaluating truncation. A missing word in the transcript could be a recognition error. Mark uncertain cases as unknown.
4. Try a deliberate flip in each mode. Verify that the discarded turn produces no draft on either screen, including after a USB reconnect.

For each mode report intended attempts, successful starts, verified complete captures, unknown outcomes, time to stop and unwanted drafts. The phone's demo log contains no waveform. The separate foreground **Voice trial** can save a WAV, but it uses a different capture path.

## 2. Test which actions should open the microphone

Use all four teammates and both hands. Record deliberate raises, placing the phone face down, pocket movements and ordinary walking. Compare the fixed three-second window with a window extended by fresh motion. Score the effect of rejecting a face-down pose separately. Use only sensor samples available before the trigger and record how often a usable sample is missing.

Report hits per deliberate raise, candidate triggers per hour of ordinary activity, real microphone openings and total time with proximity enabled. The last two measures describe device activity. The team has no external power monitor. Reserve at least one participant's trials for evaluation before tuning any rule or training a classifier.

## Decision after the first round

Keep the simpler rule if it works across participants. If it blocks intentional raises, inspect the missed examples before adding a classifier. Freeze one version for the demo and move to routing accepted text as a question, task, idea or no action. Ask for confirmation when a recipient or time is uncertain. No message is sent automatically.

These experiments are proposed. [Current results](../verified-results/RESULTS.md) describe the evidence so far.
