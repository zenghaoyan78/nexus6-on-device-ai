package edu.rutgers.ondevice.probe;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.file.Files;
import java.nio.file.Paths;

/** Replay complete PCM buffers through the same endpoint used by AudioRecord. */
public final class DesktopEndpointCheck {
    static String detect(byte[] audio, boolean desktop) {
        SpeechWindow window = new SpeechWindow(desktop);
        byte[] frame = new byte[SpeechWindow.BYTES];
        int start = -1;
        for (int offset = 0; offset + frame.length <= audio.length; offset += frame.length) {
            System.arraycopy(audio, offset, frame, 0, frame.length);
            int end = (offset + frame.length) / 32;
            SpeechWindow.Event event = window.accept(frame);
            if (event == SpeechWindow.Event.START) start = end;
            if (event == SpeechWindow.Event.END || event == SpeechWindow.Event.LIMIT
                    || event == SpeechWindow.Event.QUIET) return start + "," + end + "," + event;
        }
        return start + ",-1,OPEN";
    }

    public static void main(String[] args) throws Exception {
        BufferedReader input = new BufferedReader(new InputStreamReader(System.in, "UTF-8"));
        String path;
        while ((path = input.readLine()) != null) {
            byte[] data = Files.readAllBytes(Paths.get(path));
            System.out.println(detect(data, false) + "," + detect(data, true));
        }
    }
}
