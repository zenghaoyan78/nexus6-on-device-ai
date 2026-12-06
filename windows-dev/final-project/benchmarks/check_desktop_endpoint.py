"""Paired offline endpoint replay against actual Java code. Requires Java 17 and NumPy."""
import argparse
import json
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
import wave

import numpy as np

HERE = Path(__file__).resolve().parent
RATE = 16000


def read_clip(path):
    with wave.open(str(path), "rb") as wav:
        if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (RATE, 2, 1):
            raise ValueError("Expected 16 kHz mono PCM16")
        return np.frombuffer(wav.readframes(wav.getnframes()), "<i2").astype(float)


def office_noise(length, rng):
    # A running fan, power-line hum and broadband noise. No measured room acoustics.
    t = np.arange(length) / RATE
    fan = np.convolve(rng.normal(size=length), np.ones(11) / 11, "same")
    noise = 0.5 * np.sin(2*np.pi*60*t) + 0.25 * np.sin(2*np.pi*120*t) + fan
    return noise / np.sqrt(np.mean(noise**2))


def render(values):
    peak = max(1, np.abs(values).max())
    return np.rint(values * min(1, 31000 / peak)).astype("<i2").tobytes()


def measure(clips):
    pcm_inputs, references = [], []
    for path in sorted(clips.glob("*.wav")):
        samples = read_clip(path)
        # Active reference extent is an energy proxy, not a human word timestamp.
        full_frames = samples[:len(samples)//320*320].reshape(-1, 320)
        levels = np.sqrt((full_frames**2).mean(axis=1))
        active = np.flatnonzero(levels > max(65, levels.max() * 0.03))
        if not len(active):
            raise ValueError("Expected speech in " + path.name)
        speech = samples[320*active[0]:320*(active[-1]+1)]
        energy = np.sqrt((speech**2).mean())
        for lead_ms in (0, 350):
            buffer = np.pad(speech, (lead_ms * 16, RATE * 2))
            rng = np.random.default_rng(137 + len(buffer))
            fan = office_noise(len(buffer), rng)
            for condition, relative in (("clean", 0), ("10dB", 10**(-10/20)), ("5dB", 10**(-5/20))):
                pcm_inputs.append(render(buffer + fan * energy * relative))
                references.append((condition, lead_ms + len(speech)/16))
    if not pcm_inputs:
        raise ValueError("No WAV clips in the input directory")
    count_phrases = len(pcm_inputs)
    for level in (0, 400, 2000):
        pcm_inputs.append(render(office_noise(4 * RATE, np.random.default_rng(81)) * level))
        references.append(("noise-only", None))
    with TemporaryDirectory() as temp:
        out = Path(temp)
        src = HERE.parent / "android/src/edu/rutgers/ondevice/probe/SpeechWindow.java"
        subprocess.run(["javac", "--release", "8", "-d", out, src, HERE/"DesktopEndpointCheck.java"], check=True)
        paths = []
        for i, buf in enumerate(pcm_inputs):
            path = out / (str(i)+".pcm")
            path.write_bytes(buf)
            paths.append(str(path))
        command = ["java", "-cp", out, "edu.rutgers.ondevice.probe.DesktopEndpointCheck"]
        rows = subprocess.run(command, input="\n".join(paths)+"\n", capture_output=True,
                              text=True, encoding="utf-8", check=True).stdout.splitlines()
    if len(rows) != len(references):
        raise RuntimeError("Missing endpoint results")
    summary = []
    for name, offset in (("phone baseline", 0), ("Windows speech capture", 3)):
        for condition in ("clean", "10dB", "5dB", "noise-only"):
            delays, outcomes = [], []
            false_start = early_stop = missing_start = 0
            for row, (actual, end_ms) in zip(rows, references):
                if actual != condition:
                    continue
                start, stop, status = row.split(",")[offset:offset+3]
                start, stop = int(start), int(stop)
                outcomes.append(status)
                if end_ms is None:
                    false_start += start >= 0
                else:
                    missing_start += start < 0
                    if status == "END":
                        delays.append(stop-end_ms)
                        early_stop += stop < end_ms
            summary.append(dict(mode=name, condition=condition, n=len(outcomes),
                                endpoint_ends=outcomes.count("END"), missed_starts=missing_start,
                                stops_before_reference_end=early_stop, noise_only_starts=false_start,
                                median_ms_after_reference_end=median(delays) if delays else None))
    return dict(speech_replays=count_phrases, noise_only_replays=3, rows=summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", type=Path, help="Directory of short English 16 kHz mono PCM WAVs.")
    args = parser.parse_args()
    print(json.dumps(measure(args.clips), indent=2))
