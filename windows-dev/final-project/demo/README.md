# Try the Nexus 6 voice demo

For a quick look, open [Demo-Rehearsal.html](../../../Demo-Rehearsal.html) in a browser. This offline preview uses synthetic events and needs no phone or Python. It shows two drafts and one discarded turn. The playback speed is illustrative.

## Connect the team phone

For the Windows speech pipeline, use [Start-Desktop-Voice.cmd and the PC setup guide](../../../Desktop-Voice.md). The following menu instructions run the original phone recognition mode.

1. Extract the full team folder. Put `Nexus6Lab-Diagnostic.apk` and `Nexus6Lab-Diagnostic.apk.sha256` beside the [team README](../../../README.md). Use Python 3.9 or newer and Android platform-tools with `adb` on PATH.
2. Connect the Nexus 6 using a USB data cable. Unlock it, allow USB debugging for the computer and return to the Android home screen. Run `adb -d get-state` and expect `device`.
3. On Windows open `Start-Windows.cmd` in this folder. On macOS open a terminal here and run `python3 start_demo.py`. In the team folder the menu should say **Diagnostic**. Choose **3** to check the APK and install it if absent. A different installed diagnostic build stops the check. Ask the device owner before updating. The standard app and its data are separate.
4. Run the menu again and choose **2**. The browser should display **Diagnostic handset** and **USB connected**. The phone should display **Nexus 6 Lab Diagnostic**. If necessary, grant microphone permission when starting the demo.

To skip the menu after installation, run `python3 start_demo.py --usb --diagnostic` here. On Windows use `py -3` in place of `python3`. The legacy `--usb` flag by itself selects the standard app.

## Try a draft, then discard a turn

1. Tap **USB demo (stop on FAR)**. Leave the top edge of the phone uncovered, lock the screen and raise the phone to your cheek.
2. After **one pulse**, say “Email Alex that I will be ten minutes late.” Finish the sentence before lowering the phone. Hold the screen facing you until **two pulses**.
3. Check the draft on the computer and tap the notification on the phone. **Edit in email app** opens an editor. Check the address and wording yourself. No message is sent automatically.
4. Raise the phone again. Say a short sentence and turn the screen face down before the two pulses. Hold it steady for at least 350 ms. Expect **three pulses** and no draft for that turn. You can then try “Remind me to call Alex tomorrow at four.”
5. Tap **Stop standby** on the phone. Press **Ctrl+C** in the desktop terminal to stop synchronization. Closing the browser tab alone leaves the host running.

In this demo, two pulses mean the 1.6 s cancellation window after microphone release has closed. The transcript may still be processing. With **USB demo (ignore FAR)**, moving away does not stop capture. Pause at the end of the sentence. The same flip gesture still discards the turn.

## Save a voice sample

Stop standby and tap **Voice trial**. Look for the title **Diagnostic voice trial**. Raise the phone after uncovering the sensor and speak after one pulse. Here, two pulses mean recording ended. When the result appears, tap **Replay** to listen or **Save WAV** to keep the sample. Save before tapping **Try again** or leaving the screen.

**Save WAV** becomes available after audio is captured. Saving replaces the last manually saved sample in the diagnostic app. The USB demo has its own temporary audio handoff when Windows speech is selected.

## What stays on each device

In phone recognition mode the device recognizes speech offline and transfers accepted text. Windows speech mode holds raw audio on the phone until confirmation, then transfers it to the computer for local ASR. A face-down cancellation before double vibration discards the audio. The computer generates email, calendar and note drafts and retains transcript, draft and timing history in `.nexus6-demo/diagnostic.sqlite3` under the user's home directory. Reconnecting can bring earlier drafts onto the screen. Use test sentences and review visible history before projecting.

The dashboard shows the sample count, median and 95th percentile of valid phone receipts on this computer. Timing starts at microphone release and ends when Android's notification call returns. It includes the undo window, remaining speech processing, drafting and USB transfer. It does not measure when the user sees or opens the notification.

An optional model endpoint receives committed text when configured. Local templates remain the default and provide a fallback. See `python3 host.py --help` for configuration. A remote endpoint needs HTTPS and explicit permission through `--allow-remote-model`.
