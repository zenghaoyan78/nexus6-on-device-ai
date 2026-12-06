#!/usr/bin/env python3
"""Exercise production DemoTurn and DemoFlip on a host JDK without a device or Android runtime."""
import json
import base64
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import UUID

HERE = Path(__file__).resolve().parent
PACKAGE = "edu.rutgers.ondevice.probe"
SOURCE = HERE.parent / "android/src" / PACKAGE.replace(".", "/")

# Only the OS, recognizer callbacks and JSON writer are replaced. The production classes
# own timers, sensor decisions, sync/rename publication and suppression of late results.
STUBS = {
    "android.content.Context": """
        private final java.io.File dir;
        public static final String VIBRATOR_SERVICE = "vibrator";
        public Context(java.io.File dir) { this.dir = dir; }
        public Object getContentResolver() { return null; }
        public java.io.File getFilesDir() { return dir; }
        public Object getSystemService(String name) { return new android.os.Vibrator(); }
    """,
    "android.provider.Settings": """
        public static class Global {
            public static final String BOOT_COUNT = "boot_count";
            public static int getInt(Object resolver, String key, int missing) { return 42; }
        }
    """,
    "android.os.Vibrator": """
        public static final java.util.List<Integer> pulses = new java.util.ArrayList<>();
        public void vibrate(long ms) { pulses.add(1); }
        public void vibrate(long[] pattern, int repeat) { pulses.add(pattern.length / 2); }
    """,
    "android.util.Base64": """
        public static final int NO_WRAP = 2;
        public static String encodeToString(byte[] bytes, int flags) {
            return java.util.Base64.getEncoder().encodeToString(bytes);
        }
    """,
    "android.os.Looper": "public static Looper getMainLooper() { return new Looper(); }",
    "android.os.Handler": """
        private static long now;
        private static final java.util.Map<Runnable, Long> jobs = new java.util.LinkedHashMap<>();
        public Handler(Looper looper) {}
        public void postDelayed(Runnable r, long ms) { jobs.put(r, now + ms); }
        public void removeCallbacks(Runnable r) { jobs.remove(r); }
        public void removeCallbacksAndMessages(Object token) { jobs.clear(); }
        public static void clear() { jobs.clear(); now = 0; }
        public static void advance(long ms) {
            now += ms;
            for (Runnable r : new java.util.ArrayList<>(jobs.keySet())) {
                if (jobs.containsKey(r) && jobs.get(r) <= now) { jobs.remove(r); r.run(); }
            }
        }
    """,
    "android.hardware.SensorManager": """
        public static final int SENSOR_DELAY_GAME = 1;
        public Sensor getDefaultSensor(int type) { return new Sensor(); }
        public boolean registerListener(SensorEventListener l, Sensor s, int delay) { return true; }
        public void unregisterListener(SensorEventListener l) {}
    """,
    "android.hardware.Sensor": "public static final int TYPE_ACCELEROMETER = 1;",
    "android.hardware.SensorEvent": "public long timestamp; public float[] values;",
    "android.hardware.SensorEventListener": """
        void onSensorChanged(SensorEvent event);
        void onAccuracyChanged(Sensor sensor, int accuracy);
    """,
    "org.json.JSONObject": r'''
        private final java.util.StringJoiner fields = new java.util.StringJoiner(",", "{", "}");
        private static String quote(String s) {
            return "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
        }
        public JSONObject put(String key, Object value) {
            fields.add(quote(key) + ":" + (value instanceof Number || value instanceof JSONObject
                    ? value : quote(value.toString())));
            return this;
        }
        public String toString() { return fields.toString(); }
    ''',
    PACKAGE + ".VoiceEngine": """
        interface Listener {
            void listening();
            default void processing() {}
            default void processing(long releaseMs) { processing(); }
            void result(String text, byte[] audio);
            void failed(String text, byte[] audio);
        }
        static int farCount;
        static VoiceEngine forUsb(android.content.Context c, Listener listener) {
            return new VoiceEngine(c, true, false, listener);
        }
        VoiceEngine(android.content.Context c, boolean keepAudio, boolean haptics, Listener listener) {}
        void start(long ns, String id) { java.util.UUID.fromString(id); }
        void close() {}
        void finishInput() { farCount++; }
    """,
}


def run(root):
    sources = []
    for name, members in STUBS.items():
        package, _, cls = name.rpartition(".")
        kind = "interface" if cls == "SensorEventListener" else "class"
        source = root.joinpath(*name.split(".")).with_suffix(".java")
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(f"package {package};\npublic {kind} {cls} {{\n{members}\n}}", encoding="utf-8")
        sources.append(source)
    sources.extend([SOURCE / "DemoTurn.java", SOURCE / "DemoFlip.java", SOURCE / "DemoLatency.java",
                    SOURCE / "UsbAudioSpool.java", HERE / "DemoTurnCheck.java"])
    subprocess.run(["javac", "-encoding", "UTF-8", "--release", "8", "-d", root, *sources], check=True)
    subprocess.run(["java", "-cp", root, PACKAGE + ".DemoTurnCheck", root], check=True)

    for name, kinds in (("usb_accept", ["listening", "closed", "transcript"]),
                        ("usb_cancel", ["listening", "cancelled"]), ("usb_abort", ["listening", "error"])):
        rows = [json.loads(f.read_text(encoding="utf-8")) for f in (root / name / "demo/events").glob("*.json")]
        assert sorted(r["kind"] for r in rows) == sorted(kinds)
        for row in rows:
            assert "text" not in row
            if row["kind"] == "transcript":
                assert row["event_id"] == row["utterance_id"] and row["capture_end_elapsed_ms"] == 1234
                audio = row["audio"]
                assert (audio["encoding"], audio["channels"], audio["sample_rate"]) == ("pcm_s16le", 1, 16000)
                assert base64.b64decode(audio["data"], validate=True) == bytes(range(256)) * 1000
            else:
                assert "audio" not in row
    print("PASS: maximum-length USB payload round-trip; flip and stop leave no audio; ACK, expiry and cleanup")

    expected = {
        "early": ["listening", "closed", "transcript"],
        "late": ["listening", "closed", "transcript"],
        "cancel": ["listening", "cancelled"],
        "observe_cancel": ["listening", "cancelled"],
        "abort": ["listening", "error"],
        "error": ["listening", "error"],
        "no_words": ["listening", "error"],
    }
    # Simulate only the USB command boundary. Feed the newly published event bytes through
    # the same host parser, SQLite store and draft/ack loop used for a connected device.
    sys.path.insert(0, str(HERE.parent / "demo"))
    from host import Store, return_drafts
    from model_draft import generate_model_draft
    from test_host import Mailbox, REMOTE
    mailbox = Mailbox()
    store = Store(root / "turns.sqlite", "usb")
    for name, kinds in expected.items():
        seen, ids = [], set()
        for f in (root / name / "demo/events").iterdir():
            row = json.loads(f.read_text(encoding="utf-8"))
            assert f.name == str(UUID(row["event_id"])) + ".json", (name, f)
            ids.add(UUID(row["utterance_id"]))
            seen.append(row["kind"])
            mailbox.files[f"{REMOTE}/events/{f.name}"] = f.read_bytes()
            if row["kind"] == "transcript":
                assert row["capture_end_boot"] == 42 and row["capture_end_elapsed_ms"] == 1234
                assert row["text"].startswith(("Email Alex", "Remind me")) and row["event_id"] == row["utterance_id"]
            else:
                assert "capture_end_boot" not in row and "capture_end_elapsed_ms" not in row
                assert "text" not in row and row["event_id"] != row["utterance_id"]
        assert len(ids) == 1 and sorted(seen) == sorted(kinds), (name, seen)
    store.ingest(mailbox.read_events(store.known()))
    offline = lambda uid, text: generate_model_draft(uid, text, endpoint="")
    return_drafts(store, mailbox, offline)
    return_drafts(store, mailbox, offline)
    snap = store.snapshot()
    assert len(snap["events"]) == sum(map(len, expected.values()))
    assert sorted(c["type"] for c in snap["cards"]) == ["calendar", "email"]
    assert all(c["status"] == "delivered" and c["source"] == "template" for c in snap["cards"])
    assert mailbox.broadcasts == 2 and "discard me" not in "\n".join(store.db.iterdump())
    store.db.close()
    print("PASS: seven production DemoTurn scenarios; FAR stop/observe, 1,599/1,600 ms boundary; 16 events -> "
          "2 draft receipts (email/calendar), 0 cancelled/error/aborted drafts, 2 broadcasts over 2 passes")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
