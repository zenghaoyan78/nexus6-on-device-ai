package edu.rutgers.ondevice.probe;

import android.content.Context;
import android.provider.Settings;

/** A phone-only elapsed interval is meaningful only within a verified boot. */
final class DemoLatency {
    static int boot(Context context) {
        try {
            return Settings.Global.getInt(context.getContentResolver(), Settings.Global.BOOT_COUNT, -1);
        } catch (RuntimeException e) {
            return -1;
        }
    }

    static long elapsed(long released, int captureBoot, long notified, int notifyBoot, boolean firstPost) {
        if (!firstPost || captureBoot < 0 || captureBoot != notifyBoot || released < 0 || notified < released)
            return -1;
        return notified - released;
    }
}
