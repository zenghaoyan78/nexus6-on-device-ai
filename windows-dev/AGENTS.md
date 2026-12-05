# Contributor guide

The active project is [final-project](final-project/README.md). Read the [team guide](../README.md), [results](../verified-results/RESULTS.md) and [evaluation plan](PLAN-DRAFT.md) before changing a threshold or interpreting a test.

## Work across modules

Keep the Android event format, desktop readers and tests in sync. Preserve the distinction between a sensor trigger, microphone activity, an accepted transcript and a delivered draft. Keep the standard and diagnostic packages and their desktop databases separate. Retain local templates as the default. Cancelling a turn must prevent any later text or draft for that turn.

Store temporary files under `.runtime/`. Keep signing keys, credentials, device identifiers, raw recordings, personal transcripts and session databases out of shared releases. Share aggregate results from consenting participants. Do not overwrite a teammate's work or replace an installed app to solve a version mismatch. Coordinate use of the shared phone.

## Report a change

1. Name the component and explain what changed for its caller.
2. State which files or builds were tested and whether the test used a recorded fixture, a simulation or the Nexus 6.
3. Include the test command, result and known limitations. For accuracy measurements give the numerator, denominator and participant count.
4. Update the affected guide and mark unmeasured behavior explicitly. Keep unresolved choices in the evaluation plan.

For a local Git checkout, check `git status` before editing. Preserve the team's existing commit and sharing preferences.
