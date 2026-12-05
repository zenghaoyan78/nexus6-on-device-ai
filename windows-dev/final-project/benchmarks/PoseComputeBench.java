import java.util.Arrays;
import java.util.Random;

/** Measures CPU arithmetic only. Generated weights and data carry no gesture information. */
public final class PoseComputeBench {
    private static final int SAMPLES = 30, AXES = 6, CHANNELS = 8;
    private final Random random = new Random(30);
    private final float[] firstWeights = values(5 * AXES * CHANNELS);
    private final float[] secondWeights = values(3 * CHANNELS * CHANNELS);
    private final float[] firstBias = values(CHANNELS), secondBias = values(CHANNELS);
    private final float[] head = values(CHANNELS), headBias = values(1);
    private final float[] first = new float[(SAMPLES - 4) * CHANNELS];
    private final float[] second = new float[(SAMPLES - 6) * CHANNELS];

    private float[] values(int count) {
        float[] result = new float[count];
        for (int i = 0; i < count; i++) result[i] = random.nextFloat() - 0.5f;
        return result;
    }

    private static void convolve(float[] input, float[] output, int axes, int width,
                                 float[] weights, float[] bias) {
        for (int t = 0; t < output.length / CHANNELS; t++) {
            for (int c = 0; c < CHANNELS; c++) {
                float sum = bias[c];
                int offset = c * width * axes;
                for (int k = 0; k < width * axes; k++)
                    sum += input[t * axes + k] * weights[offset + k];
                output[t * CHANNELS + c] = Math.max(0f, sum);
            }
        }
    }

    private float score(float[] input) {
        convolve(input, first, AXES, 5, firstWeights, firstBias);
        convolve(first, second, CHANNELS, 3, secondWeights, secondBias);
        float sum = 0;
        for (int i = 0; i < second.length; i++) sum += second[i] * head[i % CHANNELS];
        return headBias[0] + sum / (SAMPLES - 6);
    }

    public static void main(String[] args) {
        PoseComputeBench bench = new PoseComputeBench();
        float[][] inputs = new float[8][];
        for (int i = 0; i < inputs.length; i++) inputs[i] = bench.values(SAMPLES * AXES);
        long start = System.nanoTime();
        double checksum = bench.score(inputs[0]);
        long firstNs = System.nanoTime() - start;
        for (int i = 0; i < 100; i++) checksum += bench.score(inputs[i % inputs.length]);
        long[] times = new long[400];
        for (int i = 0; i < times.length; i++) {
            start = System.nanoTime();
            checksum += bench.score(inputs[i % inputs.length]);
            times[i] = System.nanoTime() - start;
        }
        Arrays.sort(times);
        System.out.println("{\"first_ns\":" + firstNs + ",\"p50_ns\":" + times[199]
                + ",\"p95_ns\":" + times[379] + ",\"checksum\":" + checksum + "}");
    }
}
