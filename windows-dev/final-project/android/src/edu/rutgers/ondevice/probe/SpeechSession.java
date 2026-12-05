package edu.rutgers.ondevice.probe;

import android.os.SystemClock;
import java.util.ArrayDeque;
import java.util.concurrent.*;
import org.json.JSONObject;
import org.vosk.Model;
import org.vosk.Recognizer;

/** Single producer, single decoder, at most eight seconds of frames. */
final class SpeechSession {
    private static final byte[] EOF = new byte[0];
    private final SpeechWindow window = new SpeechWindow();
    private final ArrayDeque<byte[]> prefix = new ArrayDeque<>();
    private final BlockingQueue<byte[]> frames = new LinkedBlockingQueue<>();
    final CountDownLatch closed = new CountDownLatch(1);
    private boolean streaming;
    long closedMs;
    byte[] audio;
    String error;
    String reason;

    SpeechWindow.Event accept(byte[] frame) {
        SpeechWindow.Event event = window.accept(frame);
        if (streaming) {
            frames.add(frame);
        } else {
            prefix.addLast(frame);
            if (prefix.size() > SpeechWindow.PREVIOUS_FRAMES) prefix.removeFirst();
            if (event == SpeechWindow.Event.START) {
                frames.addAll(prefix);
                prefix.clear();
                streaming = true;
            }
        }
        return event;
    }

    void finish() {
        closedMs = SystemClock.elapsedRealtime();
        frames.add(EOF);
        closed.countDown();
    }

    String decode(Model model) throws Exception {
        StringBuilder text = new StringBuilder();
        try (Recognizer recognizer = new Recognizer(model, 16000f)) {
            while (true) {
                byte[] frame = frames.take();
                if (frame == EOF) break;
                if (Thread.interrupted()) throw new InterruptedException();
                if (recognizer.acceptWaveForm(frame, frame.length)) append(text, recognizer.getResult());
            }
            append(text, recognizer.getFinalResult());
        }
        return text.toString();
    }

    private static void append(StringBuilder text, String json) throws Exception {
        String part = new JSONObject(json).getString("text").trim();
        if (!part.isEmpty()) {
            if (text.length() > 0) text.append(' ');
            text.append(part);
        }
    }
}
