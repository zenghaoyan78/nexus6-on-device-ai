package edu.rutgers.ondevice.probe;

import android.content.Context;
import android.hardware.*;
import android.os.*;
import android.util.Base64;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import org.json.JSONObject;

/** One explicitly armed demo turn. All state transitions and event writes run on the main thread. */
final class DemoTurn implements SensorEventListener, VoiceEngine.Listener {
    interface Owner {
        void status(String status);
        void recordOutcome(String utteranceId, String kind, boolean farStopRequested);
        void finished(String message);
    }
    // Kept separate: leaving the cheek closes the mic before the flip decision is final.
    static final int FAR_HOLD_MS = 350;
    static final int AFTER_CLOSE_GRACE_MS = 1600;
    private final Context context;
    private final Owner owner;
    private final boolean closeOnFar;
    private final boolean usbSpeech;
    private final SensorManager sensors;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final String id = UUID.randomUUID().toString();
    private final DemoFlip flip = new DemoFlip();
    private final File events;
    private VoiceEngine voice;
    private String pendingText;
    private byte[] pendingAudio;
    private long captureEndElapsedMs = -1;
    private int captureEndBoot = -1;
    private boolean ended, accepted, inputClosed;
    private boolean farStopRequested;
    private final Runnable finishFar = () -> {
        if (voice != null) {
            farStopRequested = true;
            voice.finishInput();
        }
    };
    private final Runnable accept = this::acceptClose;

    DemoTurn(Context context, SensorManager sensors, boolean closeOnFar, boolean usbSpeech, Owner owner) {
        this.context = context;
        this.sensors = sensors;
        this.owner = owner;
        this.closeOnFar = closeOnFar;
        this.usbSpeech = usbSpeech;
        events = new File(context.getFilesDir(), "demo/events");
    }

    void start(long nearNs) {
        Sensor accel = sensors.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
        if (accel == null || !sensors.registerListener(this, accel, SensorManager.SENSOR_DELAY_GAME)) {
            failed("Flip cancellation sensor unavailable", null);
            return;
        }
        voice = usbSpeech ? VoiceEngine.forUsb(context, this) : new VoiceEngine(context, false, false, this);
        voice.start(nearNs, id);
    }

    void proximity(boolean near) {
        if (!closeOnFar || ended || inputClosed) return;
        main.removeCallbacks(finishFar);
        if (!near) main.postDelayed(finishFar, FAR_HOLD_MS);
    }

    @Override public void onSensorChanged(SensorEvent e) {
        if (!ended && !accepted && flip.sample(e.timestamp, e.values[0], e.values[1], e.values[2])) {
            if (!emit("cancelled", null)) return;
            pulse(3);
            finish("Turn discarded");
        }
    }
    @Override public void onAccuracyChanged(Sensor sensor, int accuracy) { }

    @Override public void listening() {
        if (ended || !emit("listening", null)) return;
        pulse(1);
        owner.status(closeOnFar ? "Recording. Move away to finish or flip face down to discard."
                : "Recording. Pause to finish or flip face down to discard.");
    }

    @Override public void processing(long micReleasedMs) {
        if (ended || inputClosed) return;
        inputClosed = true;
        captureEndElapsedMs = micReleasedMs;
        captureEndBoot = DemoLatency.boot(context);
        main.removeCallbacks(finishFar);
        // Give a face-down gesture following removal time to settle before allowing handoff.
        main.postDelayed(accept, AFTER_CLOSE_GRACE_MS);
        owner.status("Recording ended. You can still flip face down to discard.");
    }

    private void acceptClose() {
        if (ended || !emit("closed", null)) return;
        accepted = true;
        sensors.unregisterListener(this);
        pulse(2);
        owner.status(usbSpeech ? "Turn accepted for Windows speech recognition."
                : "Turn accepted. Waiting for offline transcription.");
        commitIfReady();
    }

    @Override public void result(String text, byte[] audio) {
        if (ended) return;
        pendingText = text;
        if (usbSpeech) {
            if (audio == null || audio.length == 0) { failed("No recorded speech", null); return; }
            pendingAudio = audio;
        }
        commitIfReady();
    }

    private void commitIfReady() {
        if (!ended && accepted && (usbSpeech ? pendingAudio != null : pendingText != null)
                && emit("transcript", pendingText))
            finish(usbSpeech ? "Waiting for USB speech recognition." : "Saved on phone. Waiting for computer.");
    }

    @Override public void failed(String message, byte[] ignored) {
        if (ended) return;
        if (emit("error", null)) finish(message);
    }

    /** On explicit stop or service teardown, drop all uncommitted text. */
    void abort() {
        if (!ended) failed("Demo stopped", null);
    }

    private void pulse(int count) {
        Vibrator v = (Vibrator) context.getSystemService(Context.VIBRATOR_SERVICE);
        if (count == 1) v.vibrate(35);
        else if (count == 2) v.vibrate(new long[]{0,40,90,40}, -1);
        else v.vibrate(new long[]{0,35,85,35,85,35}, -1);
    }

    private boolean emit(String kind, String text) {
        String eventId = "transcript".equals(kind) ? id : UUID.randomUUID().toString();
        File partial = new File(events, eventId + ".partial");
        try {
            if (!events.isDirectory() && !events.mkdirs()) throw new IOException("event directory");
            JSONObject row = new JSONObject().put("event_id", eventId).put("utterance_id", id)
                    .put("kind", kind).put("at_ms", System.currentTimeMillis());
            if ("transcript".equals(kind)) {
                if (usbSpeech) {
                    new UsbAudioSpool(context.getFilesDir()).track(id);
                    row.put("audio", new JSONObject().put("encoding", "pcm_s16le")
                            .put("sample_rate", 16000).put("channels", 1)
                            .put("data", Base64.encodeToString(pendingAudio, Base64.NO_WRAP)));
                } else row.put("text", text);
                if (captureEndBoot >= 0 && captureEndElapsedMs >= 0)
                    row.put("capture_end_elapsed_ms", captureEndElapsedMs).put("capture_end_boot", captureEndBoot);
            }
            try (FileOutputStream out = new FileOutputStream(partial)) {
                out.write(row.toString().getBytes(StandardCharsets.UTF_8));
                out.getFD().sync();
            }
            if (!partial.renameTo(new File(events, eventId + ".json"))) throw new IOException("event publish");
            if ("transcript".equals(kind) || "cancelled".equals(kind) || "error".equals(kind))
                owner.recordOutcome(id, kind, farStopRequested);
            return true;
        } catch (Exception e) {
            partial.delete();
            if (usbSpeech && "transcript".equals(kind)) new UsbAudioSpool(context.getFilesDir()).remove(id);
            finish("Could not save demo event. Check available storage.");
            return false;
        }
    }

    private void finish(String message) {
        if (ended) return;
        ended = true;
        main.removeCallbacksAndMessages(null);
        sensors.unregisterListener(this);
        pendingText = null;
        pendingAudio = null;
        if (voice != null) { voice.close(); voice = null; }
        owner.finished(message);
    }
}
