package edu.rutgers.ondevice.probe;

import android.content.Context;
import java.io.*;
import java.util.zip.*;

final class SpeechAssets {
    static final String MODEL_NAME = "vosk-model-small-en-us-0.15";

    static synchronized File prepareModel(Context context) throws IOException {
        File root = context.getFilesDir();
        File model = new File(root, MODEL_NAME);
        if (model.isDirectory()) return model;
        File staging = new File(root, "installing-model");
        if (!staging.isDirectory() && !staging.mkdir()) throw new IOException("Model staging directory");
        byte[] buffer = new byte[65536];
        try (ZipInputStream zip = new ZipInputStream(context.getAssets().open("model.zip"))) {
            ZipEntry entry;
            while ((entry = zip.getNextEntry()) != null) {
                File dest = new File(staging, entry.getName());
                if (!dest.getCanonicalPath().startsWith(staging.getCanonicalPath() + "/"))
                    throw new IOException("Invalid model entry");
                if (entry.isDirectory()) continue;
                File parent = dest.getParentFile();
                if (!parent.isDirectory() && !parent.mkdirs()) throw new IOException("Model directory");
                try (OutputStream out = new FileOutputStream(dest)) {
                    int count;
                    while ((count = zip.read(buffer)) != -1) out.write(buffer, 0, count);
                }
            }
        }
        if (!new File(staging, MODEL_NAME).renameTo(model)) throw new IOException("Model install failed");
        return model;
    }

}
