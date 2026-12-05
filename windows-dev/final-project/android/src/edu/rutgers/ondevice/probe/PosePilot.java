package edu.rutgers.ondevice.probe;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.os.Handler;
import android.widget.*;
import java.io.*;
import java.util.UUID;
import org.json.JSONObject;

/** One intended movement per training trial, with an explicit review after capture. */
public class PosePilot extends Activity {
    private static final String[] TASK = {"hand_face", "hand_view", "pocket_view",
            "pocket_face", "hand_pocket", "hand_face"};
    private static final String[] PROMPT = {"Hand to cheek", "Hand to viewing position", "Pants pocket to viewing position",
            "Pants pocket to cheek", "Hand to pocket", "Hand to cheek at your usual pace"};
    private static final String[] PEOPLE = {"P01", "P02", "P03", "P04"};
    private SharedPreferences prefs;
    private TextView title, instructions;
    private Button next, retry, person;
    private String renderedState = "";
    private final Handler timer = new Handler();
    private final Runnable tick = new Runnable() {
        public void run() { render(); timer.postDelayed(this, 500); }
    };

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        setTitle("Pose trial");
        prefs = getSharedPreferences("pose_pilot", MODE_PRIVATE);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (18 * getResources().getDisplayMetrics().density);
        page.setPadding(pad, pad, pad, pad);
        title = new TextView(this);
        title.setTextSize(24);
        page.addView(title);
        instructions = new TextView(this);
        instructions.setTextSize(17);
        page.addView(instructions);
        next = button(page);
        next.setOnClickListener(v -> act());
        retry = button(page);
        retry.setText("Repeat action");
        retry.setOnClickListener(v -> review(false));
        person = button(page);
        person.setOnClickListener(v -> new AlertDialog.Builder(this).setTitle("Select participant ID")
                .setItems(PEOPLE, (dialog, i) -> {
                    prefs.edit().putString("person", PEOPLE[i]).commit();
                    render();
                }).show());
        ScrollView scroll = new ScrollView(this);
        scroll.addView(page);
        setContentView(scroll);
    }

    private Button button(LinearLayout layout) {
        Button b = new Button(this);
        layout.addView(b);
        return b;
    }

    private String person() { return prefs.getString("person", "P01"); }
    private int step() { return prefs.getInt("step_" + person(), 0); }
    private String pending() { return prefs.getString("pending", ""); }
    private File directory() { return new File(new File(getFilesDir(), "trials"), pending()); }
    private File summary() { return new File(directory(), "summary.json"); }
    private JSONObject readSummary() throws Exception {
        try (java.util.Scanner in = new java.util.Scanner(summary(), "UTF-8").useDelimiter("\\A")) {
            return new JSONObject(in.next());
        }
    }

    private void render() {
        int step = step();
        boolean waiting = !pending().isEmpty();
        boolean ready = waiting && summary().isFile();
        boolean orphan = waiting && !ready && !SensorCapture.active
                && System.currentTimeMillis() - prefs.getLong("started", 0) > 20000;
        String state = person() + "/" + step + "/" + waiting + "/" + ready + "/" + orphan;
        if (state.equals(renderedState)) return;
        renderedState = state;
        person.setText("Participant " + person());
        person.setEnabled(!waiting);
        retry.setVisibility(ready || orphan ? Button.VISIBLE : Button.GONE);
        next.setEnabled(!waiting || ready);
        if (step == TASK.length) {
            title.setText("6 of 6 actions confirmed");
            instructions.setText("This round is saved on the phone.");
            next.setText("Start another round");
            return;
        }
        title.setText((step + 1) + " / " + TASK.length + "    " + PROMPT[step]);
        if (ready) {
            instructions.setText("Did you perform the action once? Repeat it if you skipped it, made a different movement or were interrupted.");
            next.setText("Confirm and save");
        } else if (orphan) {
            instructions.setText("Recording interrupted. Please repeat the action.");
            next.setText("Recording interrupted");
        } else {
            instructions.setText("Tap Start action. Lock the screen, get into position and count three seconds. Do the action once, then hold until two pulses. "
                    + "For viewing, just hold the phone as if reading. No speech or microphone cue is needed.");
            next.setText(waiting ? "Recording for 15 seconds" : "Start action");
        }
    }

    private void act() {
        int step = step();
        if (!pending().isEmpty()) { if (summary().isFile()) review(true); return; }
        if (step == TASK.length) {
            prefs.edit().putInt("step_" + person(), 0).commit();
        } else {
            if (SensorCapture.active || !Standby.state.isEmpty()) {
                Toast.makeText(this, "End the current trial or stop standby first.", Toast.LENGTH_SHORT).show();
                return;
            }
            String session = UUID.randomUUID().toString();
            prefs.edit().putString("pending", session).putLong("started", System.currentTimeMillis()).commit();
            String task = TASK[step];
            startService(new Intent(this, SensorCapture.class).putExtra("session", session)
                    .putExtra("task", task).putExtra("label", task.endsWith("_face") ? "bring_to_face" : "other_motion")
                    .putExtra("participant", person()).putExtra("step", step + 1));
        }
        render();
    }

    private void review(boolean keep) {
        if (pending().isEmpty()) return;
        try {
            if (keep && !"complete".equals(readSummary().getString("outcome"))) {
                Toast.makeText(this, "Recording interrupted. Tap Repeat action.", Toast.LENGTH_SHORT).show();
                return;
            }
            if (directory().isDirectory()) {
                File tmp = new File(directory(), "review.tmp");
                JSONObject review = new JSONObject().put("session", pending())
                        .put("decision", keep ? "confirmed" : "discarded");
                try (FileWriter writer = new FileWriter(tmp)) { writer.write(review.toString()); }
                if (!tmp.renameTo(new File(directory(), "review.json"))) throw new IOException("rename");
            }
            SharedPreferences.Editor edit = prefs.edit().remove("pending").remove("started");
            if (keep) edit.putInt("step_" + person(), step() + 1);
            edit.commit();
            render();
        } catch (Exception e) {
            Toast.makeText(this, "Could not save. Try again.", Toast.LENGTH_SHORT).show();
        }
    }

    @Override protected void onResume() { super.onResume(); tick.run(); }
    @Override protected void onPause() { timer.removeCallbacks(tick); super.onPause(); }
}
