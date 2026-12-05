package edu.rutgers.ondevice.probe;

/** Lightweight endpoint baseline for 20 ms little-endian PCM16 frames. */
final class SpeechWindow {
    enum Event { WAITING, START, VOICE, END, QUIET, LIMIT }
    static final int BYTES = 640;
    static final int PREVIOUS_FRAMES = 20;
    private int frames, consecutive, silence;
    private boolean speaking;
    private double noise = 32;

    Event accept(byte[] pcm) {
        if (pcm.length != BYTES) throw new IllegalArgumentException("Expected one 20 ms frame");
        double sum = 0;
        for (int i = 0; i < pcm.length; i += 2) {
            int sample = (short) ((pcm[i] & 255) | (pcm[i + 1] << 8));
            sum += (double) sample * sample;
        }
        double rms = Math.sqrt(sum / (BYTES / 2));
        boolean active = rms >= Math.max(100, noise * (speaking ? 2.0 : 3.0));
        if (!active && !speaking) noise = 0.9 * noise + 0.1 * rms;
        frames++;
        if (!speaking) {
            consecutive = active ? consecutive + 1 : 0;
            if (consecutive >= 5) {
                speaking = true;
                return Event.START;
            }
            return frames >= 175 ? Event.QUIET : Event.WAITING;
        }
        silence = active ? 0 : silence + 1;
        if (silence >= 50) return Event.END;
        return frames >= 400 ? Event.LIMIT : Event.VOICE;
    }
}
