package edu.rutgers.ondevice.probe;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.hardware.*;
import android.media.*;
import android.os.*;
import android.view.View;
import android.widget.*;
import java.io.*;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;

/** Foreground audio stays in memory unless explicitly saved in the diagnostic build. */
public class VoiceTrial extends Activity implements SensorEventListener {
    private static final int RATE = 16000;
    private VoiceEngine engine;
    private final Handler main = new Handler();
    private final Runnable timeout = () -> complete("No gesture detected", null);
    private SensorManager sensors;
    private TextView status, hint;
    private Button retry, replay, saveSample;
    private boolean armed, far;
    private volatile boolean stopped;
    private byte[] lastAudio;
    private AudioTrack player;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        boolean diagnostic = "edu.rutgers.ondevice.probe.diagnostic".equals(getPackageName());
        setTitle(diagnostic ? "Diagnostic voice trial" : "Standard voice trial");
        getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (20 * getResources().getDisplayMetrics().density);
        layout.setPadding(pad, pad, pad, pad);
        status = new TextView(this);
        status.setTextSize(30);
        hint = new TextView(this);
        hint.setTextSize(18);
        TextView version = new TextView(this);
        version.setText(diagnostic
                ? "Diagnostic mode. Save WAV replaces the last saved sample."
                : "Standard mode supports replay only. Use Nexus 6 Lab Diagnostic to save a WAV.");
        layout.addView(version);
        retry = new Button(this);
        retry.setText("Try again");
        retry.setOnClickListener(v -> arm());
        replay = new Button(this);
        replay.setText("Replay");
        replay.setOnClickListener(v -> play());
        layout.addView(replay);
        if (diagnostic) {
            saveSample = new Button(this);
            saveSample.setText("Save WAV");
            saveSample.setOnClickListener(v -> saveComparisonSample());
            saveSample.setEnabled(false);
            layout.addView(saveSample);
        }
        // Keep actions above the transcript so a long result cannot hide Save WAV.
        layout.addView(retry);
        layout.addView(status);
        layout.addView(hint);
        retry.setVisibility(View.GONE);
        replay.setVisibility(View.GONE);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(layout);
        setContentView(scroll);
        sensors = (SensorManager) getSystemService(SENSOR_SERVICE);
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) prepare();
        else {
            show("Microphone permission", "Allow microphone access for this foreground trial.");
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
        }
    }

    private void show(String title, String detail) {
        status.setText(title);
        hint.setText(detail);
    }

    @Override public void onRequestPermissionsResult(int code, String[] names, int[] results) {
        super.onRequestPermissionsResult(code, names, results);
        if (stopped || code != 1) return;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) prepare();
        else show("Microphone access denied", "Press Back to leave.");
    }

    private void prepare() {
        engine = new VoiceEngine(this, true, new VoiceEngine.Listener() {
            public void listening() { show("Speak now", "Say one sentence, then pause."); }
            public void processing() { show("Transcribing", "Recording ended. The phone is transcribing offline."); }
            public void result(String text, byte[] audio) { complete(text, audio); }
        });
        arm();
    }

    private void arm() {
        stopReplay();
        lastAudio = null;
        retry.setVisibility(View.GONE);
        replay.setVisibility(View.GONE);
        if (saveSample != null) saveSample.setEnabled(false);
        far = false;
        Sensor sensor = sensors.getDefaultSensor(Sensor.TYPE_PROXIMITY);
        armed = sensor != null && sensors.registerListener(this, sensor, SensorManager.SENSOR_DELAY_NORMAL);
        if (!armed) { complete("Proximity sensor unavailable", null); return; }
        show("Raise to your cheek", "Speak after one pulse. Two pulses mean recording has ended.");
        main.postDelayed(timeout, 30000);
    }

    @Override public void onSensorChanged(SensorEvent e) {
        if (!armed || stopped) return;
        if (e.values[0] >= Math.min(5f, e.sensor.getMaximumRange())) {
            far = true;
            show("Raise to your cheek", "Speak after one pulse. Two pulses mean recording has ended.");
            return;
        }
        if (!far) { show("Move the phone away first", "Uncover the top sensor, then raise the phone."); return; }
        long nearNs = e.timestamp;
        disarm();
        show("Opening microphone", "Wait for one pulse before speaking.");
        engine.start(nearNs);
    }

    @Override public void onAccuracyChanged(Sensor s, int accuracy) { }

    private void disarm() {
        armed = false;
        main.removeCallbacks(timeout);
        sensors.unregisterListener(this);
    }

    private void complete(String title, byte[] audio) {
        disarm();
        lastAudio = audio;
        boolean hasAudio = audio != null && audio.length > 0;
        show(title, !hasAudio ? "No audio captured. Try again."
                : saveSample == null ? "Replay this recording before leaving or trying again."
                : "To keep this take, tap Save WAV before leaving or trying again.");
        retry.setVisibility(View.VISIBLE);
        replay.setVisibility(hasAudio ? View.VISIBLE : View.GONE);
        if (saveSample != null) saveSample.setEnabled(hasAudio);
    }

    private void saveComparisonSample() {
        if (saveSample == null || lastAudio == null || lastAudio.length == 0) return;
        File dir = new File(getFilesDir(), "asr-compare");
        File temp = new File(dir, "latest.tmp");
        try {
            if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("Sample directory unavailable");
            try (FileOutputStream out = new FileOutputStream(temp)) {
                writeWave(out, lastAudio);
                out.getFD().sync();
            }
            if (!temp.renameTo(new File(dir, "latest.wav"))) throw new IOException("Could not replace sample");
            hint.setText("Saved in this app as asr-compare/latest.wav. The next save replaces it.");
        } catch (IOException e) {
            hint.setText("Could not save the WAV. Try again.");
        } finally {
            temp.delete();
        }
    }

    static void writeWave(OutputStream out, byte[] pcm) throws IOException {
        if ((pcm.length & 1) != 0) throw new IOException("Incomplete PCM16 sample");
        ByteBuffer header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN);
        header.put("RIFF".getBytes(StandardCharsets.US_ASCII)).putInt(36 + pcm.length);
        header.put("WAVEfmt ".getBytes(StandardCharsets.US_ASCII)).putInt(16);
        header.putShort((short) 1).putShort((short) 1); // PCM, mono
        header.putInt(RATE).putInt(RATE * 2).putShort((short) 2).putShort((short) 16);
        header.put("data".getBytes(StandardCharsets.US_ASCII)).putInt(pcm.length);
        out.write(header.array());
        out.write(pcm);
    }

    private void play() {
        stopReplay();
        if (lastAudio == null || lastAudio.length == 0) return;
        try {
            player = new AudioTrack(AudioManager.STREAM_MUSIC, RATE, AudioFormat.CHANNEL_OUT_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, lastAudio.length, AudioTrack.MODE_STATIC);
            if (player.write(lastAudio, 0, lastAudio.length) != lastAudio.length) throw new IOException("Playback buffer");
            player.play();
        } catch (Exception e) { stopReplay(); hint.setText("Playback unavailable."); }
    }

    private void stopReplay() {
        if (player != null) { player.release(); player = null; }
    }

    @Override protected void onStop() {
        super.onStop();
        if (stopped) return;
        stopped = true;
        disarm();
        stopReplay();
        lastAudio = null;
        if (engine != null) engine.close();
        finish();
    }
}
