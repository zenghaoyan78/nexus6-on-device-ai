package edu.rutgers.ondevice.probe;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.os.Handler;
import android.view.View;
import android.widget.*;
import java.io.*;
import java.util.UUID;
import org.json.JSONObject;

/** Local, microphone-free background collection; each outing has one independent review. */
public class DailyWalk extends Activity {
    private SharedPreferences prefs;
    private TextView info;
    private Button action, other, participant, mark, undo;
    private String shown = "";
    private final Handler timer = new Handler();
    private final Runnable tick = new Runnable() {
        public void run() { render(); timer.postDelayed(this, 500); }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        setTitle("Walk trial");
        prefs = getSharedPreferences("walk", MODE_PRIVATE);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (20 * getResources().getDisplayMetrics().density);
        layout.setPadding(pad, pad, pad, pad);
        info = new TextView(this);
        info.setTextSize(20);
        layout.addView(info);
        mark = button(layout);
        undo = button(layout);
        action = button(layout);
        other = button(layout);
        participant = button(layout);
        String[] people = {"P01", "P02", "P03", "P04"};
        participant.setOnClickListener(v -> new AlertDialog.Builder(this).setTitle("Select participant ID")
                .setItems(people, (dlg, i) -> {
                    prefs.edit().putString("person", people[i]).commit();
                    render();
                }).show());
        ScrollView scroll = new ScrollView(this);
        scroll.addView(layout);
        setContentView(scroll);
    }

    private Button button(LinearLayout layout) {
        Button b = new Button(this);
        layout.addView(b);
        return b;
    }

    private String pending() { return prefs.getString("pending", ""); }
    private String person() { return prefs.getString("person", getSharedPreferences("pose_pilot", MODE_PRIVATE)
            .getString("person", "P01")); }
    private File directory() { return new File(new File(getFilesDir(), "trials"), pending()); }

    private void render() {
        String id = pending();
        boolean active = !id.isEmpty() && id.equals(SensorCapture.activeWalk);
        boolean ready = !id.isEmpty() && new File(directory(), "summary.json").isFile();
        boolean orphan = !id.isEmpty() && !ready && !active &&
                System.currentTimeMillis() - prefs.getLong("started", 0) > 8000;
        WalkAttempts a = active ? SensorCapture.attempts : null;
        String phase = a == null ? "" : a.entries.length() + "/" + a.preparing() + "/" + a.busy()
                + "/" + a.cancelled() + "/" + a.hit() + "/" + a.hasRoom() + "/" + a.failed;
        String key = id + person() + active + ready + orphan + phase;
        if (shown.equals(key)) return;
        shown = key;
        participant.setVisibility(id.isEmpty() ? View.VISIBLE : View.GONE);
        participant.setText("Participant " + person());
        other.setVisibility(ready || orphan ? View.VISIBLE : View.GONE);
        mark.setVisibility(a == null ? View.GONE : View.VISIBLE);
        undo.setVisibility(a != null && !a.cancelled() ? View.VISIBLE : View.GONE);
        action.setEnabled(true);
        if (id.isEmpty()) {
            info.setText((prefs.contains("last") ? "Previous walk saved.\n" : "")
                    + "Walk and handle the phone as usual. Mark each deliberate raise to your cheek. Recording works offline with the screen locked and ends after 10 minutes.");
            action.setText("Start walk");
            action.setOnClickListener(v -> startWalk());
        } else if (ready) {
            info.setText("Did you mark every deliberate raise and perform every action you kept? Confirm even if there were none. If you missed a mark, skipped an action or are unsure, save as uncertain.");
            action.setText("Confirm and save");
            action.setOnClickListener(v -> review(true));
            other.setText("Save as uncertain");
            other.setOnClickListener(v -> review(false));
        } else if (orphan) {
            info.setText("Recording stopped unexpectedly. Data already recorded stays on this phone.");
            action.setEnabled(false);
            action.setText("Recording interrupted");
            other.setText("Save as interrupted");
            other.setOnClickListener(v -> review(false));
        } else {
            String message = "Use your phone as usual. To mark a raise, tap below and get ready. Raise the phone to your cheek after two short pulses. A long pulse means it was detected.";
            if (a != null) {
                if (a.failed) message = "Could not save the mark. End the walk and save as uncertain.";
                else if (a.preparing()) message = "Move the phone to your starting position. You can lock the screen. Wait for two short pulses before raising it.";
                else if (a.busy()) message = a.hit() ? "Raise detected. Lower the phone and keep walking." : "Raise the phone to your cheek once, then lower it naturally. No speech is needed.";
                else if (a.last() != null) message = a.cancelled() ? "Last mark removed. Recording continues."
                        : a.hit() ? "Last raise detected. Recording continues." : "No trigger. Keep the mark if you raised the phone. Otherwise, undo it. Recording continues.";
                mark.setText(a.busy() ? "Recording a raise" : a.hasRoom() ? "Mark a raise" : "Walk ending soon");
                mark.setEnabled(!a.busy() && a.hasRoom() && !a.failed);
                mark.setOnClickListener(v -> { a.add(); render(); });
                undo.setText("Undo last mark");
                undo.setOnClickListener(v -> { a.cancelLast(); render(); });
            }
            info.setText(message);
            action.setText("End walk");
            action.setEnabled(active);
            action.setOnClickListener(v -> startService(new Intent(this, SensorCapture.class)
                    .setAction(SensorCapture.END_WALK).putExtra("session", id)));
        }
    }

    private void startWalk() {
        if (!pending().isEmpty()) return;
        if (SensorCapture.active || !Standby.state.isEmpty()) {
            Toast.makeText(this, "End the current trial or stop standby first.", Toast.LENGTH_SHORT).show();
            return;
        }
        String person = person(), id = UUID.randomUUID().toString();
        String role = prefs.getBoolean("holdout_" + person, false) ? "evaluation" : "development";
        prefs.edit().putString("person", person).putString("pending", id).putString("role", role)
                .putLong("started", System.currentTimeMillis()).commit();
        startService(new Intent(this, SensorCapture.class).putExtra("task", SensorCapture.WALK)
                .putExtra("label", "natural_activity").putExtra("session", id)
                .putExtra("participant", person).putExtra("role", role));
        render();
    }

    private void review(boolean clean) {
        String id = pending();
        if (id.isEmpty() || id.equals(SensorCapture.activeWalk)) return;
        try {
            boolean segmented = false;
            if (clean) {
                try (java.util.Scanner in = new java.util.Scanner(new File(directory(), "summary.json"), "UTF-8")
                        .useDelimiter("\\A")) {
                    JSONObject summary = new JSONObject(in.next());
                    String outcome = summary.getString("outcome");
                    segmented = summary.has("walk_attempts");
                    if (!"complete".equals(outcome) && !"stopped_by_user".equals(outcome)) {
                        Toast.makeText(this, "Recording interrupted. Save it separately.", Toast.LENGTH_SHORT).show();
                        return;
                    }
                }
            }
            if (directory().isDirectory()) {
                JSONObject result = new JSONObject().put("session", id)
                        .put("decision", clean ? (segmented ? "confirmed_segments" : "confirmed_negative") : "mixed_or_interrupted");
                File tmp = new File(directory(), "review.tmp");
                try (Writer out = new FileWriter(tmp)) { out.write(result.toString()); }
                if (!tmp.renameTo(new File(directory(), "review.json"))) throw new IOException("review");
            }
            SharedPreferences.Editor edit = prefs.edit().remove("pending").putString("last", "Previous walk saved.\n");
            if (clean) edit.putBoolean("holdout_" + person(), "development".equals(prefs.getString("role", "")));
            edit.commit();
            render();
        } catch (Exception e) { Toast.makeText(this, "Could not save. Try again.", Toast.LENGTH_SHORT).show(); }
    }

    @Override protected void onResume() { super.onResume(); tick.run(); }
    @Override protected void onPause() { timer.removeCallbacks(tick); super.onPause(); }
}
