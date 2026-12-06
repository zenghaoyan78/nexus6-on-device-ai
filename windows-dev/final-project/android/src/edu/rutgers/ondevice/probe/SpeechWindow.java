package edu.rutgers.ondevice.probe;

/** Lightweight endpoint baseline for 20 ms little-endian PCM16 frames. */
final class SpeechWindow {
    enum Event { WAITING, START, VOICE, END, QUIET, LIMIT }
    static final int BYTES = 640;
    static final int PREVIOUS_FRAMES = 20;
    private final boolean desktop;
    private final double[] startupEnergy;
    private int frames, consecutive, silence;
    private int recentActivity;
    private boolean speaking;
    private double noise = 32;
    private double previousInput, previousOutput;

    SpeechWindow() { this(false); }

    SpeechWindow(boolean desktop) {
        this.desktop = desktop;
        startupEnergy = desktop ? new double[5] : null;
    }

    Event accept(byte[] pcm) {
        if (pcm.length != BYTES) throw new IllegalArgumentException("Expected one 20 ms frame");
        double sum = 0;
        for (int i = 0; i < pcm.length; i += 2) {
            int sample = (short) ((pcm[i] & 255) | (pcm[i + 1] << 8));
            double value = sample;
            if (desktop) {
                // A 100 Hz DC blocker affects only the endpoint detector, never the saved signal.
                double filtered = 0.962 * (previousOutput + value - previousInput);
                previousInput = value;
                previousOutput = filtered;
                value = filtered;
            }
            sum += value * value;
        }
        double rms = Math.sqrt(sum / (BYTES / 2));
        if (desktop && frames < startupEnergy.length) {
            startupEnergy[frames++] = rms;
            if (frames == startupEnergy.length) {
                java.util.Arrays.sort(startupEnergy);
                noise = startupEnergy[1];
            }
            return Event.WAITING;
        }
        double ratio = desktop ? (speaking ? 1.5 : 1.85) : (speaking ? 2.0 : 3.0);
        boolean active = rms >= Math.max(desktop ? 65 : 100, noise * ratio);
        if (!active && !speaking) {
            double gain = desktop ? (rms < noise ? 0.70 : 0.025) : 0.1;
            noise += gain * (rms - noise);
        }
        frames++;
        if (!speaking) {
            consecutive = active ? consecutive + 1 : 0;
            recentActivity = ((recentActivity << 1) | (active ? 1 : 0)) & 31;
            if (desktop ? Integer.bitCount(recentActivity) >= 4 : consecutive >= 5) {
                speaking = true;
                return Event.START;
            }
            return frames >= 175 ? Event.QUIET : Event.WAITING;
        }
        silence = active ? 0 : silence + 1;
        if (silence >= (desktop ? 35 : 50)) return Event.END;
        return frames >= 400 ? Event.LIMIT : Event.VOICE;
    }
}
