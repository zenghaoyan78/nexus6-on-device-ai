package edu.rutgers.ondevice.probe;

import java.io.File;
import java.io.IOException;
import java.util.UUID;

/** Index only USB audio commits, so cleanup never removes phone-only transcripts. */
final class UsbAudioSpool {
    static final long RETAIN_MS = 5 * 60_000L;
    private final File markers, events;

    UsbAudioSpool(File filesDir) {
        markers = new File(filesDir, "demo/pending-audio");
        events = new File(filesDir, "demo/events");
    }

    // Create the marker first so even a crash while writing an audio partial can be cleaned up.
    void track(String id) throws IOException {
        if (!markers.isDirectory() && !markers.mkdirs() && !markers.isDirectory())
            throw new IOException("Audio marker directory");
        if (!new File(markers, id).createNewFile()) throw new IOException("Duplicate audio commit");
    }

    void remove(String id) {
        File marker = new File(markers, id);
        if (!marker.isFile()) return;
        File event = new File(events, id + ".json");
        File partial = new File(events, id + ".partial");
        boolean removed = !event.exists() || event.delete();
        boolean removedPartial = !partial.exists() || partial.delete();
        if (removed && removedPartial) marker.delete();
    }

    long sweep(long nowMs, boolean all) {
        long next = Long.MAX_VALUE;
        File[] pending = markers.listFiles();
        if (pending == null) return next;
        for (File marker : pending) {
            String id = marker.getName();
            try { if (!UUID.fromString(id).toString().equals(id)) continue; }
            catch (IllegalArgumentException invalid) { continue; }
            long age = nowMs - marker.lastModified();
            if (all || age >= RETAIN_MS || age < 0) {
                remove(id);
                if (marker.exists()) next = Math.min(next, 1000);
            } else next = Math.min(next, RETAIN_MS - age);
        }
        return next;
    }
}
