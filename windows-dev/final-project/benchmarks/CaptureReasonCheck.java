package edu.rutgers.ondevice.probe;

/** Host-side check. Compile with the app classes, android.jar and Vosk/JNA. */
public class CaptureReasonCheck {
    static void check(String input, boolean far, boolean error, String expected) {
        if (!expected.equals(VoiceEngine.closeReason(input, far, error)))
            throw new AssertionError(expected);
    }

    public static void main(String[] args) {
        check("QUIET", true, false, "FAR_BEFORE_START");
        check("QUIET", false, false, "NO_SPEECH_TIMEOUT");
        check("FAR", true, false, "FAR");
        check("END", false, false, "SILENCE");
        check("LIMIT", false, false, "LIMIT");
        check(null, false, false, "ABORT");
        check(null, false, true, "CAPTURE_ERROR");
        System.out.println("PASS: seven capture reason mappings");
    }
}
