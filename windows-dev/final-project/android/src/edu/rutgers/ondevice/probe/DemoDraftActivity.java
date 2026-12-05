package edu.rutgers.ondevice.probe;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.provider.CalendarContract;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONException;
import org.json.JSONObject;

/** Private, read-only preview of the offline draft whose notification the participant tapped. */
public final class DemoDraftActivity extends Activity {
    static String label(String type) {
        if ("email".equals(type)) return "Email draft";
        if ("calendar".equals(type)) return "Calendar draft";
        return "Note";
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        String value = getIntent().getStringExtra("card");
        if (value == null) { finish(); return; }
        try {
            JSONObject card = new JSONObject(value);
            String type = card.getString("type");
            String headline = card.getString("title");
            String content = card.getString("body");
            setTitle(label(type));
            ScrollView scroll = new ScrollView(this);
            LinearLayout layout = new LinearLayout(this);
            layout.setOrientation(LinearLayout.VERTICAL);
            int pad = Math.round(20 * getResources().getDisplayMetrics().density);
            layout.setPadding(pad, pad, pad, pad);
            TextView title = new TextView(this);
            title.setTextSize(24);
            title.setText(headline);
            layout.addView(title);
            TextView body = new TextView(this);
            body.setTextSize(18);
            body.setPadding(0, pad, 0, 0);
            body.setTextIsSelectable(true);
            body.setText(content);
            layout.addView(body);
            if ("email".equals(type) || "calendar".equals(type)) {
                boolean email = "email".equals(type);
                Button edit = new Button(this);
                edit.setText(email ? "Edit in email app" : "Edit in calendar");
                edit.setOnClickListener(v -> {
                    Intent editor = email
                            ? new Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:?subject="
                                    + Uri.encode(headline) + "&body=" + Uri.encode(content)))
                                    .putExtra(Intent.EXTRA_SUBJECT, headline).putExtra(Intent.EXTRA_TEXT, content)
                            : new Intent(Intent.ACTION_INSERT, CalendarContract.Events.CONTENT_URI)
                                    .putExtra(CalendarContract.Events.TITLE, headline)
                                    .putExtra(CalendarContract.Events.DESCRIPTION, content);
                    try { startActivity(editor); }
                    catch (ActivityNotFoundException e) {
                        Toast.makeText(this, "No compatible app found. The draft is saved on your phone.", Toast.LENGTH_LONG).show();
                    }
                });
                layout.addView(edit);
            }
            scroll.addView(layout);
            setContentView(scroll);
        } catch (JSONException e) { finish(); }
    }
}
