package edu.rutgers.ondevice.probe;

import android.content.Context;
import android.media.*;
import android.os.*;
import android.util.Log;
import java.io.*;
import java.util.concurrent.*;
import org.vosk.Model;

/** Shared single-utterance capture and ASR; callbacks run on the main thread. */
final class VoiceEngine {
    interface Listener {
        void listening();
        default void processing() {}
        default void processing(long micReleasedMs) { processing(); }
        void result(String text, byte[] audio);
        default void failed(String message, byte[] audio) { result(message, audio); }
    }

    private static final int RATE = 16000;
    private final Context context;
    private final Listener listener;
    private final boolean keepAudio, autoHaptics, usbSpeech;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService capture = Executors.newSingleThreadExecutor();
    private final ExecutorService decode;
    private volatile boolean stopped, finishInput;
    private Model model;
    private String modelError;

    VoiceEngine(Context context, boolean keepAudio, Listener listener) {
        this(context, keepAudio, true, listener);
    }

    VoiceEngine(Context context, boolean keepAudio, boolean autoHaptics, Listener listener) {
        this(context, keepAudio, autoHaptics, false, listener);
    }

    static VoiceEngine forUsb(Context context, Listener listener) {
        return new VoiceEngine(context, true, false, true, listener);
    }

    private VoiceEngine(Context context, boolean keepAudio, boolean autoHaptics, boolean usbSpeech,
                        Listener listener) {
        this.usbSpeech = usbSpeech;
        this.autoHaptics = autoHaptics;
        this.context = context.getApplicationContext();
        this.keepAudio = keepAudio;
        this.listener = listener;
        decode = usbSpeech ? null : Executors.newSingleThreadExecutor();
        if (usbSpeech) return;
        decode.execute(() -> {
            try {
                if (!stopped) model = new Model(SpeechAssets.prepareModel(this.context).getAbsolutePath());
            } catch (Exception | LinkageError e) { modelError = e.toString(); }
        });
    }

    void start(long nearNs) { start(nearNs, null); }
    void start(long nearNs, String id) { capture.execute(() -> record(nearNs, id)); }

    void finishInput() { finishInput = true; }

    void close() {
        if (stopped) return;
        stopped = true;
        if (decode != null) capture.execute(() -> {
            decode.execute(() -> { if (model != null) model.close(); });
            decode.shutdown();
        });
        capture.shutdown();
    }

    private void buzz(boolean end) {
        Vibrator vibrator = (Vibrator) context.getSystemService(Context.VIBRATOR_SERVICE);
        if (end) vibrator.vibrate(new long[]{0, 40, 90, 40}, -1);
        else vibrator.vibrate(35);
    }

    private static AudioRecord openMic(int source, int buffer) throws IOException {
        AudioRecord mic = new AudioRecord(source, RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, buffer);
        boolean recording = false;
        try {
            if (mic.getState() != AudioRecord.STATE_INITIALIZED) throw new IOException("Mic unavailable");
            mic.startRecording();
            recording = mic.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING;
            if (!recording) throw new IOException("Microphone did not start");
            return mic;
        } finally {
            if (!recording) mic.release();
        }
    }

    private AudioRecord openMic(int buffer) throws IOException {
        if (usbSpeech) {
            try { return openMic(MediaRecorder.AudioSource.VOICE_RECOGNITION, buffer); }
            catch (IOException | IllegalArgumentException | IllegalStateException unavailable) {
                Log.i("Nexus6Lab", "Voice recognition input unavailable; using microphone");
            }
        }
        return openMic(MediaRecorder.AudioSource.MIC, buffer);
    }

    // Classify the branch the capture thread actually took. A late FAR
    // request must not relabel an earlier VAD stop.
    static String closeReason(String reason, boolean tookFarBranch, boolean error) {
        if (error) return "CAPTURE_ERROR";
        if ("QUIET".equals(reason)) return tookFarBranch ? "FAR_BEFORE_START" : "NO_SPEECH_TIMEOUT";
        if ("END".equals(reason)) return "SILENCE";
        return reason == null ? "ABORT" : reason;
    }

    // Separate from the USB event spool. Runs even after a flip/stop, without
    // touching a closed service trace or calling back into an ended turn.
    private void receipt(String id, String reason, long nearNs, long firstMs, long opened,
                         long released, int audioMs, int speechMs) {
        if (id == null || !"edu.rutgers.ondevice.probe.diagnostic".equals(context.getPackageName())) return;
        File partial = null;
        try {
            File dir = new File(context.getFilesDir(), "demo/captures");
            if (!dir.isDirectory() && !dir.mkdirs() && !dir.isDirectory()) throw new IOException();
            org.json.JSONObject row = new org.json.JSONObject().put("utterance_id", id)
                    .put("stop", reason).put("near_boottime_ns", nearNs).put("first_read_ms", firstMs)
                    .put("mic_open_ms", opened).put("mic_release_ms", released).put("audio_ms", audioMs)
                    .put("speech_confirmed_audio_ms", speechMs);
            partial = new File(dir, id + ".partial");
            try (FileOutputStream out = new FileOutputStream(partial)) {
                out.write(row.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
            }
            if (!partial.renameTo(new File(dir, id + ".json"))) throw new IOException();
        } catch (Exception e) {
            if (partial != null) partial.delete();
            Log.w("Nexus6Lab", "Capture receipt unavailable for " + id);
        }
    }

    private void record(long nearNs, String id) {
        if (stopped) {
            receipt(id, "ABORT", nearNs, -1, -1, -1, 0, -1);
            return;
        }
        SpeechSession session = new SpeechSession();
        SpeechWindow usbWindow = usbSpeech ? new SpeechWindow(true) : null;
        ByteArrayOutputStream raw = keepAudio ? new ByteArrayOutputStream() : null;
        int bytes = 0;
        boolean speechStarted = false;
        boolean tookFarBranch = false;
        int speechMs = -1;
        long opened = -1;
        AudioRecord mic = null;
        long firstMs = -1;
        try {
            int min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            if (min <= 0) throw new IOException("16 kHz input unavailable");
            mic = openMic(Math.max(6400, min));
            opened = SystemClock.elapsedRealtime();
            byte[] frame = new byte[SpeechWindow.BYTES];
            int filled = 0;
            long deadline = SystemClock.elapsedRealtime() + 10000;
            while (!stopped) {
                if (finishInput) {
                    tookFarBranch = true;
                    session.reason = speechStarted ? "FAR" : "QUIET";
                    break;
                }
                if (SystemClock.elapsedRealtime() >= deadline) throw new IOException("Microphone stalled");
                int n = mic.read(frame, filled, frame.length - filled, AudioRecord.READ_NON_BLOCKING);
                if (n < 0) throw new IOException("Mic read " + n);
                if (n == 0) { SystemClock.sleep(5); continue; }
                if (firstMs < 0) {
                    firstMs = (SystemClock.elapsedRealtimeNanos() - nearNs) / 1000000;
                    main.post(() -> { if (!stopped) { if (autoHaptics) buzz(false); listener.listening(); } });
                }
                filled += n;
                if (filled < frame.length) continue;
                if (raw != null) raw.write(frame);
                bytes += frame.length;
                SpeechWindow.Event event = usbSpeech ? usbWindow.accept(frame) : session.accept(frame);
                if (event == SpeechWindow.Event.START) {
                    speechStarted = true;
                    speechMs = bytes / 32;
                    if (!usbSpeech) decode.execute(() -> transcribe(session));
                }
                if (event == SpeechWindow.Event.QUIET || event == SpeechWindow.Event.END
                        || event == SpeechWindow.Event.LIMIT) {
                    session.reason = event.toString();
                    break;
                }
                if (!usbSpeech) frame = new byte[SpeechWindow.BYTES];
                filled = 0;
            }
        } catch (Exception e) { session.error = e.toString(); }
        finally {
            if (mic != null) {
                try { if (mic.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) mic.stop(); }
                catch (RuntimeException e) { session.error = e.toString(); }
                finally { mic.release(); }
            }
            final long micReleasedMs = SystemClock.elapsedRealtime();
            session.audio = raw == null || stopped ? null : raw.toByteArray();
            final int audioMs = bytes / 32;
            Log.i("Nexus6Lab", "v2 capture first_read_ms=" + firstMs + " audio_ms=" + audioMs
                    + " stop=" + session.reason + " error=" + (session.error != null));
            main.post(() -> {
                if (stopped) return;
                if (audioMs > 0 && autoHaptics) buzz(true);
                if (session.error != null) listener.failed(session.error, session.audio);
                else if ("QUIET".equals(session.reason)) listener.failed("No speech detected", session.audio);
                else {
                    listener.processing(micReleasedMs);
                    if (usbSpeech) listener.result(null, session.audio);
                }
            });
            session.finish();
            receipt(id, closeReason(session.reason, tookFarBranch, session.error != null),
                    nearNs, firstMs, opened, opened < 0 ? -1 : micReleasedMs, audioMs, speechMs);
        }
    }

    private void transcribe(SpeechSession session) {
        try {
            if (model == null) throw new IOException("Model unavailable: " + modelError);
            String text = session.decode(model);
            if (session.error != null) return;
            Log.i("Nexus6Lab", "v2 result after_close_ms=" + (SystemClock.elapsedRealtime()-session.closedMs));
            main.post(() -> {
                if (stopped) return;
                if (text.isEmpty()) listener.failed("No words recognized", session.audio);
                else listener.result(text, session.audio);
            });
        } catch (Exception | LinkageError e) {
            // Allow capture to release the microphone before enabling retry.
            try { session.closed.await(); }
            catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
            main.post(() -> { if (!stopped) listener.failed("Recognition failed. " + e.getMessage(), session.audio); });
        }
    }

}
