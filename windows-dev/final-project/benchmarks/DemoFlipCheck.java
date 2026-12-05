package edu.rutgers.ondevice.probe;

import java.io.BufferedReader;
import java.io.InputStreamReader;

/** Synthetic acceleration in m/s² at 20 Hz; exercise the exact Android demo rule on a JVM. */
public class DemoFlipCheck {
    private static final long MS = 1_000_000L;

    private static void expect(boolean value, String name) {
        if (!value) throw new AssertionError(name);
    }

    private static boolean down(DemoFlip flip, int timeMs) {
        return flip.sample(timeMs * MS, 0f, 0f, -9.81f);
    }

    /** One CSV stream of id,sensor_ns,x,y,z sorted by segment, then timestamp. */
    private static void replay() throws Exception {
        BufferedReader input = new BufferedReader(new InputStreamReader(System.in));
        String id = null, line;
        boolean matched = false;
        DemoFlip flip = null;
        while ((line = input.readLine()) != null) {
            String[] row = line.split(",");
            if (!row[0].equals(id)) {
                if (id != null) System.out.println(id + "," + matched);
                id = row[0];
                flip = new DemoFlip();
                matched = false;
            }
            matched |= flip.sample(Long.parseLong(row[1]), Float.parseFloat(row[2]),
                    Float.parseFloat(row[3]), Float.parseFloat(row[4]));
        }
        if (id != null) System.out.println(id + "," + matched);
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 1 && args[0].equals("--replay")) {
            replay();
            return;
        }
        DemoFlip flip = new DemoFlip();
        for (int t = 0; t <= 600; t += 50)
            expect(!down(flip, t), "already face-down");
        flip.sample(650 * MS, 0, 9.81f, 0);
        for (int t = 700; t < 1050; t += 50)
            expect(!down(flip, t), "short movement");
        expect(down(flip, 1050), "stable face-down");
        DemoFlip interrupted = new DemoFlip();
        interrupted.sample(0, 0, 0, 9.81f);
        down(interrupted, 50);
        down(interrupted, 100);
        expect(!down(interrupted, 500), "missing samples");
        expect(!interrupted.sample(550 * MS, 0, 0, -20), "impact");
        for (int t = 600; t < 950; t += 50)
            expect(!down(interrupted, t), "reset after impact");
        expect(down(interrupted, 950), "stable again");
        System.out.println("PASS: held pose, short tilt, stable inversion, sample gap, impact recovery");
    }
}
