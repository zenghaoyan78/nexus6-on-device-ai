package edu.rutgers.ondevice.probe;

import android.content.Context;
import android.hardware.SensorEvent;
import android.hardware.SensorManager;
import android.os.Handler;
import android.os.Vibrator;
import java.io.File;

/** Drives production DemoTurn callbacks, using the JVM doubles in check_demo_turn.py. */
public final class DemoTurnCheck {
    private final File root;
    private DemoTurn turn;
    private File events;
    private int finishes;
    private String terminalKind;
    private boolean farRequested;

    private DemoTurnCheck(File root) { this.root = root; }

    private void start(String name) { start(name, true); }

    private void start(String name, boolean closeOnFar) {
        start(name, closeOnFar, false);
    }

    private void start(String name, boolean closeOnFar, boolean usbSpeech) {
        File base = new File(root, name);
        events = new File(base, "demo/events");
        Handler.clear();
        Vibrator.pulses.clear();
        VoiceEngine.farCount = finishes = 0;
        terminalKind = null;
        farRequested = false;
        turn = new DemoTurn(new Context(base), new SensorManager(), closeOnFar, usbSpeech, new DemoTurn.Owner() {
            public void status(String text) { }
            public void recordOutcome(String id, String kind, boolean requested) {
                java.util.UUID.fromString(id);
                expect(terminalKind == null, "one terminal diagnostic");
                terminalKind = kind;
                farRequested = requested;
            }
            public void finished(String text) { finishes++; }
        });
        turn.start(0L);
        turn.listening();
    }

    private static void expect(boolean value, String what) {
        if (!value) throw new AssertionError(what);
    }

    private void faceDown() {
        sample(0, 9.8f);
        for (int ms = 20; ms <= 400; ms += 20) {
            Handler.advance(20);
            sample(ms, -9.8f);
        }
    }

    private void sample(long ms, float z) {
        SensorEvent e = new SensorEvent();
        e.timestamp = ms * 1_000_000L;
        e.values = new float[]{0, 0, z};
        turn.onSensorChanged(e);
    }

    private void finished(String pulses) {
        expect(finishes == 1, "one terminal callback");
        expect(Vibrator.pulses.toString().equals(pulses), "haptic pattern " + pulses);
        // Android can have already queued callbacks when its service is stopped.
        turn.result("late callback", null);
        turn.failed("late failure", null);
        turn.listening();
        turn.processing(1234);
        Handler.advance(2000);
        expect(finishes == 1 && Vibrator.pulses.toString().equals(pulses), "late callback side effect");
    }

    private void run() throws Exception {
        expect(DemoLatency.elapsed(1234, 42, 4567, 42, true) == 3333, "same-boot elapsed");
        expect(DemoLatency.elapsed(1234, 42, 4567, 43, true) == -1, "reboot");
        expect(DemoLatency.elapsed(1234, -1, 4567, -1, true) == -1, "unknown boot");
        expect(DemoLatency.elapsed(1234, 42, 1000, 42, true) == -1, "invalid time");
        expect(DemoLatency.elapsed(1234, 42, 4567, 42, false) == -1, "ambiguous retry");
        start("early");
        turn.proximity(false);
        Handler.advance(300);
        turn.proximity(true);
        Handler.advance(100);
        expect(VoiceEngine.farCount == 0, "short far should return to listening");
        turn.proximity(false);
        Handler.advance(350);
        expect(VoiceEngine.farCount == 1, "sustained far should finish microphone input");
        turn.processing(1234);
        turn.result("Email Alex that I will be late.", null);
        Handler.advance(1599);
        expect(events.list().length == 1, "transcript exposed during undo grace");
        Handler.advance(1);
        finished("[1, 2]");
        expect("transcript".equals(terminalKind) && farRequested, "control FAR diagnostic");

        start("late", false);
        turn.proximity(false);
        Handler.advance(1000);
        expect(VoiceEngine.farCount == 0 && finishes == 0, "observe FAR without ending input");
        turn.processing(1234);
        Handler.advance(1600);
        expect(finishes == 0 && events.list().length == 2, "closed before decoder ready");
        turn.result("Remind me to call Alex tomorrow at four.", null);
        finished("[1, 2]");
        expect("transcript".equals(terminalKind) && !farRequested, "comparison transcript diagnostic");

        start("cancel");
        turn.proximity(false);
        Handler.advance(350);
        expect(VoiceEngine.farCount == 1, "stable removal before flip");
        turn.processing(1234);
        turn.result("discard me", null);
        Handler.advance(850); // Flip starts 1.20 s after initial far (350 ms to end input).
        faceDown();
        finished("[1, 3]");

        start("observe_cancel", false);
        turn.proximity(false);
        Handler.advance(800);
        faceDown();
        finished("[1, 3]");
        expect(VoiceEngine.farCount == 0 && "cancelled".equals(terminalKind) && !farRequested,
                "comparison still cancels before capture closure");

        start("abort");
        turn.processing(1234);
        turn.result("discard me", null);
        turn.abort();
        finished("[1]");

        byte[] sample = new byte[256000];
        for (int i = 0; i < sample.length; i++) sample[i] = (byte) i;
        start("usb_cancel", true, true);
        turn.processing(1234);
        turn.result(null, sample);
        Handler.advance(850);
        faceDown();
        finished("[1, 3]");
        expect(!new File(root, "usb_cancel/demo/pending-audio").exists(), "cancel never stages audio");

        start("usb_abort", true, true);
        turn.processing(1234);
        turn.result(null, sample);
        turn.abort();
        finished("[1]");
        expect(!new File(root, "usb_abort/demo/pending-audio").exists(), "abort never stages audio");

        start("usb_accept", true, true);
        turn.processing(1234);
        turn.result(null, sample);
        Handler.advance(1599);
        expect(events.list().length == 1 && !new File(root, "usb_accept/demo/pending-audio").exists(),
                "USB audio held in memory until grace ends");
        Handler.advance(1);
        finished("[1, 2]");

        File base = new File(root, "cleanup");
        UsbAudioSpool spool = new UsbAudioSpool(base);
        File dir = new File(base, "demo/events");
        expect(dir.mkdirs(), "test event directory");
        String id = java.util.UUID.randomUUID().toString();
        File legacy = new File(dir, java.util.UUID.randomUUID().toString() + ".json");
        expect(legacy.createNewFile(), "legacy fixture");
        File payload = new File(dir, id + ".json");
        File partial = new File(dir, id + ".partial");
        spool.track(id);
        expect(payload.createNewFile(), "pending event");
        File marker = new File(base, "demo/pending-audio/" + id);
        long created = marker.lastModified();
        expect(spool.sweep(created + UsbAudioSpool.RETAIN_MS - 1, false) == 1 && payload.exists(), "retain before deadline");
        spool.sweep(created + UsbAudioSpool.RETAIN_MS, false);
        expect(!payload.exists() && !marker.exists(), "expire at deadline");
        spool.track(id);
        expect(partial.createNewFile(), "interrupted publish");
        spool.sweep(created, true);
        expect(!partial.exists() && !marker.exists(), "stop cleans partial");
        spool.track(id);
        expect(payload.createNewFile(), "accepted event");
        spool.remove(id);
        expect(!payload.exists() && !marker.exists() && legacy.exists(), "ack removes only indexed audio");

        start("error", false);
        turn.failed("Recognition failed", null);
        finished("[1]");
        expect("error".equals(terminalKind) && !farRequested, "comparison error diagnostic");

        start("no_words");
        turn.processing(1234);
        turn.failed("No words recognized", null);
        finished("[1]");
    }

    public static void main(String[] args) throws Exception {
        new DemoTurnCheck(new File(args[0])).run();
    }
}
