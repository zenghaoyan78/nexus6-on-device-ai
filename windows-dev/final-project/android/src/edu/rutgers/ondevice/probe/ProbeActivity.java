package edu.rutgers.ondevice.probe;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Toast;
import android.Manifest;
import android.content.pm.PackageManager;
import android.widget.TextView;

public class ProbeActivity extends Activity {
    private final Handler handler = new Handler();
    private TextView status;
    private String requestedMode;
    private final Runnable refresh = new Runnable() {
        public void run() {
            String primary = Standby.state.isEmpty() ? getSharedPreferences("probe", MODE_PRIVATE)
                    .getString("status", "Ready") : Standby.state;
            String text = Standby.lastResult.isEmpty() ? primary : primary + "\n" + Standby.lastResult;
            if (!text.contentEquals(status.getText())) status.setText(text);
            handler.postDelayed(this, 500);
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        new UsbAudioSpool(getFilesDir()).sweep(System.currentTimeMillis(), false);
        setTitle("edu.rutgers.ondevice.probe.diagnostic".equals(getPackageName())
                ? "Nexus 6 Lab Diagnostic" : "Nexus 6 Lab Standard");
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int margin = (int) (16 * getResources().getDisplayMetrics().density);
        layout.setPadding(margin, margin, margin, margin);
        TextView instructions = new TextView(this);
        instructions.setText("Tap A or B to arm standby. Lock the screen and raise the phone to your cheek. Speak after one pulse. Two pulses mark the end of recording. "
                + "Return here to see the text. Stop standby here or in the notification. Each button below records sensor data for 15 seconds.");
        layout.addView(instructions);
        addButton(layout, "Raise to face", "bring_to_face");
        addButton(layout, "Other movement", "other_motion");
        addButton(layout, "Wake sensors only", "wake_only");
        Button voice = new Button(this);
        voice.setText("Voice trial");
        voice.setOnClickListener(v -> { if (available()) startActivity(new Intent(this, VoiceTrial.class)); });
        layout.addView(voice, 0);
        standbyButton(layout, "Standby A (proximity)", Standby.BASELINE, 1);
        standbyButton(layout, "Standby B (motion + proximity)", Standby.MOTION, 2);
        standbyButton(layout, "Stop standby", Standby.STOP, 3);
        Button pilot = new Button(this);
        pilot.setText("Pose trial");
        pilot.setOnClickListener(v -> {
            if (Standby.captureOwner != null || available())
                startActivity(new Intent(this, PosePilot.class));
        });
        layout.addView(pilot, 0);
        Button walk = new Button(this);
        walk.setText("Walk trial");
        walk.setOnClickListener(v -> startActivity(new Intent(this, DailyWalk.class)));
        layout.addView(walk, 0);
        standbyButton(layout, "USB demo (stop on FAR)", Standby.DEMO, 0);
        standbyButton(layout, "USB demo (ignore FAR)", Standby.DEMO_OBSERVE_FAR, 1);
        standbyButton(layout, "USB demo (Windows speech)", Standby.DEMO_WINDOWS, 0);
        TextView demoHelp = new TextView(this);
        demoHelp.setText("USB demo: raise to your cheek and speak after one pulse. "
                + "FAR means the phone moved away. Flip face down before two pulses to discard. "
                + "Two pulses accept the turn. Three confirm cancellation. "
                + "Windows speech sends accepted audio to the USB computer. The other modes transcribe on the phone.");
        layout.addView(demoHelp, 3);
        status = new TextView(this);
        layout.addView(status);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(layout);
        setContentView(scroll);
        handleLaunch(getIntent());
    }

    private boolean available() {
        if (SensorCapture.active) {
            Toast.makeText(this, "End the sensor trial first.", Toast.LENGTH_SHORT).show();
            return false;
        }
        if (Standby.state.isEmpty()) return true;
        Toast.makeText(this, "Stop standby first.", Toast.LENGTH_SHORT).show();
        return false;
    }

    private void standbyButton(LinearLayout layout, String title, String mode, int index) {
        Button button = new Button(this);
        button.setText(title);
        button.setOnClickListener(v -> {
            if (Standby.STOP.equals(mode)) {
                if (Standby.captureOwner == null) stopService(new Intent(this, Standby.class));
                else Toast.makeText(this, "End the trial on its recording screen.", Toast.LENGTH_SHORT).show();
            } else if (available()) {
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
                    startService(new Intent(this, Standby.class).setAction(mode));
                else {
                    requestedMode = mode;
                    requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 2);
                }
            }
        });
        layout.addView(button, index);
    }

    @Override public void onRequestPermissionsResult(int code, String[] names, int[] results) {
        super.onRequestPermissionsResult(code, names, results);
        if (code == 2 && requestedMode != null && results.length > 0 &&
                results[0] == PackageManager.PERMISSION_GRANTED)
            startService(new Intent(this, Standby.class).setAction(requestedMode));
        requestedMode = null;
    }

    private void addButton(LinearLayout layout, String title, String label) {
        Button button = new Button(this);
        button.setText(title);
        button.setOnClickListener(v -> startTrial(label));
        layout.addView(button);
    }

    private void startTrial(String label) {
        if (!available()) return;
        startService(new Intent(this, SensorCapture.class).putExtra("label", label));
    }

    private void handleLaunch(Intent intent) {
        String trial = intent.getStringExtra("trial");
        if ("unlabelled".equals(trial) || "wake_only".equals(trial)) {
            startTrial(trial);
            intent.removeExtra("trial");
        }
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleLaunch(intent);
    }

    @Override protected void onResume() {
        super.onResume();
        refresh.run();
    }

    @Override protected void onPause() {
        handler.removeCallbacks(refresh);
        super.onPause();
    }
}
