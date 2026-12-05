package edu.rutgers.ondevice.probe;

import android.os.Handler;
import android.os.SystemClock;
import android.os.Vibrator;
import android.util.AtomicFile;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** User-declared attempts on the outing's existing monotonic clock. All callers use the main looper. */
final class WalkAttempts {
    static final int PREP_MS = 3500, CUE_MS = 140, ACTION_MS = 8000;
    final String session;
    final JSONArray entries = new JSONArray();
    private final long startNs;
    private final AtomicFile file;
    private final Handler handler = new Handler();
    private final Vibrator vibrator;
    private final Runnable cue = this::beginAction;
    private boolean detected, closed;
    boolean failed;

    WalkAttempts(File directory, long startNs, Vibrator vibrator) {
        session = directory.getName();
        file = new AtomicFile(new File(directory, "walk_attempts.json"));
        this.startNs = startNs;
        this.vibrator = vibrator;
    }

    long now() { return (SystemClock.elapsedRealtimeNanos() - startNs) / 1000000L; }
    JSONObject last() { return entries.optJSONObject(entries.length() - 1); }
    boolean cancelled() { return last() == null || last().optBoolean("cancelled"); }
    boolean busy() { return !cancelled() && now() < last().optLong("until_ms"); }
    boolean preparing() { return busy() && (last().optLong("action_ms") < 0 || now() < last().optLong("action_ms")); }
    boolean hasRoom() { return now() + PREP_MS + CUE_MS + ACTION_MS + 500 < SensorCapture.WALK_MS; }
    boolean hit() { return detected; }

    void add() {
        if (closed || failed || busy() || !hasRoom()) return;
        long t = now();
        try {
            entries.put(new JSONObject().put("marked_ms", t).put("action_ms", -1)
                    .put("until_ms", t + PREP_MS + CUE_MS + ACTION_MS).put("cancelled", false));
            detected = false;
            persist();
            handler.postDelayed(cue, PREP_MS);
        } catch (IOException | JSONException e) { failed = true; }
    }

    private void beginAction() {
        if (closed || cancelled() || failed) return;
        try {
            long start = now() + CUE_MS;
            last().put("action_ms", start).put("until_ms", start + ACTION_MS);
            persist();
            vibrator.vibrate(new long[]{0, 30, 70, 30}, -1);
        } catch (IOException | JSONException e) { failed = true; }
    }

    boolean onGate(long sensorNs) {
        if (closed || failed || !busy() || preparing() || detected) return false;
        if ((sensorNs - startNs) / 1000000L < last().optLong("action_ms")) return false;
        detected = true;
        vibrator.vibrate(180);
        return true;
    }

    void cancelLast() {
        if (closed || failed || cancelled()) return;
        handler.removeCallbacks(cue);
        try {
            last().put("cancelled", true);
            persist();
        } catch (IOException | JSONException e) { failed = true; }
    }

    void close() { closed = true; handler.removeCallbacks(cue); }

    private void persist() throws IOException {
        FileOutputStream out = file.startWrite();
        try {
            out.write(entries.toString().getBytes(StandardCharsets.UTF_8));
            file.finishWrite(out);
        } catch (IOException e) { file.failWrite(out); throw e; }
    }
}
