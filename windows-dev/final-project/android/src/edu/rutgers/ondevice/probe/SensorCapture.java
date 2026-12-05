package edu.rutgers.ondevice.probe;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.app.Service;
import android.app.Notification;
import android.content.Context;
import android.content.Intent;
import android.hardware.*;
import android.os.*;
import android.util.Log;
import java.io.*;
import java.util.*;
import org.json.*;

public class SensorCapture extends Service implements SensorEventListener {
    static volatile boolean active;
    static final String WALK = "natural-walk-v1", END_WALK = "end_walk";
    static final int WALK_MS = 10 * 60 * 1000;
    static volatile String activeWalk;
    static WalkAttempts attempts;
    private static final String TAG = "Nexus6Lab";
    private static final int DURATION_MS = 15000;
    private SensorManager manager;
    private final Map<Integer, Integer> counts = new TreeMap<>();
    private final Set<Sensor> triggers = new HashSet<>();
    private JSONArray registrations;
    private final Handler timer = new Handler();
    private final Runnable timeout = () -> finishTrial("complete");
    private PendingIntent deadline;
    private BufferedWriter output;
    private File directory;
    private String label;
    private String task, participant;
    private int step;
    private PowerManager.WakeLock captureLock;
    private long startNs;
    private int durationMs = DURATION_MS;
    private boolean walk;
    private String datasetRole;
    private long nextFlushNs;
    private boolean startedInteractive;
    private boolean observedScreenOff;

    private final TriggerEventListener triggerListener = new TriggerEventListener() {
        @Override public void onTrigger(TriggerEvent event) {
            if (output == null) return;
            record(event.sensor, event.timestamp, event.values);
            if (output != null && !manager.requestTriggerSensor(this, event.sensor)) {
                finishTrial("one-shot rearm failed");
            }
        }
    };

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        if (intent == null) { stopSelf(); return START_NOT_STICKY; }
        if (END_WALK.equals(intent.getAction())) {
            if (walk && directory != null && directory.getName().equals(intent.getStringExtra("session")))
                finishTrial("stopped_by_user");
            else if (output == null) stopSelf();
            return START_NOT_STICKY;
        }
        if ("deadline".equals(intent.getAction())) {
            if (directory != null && directory.getName().equals(intent.getStringExtra("session"))) {
                finishTrial("complete");
            } else if (output == null) stopSelf();
            return START_NOT_STICKY;
        }
        if (output != null) return START_NOT_STICKY;
        if (!Standby.state.isEmpty()) { stopSelf(); return START_NOT_STICKY; }
        try {
            counts.clear();
            registrations = new JSONArray();
            observedScreenOff = false;
            manager = (SensorManager) getSystemService(SENSOR_SERVICE);
            label = intent.getStringExtra("label");
            task = intent.getStringExtra("task");
            walk = WALK.equals(task);
            durationMs = walk ? WALK_MS : DURATION_MS;
            datasetRole = intent.getStringExtra("role");
            startNs = SystemClock.elapsedRealtimeNanos();
            startedInteractive = interactive();
            UUID session = task == null ? UUID.randomUUID() : UUID.fromString(intent.getStringExtra("session"));
            directory = new File(new File(getFilesDir(), "trials"), session.toString());
            if (!directory.mkdirs()) throw new IOException("Cannot create trial directory");
            if (walk) {
                activeWalk = session.toString();
                attempts = new WalkAttempts(directory, startNs, (Vibrator) getSystemService(VIBRATOR_SERVICE));
                Intent finish = new Intent(this, SensorCapture.class).setAction(END_WALK).putExtra("session", activeWalk);
                Intent open = new Intent(this, DailyWalk.class);
                int pf = PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT;
                startForeground(33, new Notification.Builder(this).setSmallIcon(android.R.drawable.ic_menu_compass)
                        .setContentTitle("Walk trial").setContentText("Recording on this phone. Tap to mark a raise.")
                        .setContentIntent(PendingIntent.getActivity(this, 33, open, pf))
                        .addAction(android.R.drawable.ic_menu_close_clear_cancel, "End walk",
                                PendingIntent.getService(this, 33, finish, pf))
                        .setOngoing(true).setOnlyAlertOnce(true).build());
            }
            output = new BufferedWriter(new FileWriter(new File(directory, "events.csv")));
            active = true;
            output.write("sensor_type,event_boottime_ns,callback_boottime_ns,interactive,x,y,z\n");
            if (task != null) {
                participant = intent.getStringExtra("participant");
                step = intent.getIntExtra("step", -1);
                captureLock = ((PowerManager) getSystemService(POWER_SERVICE)).newWakeLock(
                        PowerManager.PARTIAL_WAKE_LOCK, "Nexus6Lab:referenceCapture");
                captureLock.acquire(durationMs + 5000);
            }
            if (!"wake_only".equals(label)) {
                register(Sensor.TYPE_ACCELEROMETER, false);
                register(Sensor.TYPE_GYROSCOPE, false);
                register(Sensor.TYPE_LIGHT, false);
            }
            register(Sensor.TYPE_PROXIMITY, true);
            register(22, true);  // Android tilt detector (special reporting mode)
            register(Sensor.TYPE_SIGNIFICANT_MOTION, true);
            register(25, true);  // Optional pickup gesture; obtain by enumerating public sensor list.
            if (task != null) startService(new Intent(this, Standby.class).setAction(Standby.MOTION)
                    .putExtra("dry", true).putExtra("walk", walk).putExtra("capture_owner", session.toString()));
            status(walk ? "Walk trial in progress" : "Collecting " + label + " for 15 seconds");
            Intent stop = new Intent(this, SensorCapture.class).setAction("deadline")
                    .putExtra("session", directory.getName());
            deadline = PendingIntent.getService(this, 0, stop, PendingIntent.FLAG_UPDATE_CURRENT);
            AlarmManager alarms = (AlarmManager) getSystemService(ALARM_SERVICE);
            alarms.setExactAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP,
                    startNs / 1000000 + durationMs, deadline);
            timer.postDelayed(timeout, durationMs);
        } catch (Exception e) {
            finishTrial("error: " + e.toString());
        }
        return START_NOT_STICKY;
    }

    private void register(int type, boolean wake) throws JSONException {
        Sensor match = null;
        for (Sensor s : manager.getSensorList(type)) {
            if (s.isWakeUpSensor() == wake) { match = s; break; }
        }
        JSONObject row = new JSONObject().put("type", type).put("requested_wake", wake);
        if (match != null) {
            boolean accepted;
            if (match.getReportingMode() == Sensor.REPORTING_MODE_ONE_SHOT) {
                accepted = manager.requestTriggerSensor(triggerListener, match);
                if (accepted) triggers.add(match);
            } else {
                accepted = manager.registerListener(this, match, 20000, 0);
            }
            row.put("name", match.getName()).put("fifo_max", match.getFifoMaxEventCount())
                    .put("reported_mA", match.getPower()).put("registered", accepted);
        } else row.put("registered", false);
        registrations.put(row);
    }

    private boolean interactive() {
        return ((PowerManager) getSystemService(Context.POWER_SERVICE)).isInteractive();
    }

    @Override public void onAccuracyChanged(Sensor sensor, int accuracy) { }
    @Override public void onSensorChanged(SensorEvent event) {
        record(event.sensor, event.timestamp, event.values);
    }

    private void record(Sensor sensor, long eventNs, float[] values) {
        if (output == null) return;
        long delivered = SystemClock.elapsedRealtimeNanos();
        if (delivered - startNs >= durationMs * 1000000L) { finishTrial("complete"); return; }
        boolean screen = interactive();
        observedScreenOff |= !screen;
        int type = sensor.getType();
        try {
            output.write(type + "," + eventNs + "," + delivered + "," + (screen ? 1 : 0));
            for (int i = 0; i < 3; i++) output.write("," + (i < values.length ? Float.toString(values[i]) : ""));
            output.newLine();
            counts.put(type, counts.containsKey(type) ? counts.get(type) + 1 : 1);
            if (walk && delivered >= nextFlushNs) {
                output.flush();
                nextFlushNs = delivered + 1000000000L;
            }
        } catch (IOException e) { finishTrial("write failed: " + e); }
    }

    private void status(String message) {
        getSharedPreferences("probe", MODE_PRIVATE).edit().putString("status", message).apply();
        Log.i(TAG, message);
    }

    private void finishTrial(String outcome) {
        if (walk && attempts != null) {
            attempts.close();
            if (attempts.failed) outcome = "attempt_marker_write_error";
        }
        if (directory != null && directory.getName().equals(Standby.captureOwner))
            stopService(new Intent(this, Standby.class));
        timer.removeCallbacks(timeout);
        if (deadline != null) {
            ((AlarmManager) getSystemService(ALARM_SERVICE)).cancel(deadline);
            deadline = null;
        }
        if (manager != null) {
            manager.unregisterListener(this);
            for (Sensor sensor : triggers) manager.cancelTriggerSensor(triggerListener, sensor);
            triggers.clear();
        }
        try {
            if (output != null) { output.close(); output = null; }
            if (directory != null) {
                JSONObject eventCounts = new JSONObject();
                for (Map.Entry<Integer,Integer> entry : counts.entrySet())
                    eventCounts.put(entry.getKey().toString(), entry.getValue());
                JSONObject summary = new JSONObject().put("outcome", outcome).put("label", label)
                        .put("session", directory.getName()).put("start_boottime_ns", startNs)
                        .put("end_boottime_ns", SystemClock.elapsedRealtimeNanos())
                        .put("started_interactive", startedInteractive).put("ended_interactive", interactive())
                        .put("callback_while_noninteractive", observedScreenOff)
                        .put("registrations", registrations).put("event_counts", eventCounts);
                if (walk) summary.put("task", task).put("participant", participant).put("role", datasetRole)
                        .put("duration_limit_ms", durationMs).put("protocol", WALK)
                        .put("walk_attempts", attempts == null ? new JSONArray() : attempts.entries);
                else if (task != null) summary.put("task", task).put("participant", participant)
                        .put("step", step).put("protocol", "pose-pilot-v1");
                File pending = new File(directory, "summary.tmp");
                try (Writer out = new FileWriter(pending)) {
                    out.write(summary.toString(2));
                }
                if (!pending.renameTo(new File(directory, "summary.json"))) throw new IOException("summary rename");
                status(outcome + " - " + directory.getName());
                if (task != null && outcome.equals("complete")) ((Vibrator) getSystemService(VIBRATOR_SERVICE))
                        .vibrate(new long[]{0, 80, 130, 80}, -1);
            }
        } catch (Exception e) { status("Error saving trial: " + e); }
        finally {
            if (captureLock != null && captureLock.isHeld()) captureLock.release();
            if (walk) { activeWalk = null; attempts = null; stopForeground(true); }
            active = false; output = null; directory = null; stopSelf();
        }
    }

    @Override public void onDestroy() {
        if (output != null) finishTrial("interrupted");
        super.onDestroy();
    }
}
