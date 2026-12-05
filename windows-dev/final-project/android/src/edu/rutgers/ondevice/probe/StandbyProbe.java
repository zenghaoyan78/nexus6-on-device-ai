package edu.rutgers.ondevice.probe;

import android.app.Activity;
import android.app.Instrumentation;
import android.app.KeyguardManager;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.PowerManager;
import android.os.SystemClock;

/** Starts the actual service without microphone access, observes idle, then stops it. */
public class StandbyProbe extends Instrumentation {
    private String mode;

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        mode = arguments == null ? null : arguments.getString("mode");
        start();
    }

    @Override public void onStart() {
        Context context = getTargetContext();
        Bundle receipt = new Bundle();
        if (!Standby.BASELINE.equals(mode) && !Standby.MOTION.equals(mode)) {
            receipt.putString("error", "expected proximity or motion_first");
            finish(Activity.RESULT_CANCELED, receipt);
            return;
        }
        Intent service = new Intent(context, Standby.class);
        context.startService(service.setAction(mode).putExtra("dry", true));
        SystemClock.sleep(5000);
        receipt.putString("service", Standby.state);
        KeyguardManager keyguard = (KeyguardManager) context.getSystemService(Context.KEYGUARD_SERVICE);
        PowerManager power = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
        receipt.putBoolean("keyguard", keyguard.isKeyguardLocked());
        receipt.putBoolean("interactive", power.isInteractive());
        boolean success = !Standby.state.isEmpty() && keyguard.isKeyguardLocked() && !power.isInteractive();
        context.stopService(service);
        waitForIdleSync();
        long deadline = SystemClock.elapsedRealtime() + 2000;
        while (!Standby.state.isEmpty() && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(20);
        receipt.putBoolean("stopped", Standby.state.isEmpty());
        finish(success && Standby.state.isEmpty() ? Activity.RESULT_OK : Activity.RESULT_CANCELED, receipt);
    }
}
