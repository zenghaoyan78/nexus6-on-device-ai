#!/usr/bin/env python3
"""Export causal 50 Hz feature sequences and one intended-action label per reviewed trial."""
import argparse
import csv
import json
from contextlib import ExitStack
from pathlib import Path
import tempfile

from read_trials import DEST

COLUMNS = ("session", "t_ms", "ax", "ay", "az", "gx", "gy", "gz", "accel_age_ms",
           "gyro_age_ms", "proximity_cm", "light_lux")
CONDITIONS = ("posture", "participant_motion", "phone_hand")
LABELS = ("session", "participant", "task", "step", "intent_face", "valid_six_axis_frames", "frames", *CONDITIONS)


def reported_conditions():
    by_trial = {}
    runs = Path(__file__).resolve().parents[1] / "runs"
    for path in sorted(runs.glob("pose-pilot-*.json")):
        receipt = json.loads(path.read_text())
        for trial in receipt["trials"]:
            key = receipt["participant"], trial["session"]
            context = tuple(receipt["context"].get(field, "") for field in CONDITIONS)
            if key in by_trial and by_trial[key] != context:
                raise ValueError(f"Conflicting trial conditions for {key}")
            by_trial[key] = context
    return by_trial


def sequence(directory, meta):
    with (directory / "events.csv").open() as f:
        events = list(csv.DictReader(f))
    events.sort(key=lambda e: int(e["callback_boottime_ns"]))
    start = meta["start_boottime_ns"]
    end = min(meta["end_boottime_ns"], start + meta.get("duration_limit_ms", 15000) * 1_000_000)
    latest = {}
    cursor = 0
    for now in range(start, end, 20_000_000):
        while cursor < len(events) and int(events[cursor]["callback_boottime_ns"]) <= now:
            e = events[cursor]
            cursor += 1
            sensor, time = int(e["sensor_type"]), int(e["event_boottime_ns"])
            if sensor in (1, 4, 5, 8) and time <= now:
                if sensor not in latest or time >= latest[sensor][0]:
                    latest[sensor] = (time, e)
        axes, ages = [], []
        for sensor in (1, 4):
            if sensor in latest and now - latest[sensor][0] <= 100_000_000:
                timestamp, reading = latest[sensor]
                axes.extend(reading[col] for col in ("x", "y", "z"))
                ages.append(round((now - timestamp) / 1e6, 2))
            else:
                axes.extend(("", "", ""))
                ages.append("")
        extra = [latest[s][1]["x"] if s in latest else "" for s in (8, 5)]
        yield [meta["session"], (now - start) // 1_000_000, *axes, *ages, *extra]


def export(source, dest, holdout):
    dest.mkdir(parents=True, exist_ok=True)
    counts = {"train": 0, "holdout": 0}
    context = reported_conditions()
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        with ExitStack() as files:
            writers = {}
            for split in counts:
                for kind, header in (("X", COLUMNS), ("y", LABELS)):
                    path = Path(temp) / f"{kind}_{split}.csv"
                    writer = csv.writer(files.enter_context(path.open("w", newline="")))
                    writer.writerow(header)
                    writers[kind, split] = writer
            for path in sorted(source.glob("*/review.json")):
                directory = path.parent
                review = json.loads(path.read_text())
                if review["decision"] != "confirmed":
                    continue
                meta = json.loads((directory / "summary.json").read_text())
                if review["session"] != directory.name or meta["session"] != directory.name:
                    raise ValueError(f"Mismatched session in {directory}")
                if meta.get("protocol") != "pose-pilot-v1" or meta["outcome"] != "complete":
                    continue
                split = "holdout" if meta["participant"] == holdout else "train"
                total = valid = 0
                for row in sequence(directory, meta):
                    writers["X", split].writerow(row)
                    total += 1
                    valid += int(all(v != "" for v in row[2:8]))
                writers["y", split].writerow([directory.name, meta["participant"], meta["task"],
                                              meta["step"], int(meta["label"] == "bring_to_face"),
                                              valid, total, *context.get((meta["participant"], directory.name),
                                                                         ("", "", ""))])
                counts[split] += 1
                print(split, meta["participant"], meta["task"], f"{valid}/{total} usable frames")
        for path in Path(temp).glob("*.csv"):
            path.replace(dest / path.name)
    print(f"Confirmed trials: {counts}. Output: {dest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEST)
    parser.add_argument("--output", type=Path, default=DEST.parent / "pose_dataset")
    parser.add_argument("--holdout", choices=("P01", "P02", "P03", "P04"),
                        help="Reserve all trials of this person for evaluation")
    args = parser.parse_args()
    export(args.source, args.output, args.holdout)
