package edu.rutgers.ondevice.probe;

import android.app.*;
import android.content.*;
import android.hardware.*;
import android.media.AudioManager;
import android.os.*;
import android.util.Log;
import java.io.*;
import java.util.UUID;

/** API 25 foreground service: no polling or app wake lock during idle. */
public class Standby extends Service implements SensorEventListener {
    static final String BASELINE = "proximity", MOTION = "motion_first", DEMO = "demo", STOP = "stop";
    static final String DEMO_OBSERVE_FAR = "demo_observe_far";
    static final String DEMO_WINDOWS = "demo_windows_speech";
    static volatile String state = "", lastResult = "";
    static String captureOwner;
    private static final int NOTE = 32;
    private static final long WINDOW_MS = 3000;
    private final Handler main = new Handler();
    private SensorManager sensors;
    private Sensor prox, tilt, pickup;
    private boolean tiltRegistered, pickupRegistered, proxRegistered, far, dry;
    private boolean ending;
    private boolean walk;
    private String mode;
    private boolean demo;
    private boolean closeOnFar;
    private boolean usbSpeech;
    private UsbAudioSpool usbSpool;
    private final Runnable expireUsbAudio = new Runnable() {
        public void run() {
            main.removeCallbacks(this);
            long next = usbSpool.sweep(System.currentTimeMillis(), false);
            if (next != Long.MAX_VALUE) main.postDelayed(this, next);
        }
    };
    private DemoTurn demoTurn;
    private long windowStartNs, windowEndNs;
    private PowerManager power;
    private PowerManager.WakeLock lock;
    private VoiceEngine engine;
    private PrintWriter trace;
    private final Runnable expire = () -> endWindow("window_timeout");
    private final Runnable watchdog = () -> {
        if (demoTurn != null) demoTurn.failed("Demo recognition timed out", null);
        else fail("voice_timeout");
    };

    private final TriggerEventListener pickupListener = new TriggerEventListener() {
        @Override public void onTrigger(TriggerEvent event) {
            if (ending) return;
            pickupRegistered = sensors.requestTriggerSensor(this, pickup);
            motion("pickup", event.timestamp);
        }
    };

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        usbSpool = new UsbAudioSpool(getFilesDir());
        expireUsbAudio.run();
        sensors = (SensorManager) getSystemService(SENSOR_SERVICE);
        power = (PowerManager) getSystemService(POWER_SERVICE);
        lock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Nexus6Lab:gesture");
        lock.setReferenceCounted(false);
        tilt = sensors.getDefaultSensor(22, true);
        pickup = sensors.getDefaultSensor(25, true);
        prox = sensors.getDefaultSensor(Sensor.TYPE_PROXIMITY, true);
    }

    @Override public int onStartCommand(Intent i, int flags, int id) {
        String action = i == null ? null : i.getAction();
        if (STOP.equals(action)) { ending = true; stopSelf(); return START_NOT_STICKY; }
        if (ending || mode != null) return START_NOT_STICKY;
        usbSpeech = DEMO_WINDOWS.equals(action);
        closeOnFar = usbSpeech || DEMO.equals(action);
        demo = closeOnFar || DEMO_OBSERVE_FAR.equals(action);
        if (!demo && !MOTION.equals(action) && !BASELINE.equals(action)) { stopSelf(); return START_NOT_STICKY; }
        mode = demo ? MOTION : action;
        dry = !demo && i.getBooleanExtra("dry", false);
        captureOwner = dry ? i.getStringExtra("capture_owner") : null;
        walk = captureOwner != null && i.getBooleanExtra("walk", false);
        lastResult = "";
        update("Standby - " + mode);
        try {
            File dir = new File(getFilesDir(), demo ? "demo/traces" : "standby");
            if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("trace directory");
            String session = captureOwner == null ? UUID.randomUUID().toString() : UUID.fromString(captureOwner).toString();
            trace = new PrintWriter(new FileWriter(new File(dir, session + ".csv")));
            if (captureOwner != null) main.postDelayed(() -> stopSelf(), walk ? SensorCapture.WALK_MS + 5000 : 18000);
            trace.println("mode,event,sensor_boottime_ns,delivery_boottime_ns,interactive");
            mark(dry ? "start_dry" : "start", 0);
            tiltRegistered = tilt != null && sensors.registerListener(this, tilt, SensorManager.SENSOR_DELAY_NORMAL);
            pickupRegistered = pickup != null && sensors.requestTriggerSensor(pickupListener, pickup);
            if (tiltRegistered) mark("tilt_on", 0);
            if (pickupRegistered) mark("pickup_on", 0);
            if (prox == null || (MOTION.equals(mode) && !tiltRegistered && !pickupRegistered))
                throw new IOException("wake sensor unavailable");
            if (BASELINE.equals(mode) && !enableProximity()) throw new IOException("proximity unavailable");
            if (MOTION.equals(mode)) mark("fixed_window_ms_" + WINDOW_MS, 0);
            mark("armed", 0);
            if (demo) {
                mark(closeOnFar ? "demo_far_stop_350ms" : "demo_far_observe_only", 0);
                if (usbSpeech) mark("demo_windows_speech", 0);
                update(demoReadyText());
            }
        } catch (Exception e) { fail("registration_error"); }
        return START_NOT_STICKY;
    }

    private void update(String text) {
        state = text;
        if (walk) return; // The owning reference capture provides the foreground notification.
        Intent open = new Intent(this, ProbeActivity.class);
        PendingIntent content = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE);
        Intent end = new Intent(this, Standby.class).setAction(STOP);
        PendingIntent stop = PendingIntent.getService(this, 0, end, PendingIntent.FLAG_IMMUTABLE);
        Notification note = new Notification.Builder(this).setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("Nexus 6 Lab - Standby").setContentText(text).setContentIntent(content)
                .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Stop", stop)
                .setVisibility(Notification.VISIBILITY_PRIVATE).setOnlyAlertOnce(true).setOngoing(true).build();
        startForeground(NOTE, note);
    }

    private String demoReadyText() {
        if (usbSpeech) return "Windows speech ready. Raise to speak.";
        return closeOnFar ? "Demo ready. Raise to speak." : "Demo ready. Moving away will not stop recording.";
    }

    private void mark(String name, long sensorNs) {
        long now = SystemClock.elapsedRealtimeNanos();
        String row = mode + "," + name + "," + sensorNs + "," + now + "," + (power.isInteractive() ? 1 : 0);
        if (trace != null) { trace.println(row); trace.flush(); }
        Log.i("Nexus6Standby", row);
    }

    private boolean enableProximity() {
        far = false;
        proxRegistered = sensors.registerListener(this, prox, SensorManager.SENSOR_DELAY_NORMAL);
        if (proxRegistered) mark("prox_on", 0);
        return proxRegistered;
    }

    private void disableProximity() {
        if (!proxRegistered) return;
        sensors.unregisterListener(this, prox);
        proxRegistered = false;
        mark("prox_off", 0);
    }

    private void motion(String kind, long ns) {
        mark(kind, ns);
        if (ending || !MOTION.equals(mode) || engine != null || demoTurn != null || proxRegistered) return;
        long now = SystemClock.elapsedRealtimeNanos();
        // Never open a fresh confirmation window for an already stale sensor event.
        windowStartNs = ns;
        windowEndNs = ns + WINDOW_MS * 1000000L;
        if (now >= windowEndNs) { mark("late_motion", ns); return; }
        lock.acquire(WINDOW_MS + 1000);
        if (!enableProximity()) { fail("prox_register_failed"); return; }
        main.postDelayed(expire, (windowEndNs - now) / 1000000L + 1);
    }

    @Override public void onSensorChanged(SensorEvent e) {
        if (ending) return;
        if (e.sensor == tilt) { motion("tilt", e.timestamp); return; }
        if (e.sensor != prox || !proxRegistered) return;
        boolean near = e.values[0] < Math.min(5f, e.sensor.getMaximumRange());
        mark(near ? "near" : "far", e.timestamp);
        if (demoTurn != null) {
            if (e.timestamp >= windowStartNs) demoTurn.proximity(near);
            return;
        }
        if (MOTION.equals(mode) && ((near && e.timestamp < windowStartNs) ||
                SystemClock.elapsedRealtimeNanos() > windowEndNs)) return;
        if (!near) { far = true; return; }
        // Require a fresh far -> near edge; a phone already covered in a pocket is ambiguous.
        if (!far) { mark("near_without_far", e.timestamp); return; }
        far = false;
        if (engine != null) return;
        int audioMode = ((AudioManager) getSystemService(AUDIO_SERVICE)).getMode();
        if (audioMode == AudioManager.MODE_IN_CALL || audioMode == AudioManager.MODE_IN_COMMUNICATION
                || audioMode == AudioManager.MODE_RINGTONE) {
            mark("call_suppressed", e.timestamp);
            if (MOTION.equals(mode)) endWindow("call_end");
            return;
        }
        if (dry) {
            mark("dry_gate", e.timestamp);
            WalkAttempts attempts = SensorCapture.attempts;
            if (walk && attempts != null && attempts.session.equals(captureOwner) && attempts.onGate(e.timestamp))
                mark("attempt_hit", e.timestamp);
            if (MOTION.equals(mode)) endWindow("dry_end");
            return;
        }
        long nearNs = e.timestamp;
        main.removeCallbacks(expire);
        if (MOTION.equals(mode) && !demo) disableProximity();
        lock.acquire(32000);
        main.postDelayed(watchdog, 30000);
        update("Opening microphone");
        mark("voice_trigger", nearNs);
        if (demo) {
            windowStartNs = nearNs;
            demoTurn = new DemoTurn(this, sensors, closeOnFar, usbSpeech, new DemoTurn.Owner() {
                public void status(String message) { update(message); }
                public void recordOutcome(String id, String kind, boolean farStopRequested) {
                    if (usbSpeech && "transcript".equals(kind)) expireUsbAudio.run();
                    // One private trace row per terminal event. No recognized text or audio.
                    mark("demo_outcome utterance_id=" + id + " far_policy="
                            + (closeOnFar ? "stop_350ms" : "observe_only")
                            + " kind=" + kind + " far_stop_requested=" + farStopRequested, 0);
                }
                public void finished(String message) {
                    main.removeCallbacks(watchdog);
                    disableProximity();
                    releaseLock();
                    demoTurn = null;
                    lastResult = message;
                    if (!ending) update(demoReadyText());
                }
            });
            demoTurn.start(nearNs);
            return;
        }
        engine = new VoiceEngine(this, false, new VoiceEngine.Listener() {
            public void listening() { mark("audio_ready", nearNs); update("Recording"); }
            public void processing() { mark("mic_closed", 0); update("Transcribing"); }
            public void result(String text, byte[] ignored) {
                mark("result", 0);
                lastResult = text;
                main.removeCallbacks(watchdog);
                engine.close();
                engine = null;
                releaseLock();
                update("Standby - " + mode);
            }
        });
        engine.start(nearNs);
    }

    @Override public void onAccuracyChanged(Sensor s, int accuracy) { }

    private void endWindow(String why) {
        main.removeCallbacks(expire);
        mark(why, 0);
        disableProximity();
        releaseLock();
    }

    private void releaseLock() { if (lock.isHeld()) lock.release(); }

    private void fail(String reason) {
        mark(reason, 0);
        lastResult = reason;
        ending = true;
        stopSelf();
    }

    @Override public void onDestroy() {
        ending = true;
        main.removeCallbacksAndMessages(null);
        if (demoTurn != null) demoTurn.abort();
        if (usbSpeech) usbSpool.sweep(System.currentTimeMillis(), true);
        if (engine != null) { engine.close(); engine = null; }
        disableProximity();
        sensors.unregisterListener(this);
        if (pickupRegistered) sensors.cancelTriggerSensor(pickupListener, pickup);
        releaseLock();
        mark("stop", 0);
        if (trace != null) trace.close();
        state = "";
        captureOwner = null;
        stopForeground(true);
        super.onDestroy();
    }
}
