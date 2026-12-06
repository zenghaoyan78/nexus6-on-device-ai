package edu.rutgers.ondevice.probe;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.SystemClock;
import android.util.Base64;
import android.util.Log;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import org.json.JSONException;
import org.json.JSONObject;

/** Receives one local draft from the USB host. The manifest restricts senders to the shell permission. */
public final class DemoResultReceiver extends BroadcastReceiver {
    private static final int MAX_BYTES = 65536;
    // Eight seconds of PCM may expand again when a JSON writer escapes base64 slashes.
    private static final int MAX_EVENT_BYTES = 768 * 1024;

    @Override public void onReceive(Context context, Intent intent) {
        try {
            String payload = intent.getStringExtra("payload");
            if (payload == null || payload.length() > MAX_BYTES) throw new IllegalArgumentException();
            String data = new String(Base64.decode(payload, Base64.NO_WRAP), StandardCharsets.UTF_8);
            JSONObject draft = new JSONObject(data);
            String id = field(draft, "utterance_id", 36);
            if (!UUID.fromString(id).toString().equals(id)) throw new IllegalArgumentException();
            String type = field(draft, "type", 12);
            if (!type.equals("email") && !type.equals("calendar") && !type.equals("note"))
                throw new IllegalArgumentException();
            String title = field(draft, "title", 256);
            String body = field(draft, "body", 8192);
            File dir = new File(context.getFilesDir(), "demo/results");
            File receipt = new File(dir, id + ".json");
            UsbAudioSpool audioSpool = new UsbAudioSpool(context.getFilesDir());
            if (receipt.isFile()) {
                audioSpool.remove(id);
                return; // Includes dismissed/opened notifications; the first draft wins.
            }
            File event = new File(context.getFilesDir(), "demo/events/" + id + ".json");
            JSONObject source = new JSONObject(read(event));
            if (!"transcript".equals(source.optString("kind")) || !id.equals(source.optString("utterance_id"))
                    || !id.equals(source.optString("event_id"))) throw new IllegalArgumentException();

            if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("results");
            JSONObject card = new JSONObject().put("utterance_id", id).put("type", type)
                    .put("title", title).put("body", body);
            File staging = new File(dir, id + ".partial");
            // A surviving partial means the first post might already have occurred. Re-post
            // the same card but omit its latency rather than timing a potentially later retry.
            boolean firstAttempt = staging.createNewFile();
            // Distinct data URIs keep every draft's tap target unique. The tag makes a retried
            // post after a crash replace the same notification; a completed receipt skips the post.
            Intent preview = new Intent(context, DemoDraftActivity.class)
                    .setData(new Uri.Builder().scheme("nexus6draft").authority("card").appendPath(id).build())
                    .putExtra("card", card.toString());
            PendingIntent open = PendingIntent.getActivity(context, 0, preview,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification notification = new Notification.Builder(context)
                    .setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle(DemoDraftActivity.label(type))
                    .setContentText(title).setVisibility(Notification.VISIBILITY_PRIVATE)
                    .setOnlyAlertOnce(true).setAutoCancel(true).setContentIntent(open).build();
            NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
            boolean enabled = manager.areNotificationsEnabled();
            manager.notify(id, 1, notification);
            long notifyReturnedMs = SystemClock.elapsedRealtime();
            long elapsed = DemoLatency.elapsed(source.optLong("capture_end_elapsed_ms", -1),
                    source.optInt("capture_end_boot", -1), notifyReturnedMs, DemoLatency.boot(context),
                    firstAttempt && enabled);
            if (elapsed >= 0) card.put("capture_to_notification_ms", elapsed);
            try (FileOutputStream out = new FileOutputStream(staging)) {
                out.write(card.toString().getBytes(StandardCharsets.UTF_8));
                out.getFD().sync();
            }
            if (!staging.renameTo(receipt)) throw new IOException("commit");
            audioSpool.remove(id);
        } catch (IOException | JSONException | RuntimeException e) {
            Log.w("Nexus6Demo", "Draft delivery refused or incomplete (" + e.getClass().getSimpleName() + ")");
        }
    }

    private static String field(JSONObject item, String key, int limit) throws JSONException {
        Object value = item.get(key);
        if (!(value instanceof String)) throw new IllegalArgumentException();
        String text = (String) value;
        if (text.trim().isEmpty() || text.length() > limit) throw new IllegalArgumentException();
        return text;
    }

    private static String read(File file) throws IOException {
        try (FileInputStream in = new FileInputStream(file)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[1024];
            int n;
            while ((n = in.read(buf)) != -1) {
                if (out.size() + n > MAX_EVENT_BYTES) throw new IOException("oversize");
                out.write(buf, 0, n);
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }
}
