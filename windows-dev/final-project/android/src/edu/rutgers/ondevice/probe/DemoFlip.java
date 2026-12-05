package edu.rutgers.ondevice.probe;

/** Recognize a deliberate change from a held pose to a stable screen-down pose. */
final class DemoFlip {
    private static final long HOLD_NS = 350_000_000L;
    private static final long MAX_SAMPLE_GAP_NS = 180_000_000L;
    private boolean sawHeldPose;
    private long downSince = -1, last = -1;

    boolean sample(long ns, float x, float y, float z) {
        if (ns <= last) return false;
        if (ns - last > MAX_SAMPLE_GAP_NS) downSince = -1;
        last = ns;
        double g = Math.sqrt(x*x + y*y + z*z);
        if (g < 7.5 || g > 12 || Double.isNaN(g)) {
            downSince = -1;
            return false;
        }
        if (z / g > -0.45) sawHeldPose = true;
        if (!sawHeldPose || z / g > -0.88) {
            downSince = -1;
            return false;
        }
        if (downSince < 0) downSince = ns;
        return ns - downSince >= HOLD_NS;
    }
}
