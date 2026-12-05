package edu.rutgers.ondevice.probe;

import android.app.Activity;
import android.app.Instrumentation;
import android.os.Bundle;
import android.os.Debug;
import android.os.SystemClock;
import java.io.*;
import java.security.MessageDigest;
import org.json.*;
import org.vosk.Model;
import org.vosk.Recognizer;

public class SpeechBenchmark extends Instrumentation {
    private boolean stream;
    private String selectedModel, selectedClip, run;
    private static final String DIAGNOSTIC = "edu.rutgers.ondevice.probe.diagnostic";
    private static final String LGRAPH = "vosk-model-en-us-0.22-lgraph";

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        stream = arguments != null && "stream".equals(arguments.getString("mode"));
        Bundle args = arguments == null ? new Bundle() : arguments;
        selectedModel = args.getString("bench_model");
        selectedClip = args.getString("bench_clip");
        run = args.getString("bench_run");
        start();
    }

    private File benchmarkRoot() throws IOException {
        if (selectedModel == null && selectedClip == null && run == null) return null;
        if (!DIAGNOSTIC.equals(getTargetContext().getPackageName()) || run == null ||
                !run.matches("[a-f0-9]{32}") || stream ||
                !(SpeechAssets.MODEL_NAME.equals(selectedModel) || LGRAPH.equals(selectedModel)) ||
                !("digits".equals(selectedClip) || "command".equals(selectedClip) || "provided".equals(selectedClip)))
            throw new IOException("Invalid diagnostic benchmark options");
        return new File(getTargetContext().getFilesDir(), "asr-benchmark/" + run);
    }

    private byte[] fixture(File root) throws IOException {
        try (InputStream in = root == null ? getTargetContext().getAssets().open("fixture.pcm")
                : new FileInputStream(new File(root, selectedClip + ".pcm"));
             ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int count;
            while ((count = in.read(buffer)) != -1) {
                if (bytes.size() + count > 30 * 32000) throw new IOException("Clip exceeds 30 seconds");
                bytes.write(buffer, 0, count);
            }
            if (root == null && bytes.size() != 112000) throw new IOException("Expected 3.5 s of 16 kHz PCM");
            if (bytes.size() == 0 || (bytes.size() & 1) != 0) throw new IOException("Incomplete PCM16");
            return bytes.toByteArray();
        }
    }

    private long peakRssKiB() throws IOException {
        try (BufferedReader reader = new BufferedReader(new FileReader("/proc/self/status"))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.startsWith("VmHWM:")) return Long.parseLong(line.trim().split("\\s+")[1]);
            }
        }
        return -1;
    }

    private static long msSince(long ns) {
        return (SystemClock.elapsedRealtimeNanos() - ns) / 1000000;
    }

    private static void append(StringBuilder transcript, String json) throws JSONException {
        String text = new JSONObject(json).getString("text").trim();
        if (text.isEmpty()) return;
        if (transcript.length() > 0) transcript.append(' ');
        transcript.append(text);
    }

    private JSONObject decode(Model model, byte[] pcm) throws Exception {
        byte[] frame = new byte[640]; // 20 ms
        StringBuilder text = new StringBuilder();
        long cpuBefore = run == null ? 0 : android.os.Process.getElapsedCpuTime();
        long start = SystemClock.elapsedRealtimeNanos();
        long initMs;
        try (Recognizer decoder = new Recognizer(model, 16000f)) {
            initMs = msSince(start);
            for (int offset = 0; offset < pcm.length; offset += frame.length) {
                int count = Math.min(frame.length, pcm.length - offset);
                System.arraycopy(pcm, offset, frame, 0, count);
                if (decoder.acceptWaveForm(frame, count)) append(text, decoder.getResult());
            }
            append(text, decoder.getFinalResult());
        }
        long elapsedMs = msSince(start);
        long cpuMs = run == null ? 0 : android.os.Process.getElapsedCpuTime() - cpuBefore;
        JSONObject decoded = new JSONObject().put("recognizer_init_ms", initMs).put("decode_total_ms", elapsedMs)
                .put("rtf", elapsedMs / (pcm.length / 32.0)).put("text", text.toString())
                .put("pss_after_kib", Debug.getPss());
        if (run != null) decoded.put("process_cpu_ms", cpuMs);
        return decoded;
    }

    private JSONObject streamingReplay(Model model, byte[] pcm) throws Exception {
        SpeechSession session = new SpeechSession();
        java.util.concurrent.FutureTask<String> result =
                new java.util.concurrent.FutureTask<>(() -> session.decode(model));
        int startMs = -1;
        long begin = SystemClock.elapsedRealtime();
        int elapsedAudioMs = 0;
        SpeechWindow.Event event = null;
        try {
            for (int i = 0; i < 400; i++) {
                byte[] frame = new byte[SpeechWindow.BYTES];
                int offset = i * frame.length;
                if (offset < pcm.length) System.arraycopy(pcm, offset, frame, 0, frame.length);
                elapsedAudioMs = (i + 1) * 20;
                long wait = begin + elapsedAudioMs - SystemClock.elapsedRealtime();
                if (wait > 0) SystemClock.sleep(wait);
                event = session.accept(frame);
                if (event == SpeechWindow.Event.START) {
                    startMs = elapsedAudioMs;
                    new Thread(result, "fixture-decoder").start();
                }
                if (event == SpeechWindow.Event.END || event == SpeechWindow.Event.QUIET
                        || event == SpeechWindow.Event.LIMIT) break;
            }
        } finally { session.finish(); }
        if (startMs < 0) throw new IOException("No speech detected in fixture");
        String transcript = result.get(30, java.util.concurrent.TimeUnit.SECONDS);
        if (!"one zero zero zero one".equals(transcript) || event != SpeechWindow.Event.END)
            throw new IOException("Fixture mismatch: " + event + " / " + transcript);
        return new JSONObject().put("text", transcript).put("speech_confirmed_ms", startMs)
                .put("closed_at_audio_ms", elapsedAudioMs).put("stop", event.toString())
                .put("after_close_ms", SystemClock.elapsedRealtime() - session.closedMs);
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            File root = benchmarkRoot();
            File directory = root == null ? SpeechAssets.prepareModel(getTargetContext()) : new File(root, selectedModel);
            byte[] pcm = fixture(root);
            JSONObject report = new JSONObject().put("model", directory.getName()).put("clip_ms", pcm.length / 32)
                    .put("sdk", android.os.Build.VERSION.SDK_INT).put("build", android.os.Build.ID)
                    .put("baseline_pss_kib", Debug.getPss());
            if (root != null) {
                StringBuilder hex = new StringBuilder();
                for (byte b : MessageDigest.getInstance("SHA-256").digest(pcm))
                    hex.append(String.format(java.util.Locale.ROOT, "%02x", b & 0xff));
                report.put("package", getTargetContext().getPackageName()).put("bench_run", run)
                        .put("clip", selectedClip).put("pcm_sha256", hex.toString()).put("samples", pcm.length / 2)
                        .put("process_64bit", android.os.Process.is64Bit());
            }
            long begin = SystemClock.elapsedRealtimeNanos();
            try (Model model = new Model(directory.getAbsolutePath())) {
                report.put("model_load_ms", msSince(begin)).put("loaded_pss_kib", Debug.getPss());
                JSONArray trials = new JSONArray();
                for (int i = 0; i < (stream ? 1 : 3); i++)
                    trials.put(stream ? streamingReplay(model, pcm) : decode(model, pcm));
                report.put("trials", trials).put("process_peak_rss_kib", peakRssKiB());
            }
            result.putString("report", report.toString());
            finish(Activity.RESULT_OK, result);
        } catch (Throwable e) {
            result.putString("failure", android.util.Log.getStackTraceString(e));
            finish(Activity.RESULT_CANCELED, result);
        }
    }
}
