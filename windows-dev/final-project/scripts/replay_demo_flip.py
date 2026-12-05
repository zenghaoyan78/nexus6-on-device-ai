#!/usr/bin/env python3
"""Run the production flip detector on the first 3 s after each reviewed, detected raise."""
import argparse
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

PROJECT = Path(__file__).resolve().parents[1]
PACKAGE = "edu.rutgers.ondevice.probe"


def stream_segments(archive):
    rows = []
    for item in archive:
        if not item.name.startswith("files/trials/") or not item.name.endswith("/summary.json"):
            continue
        meta = json.load(archive.extractfile(item))
        if meta.get("protocol") != "natural-walk-v1" or meta.get("outcome") != "complete":
            continue
        stem = item.name.rsplit("/", 1)[0]
        try:
            review = json.load(archive.extractfile(stem + "/review.json"))
        except KeyError:
            continue
        if review.get("decision") != "confirmed_segments":
            continue
        session = meta["session"]
        with io.TextIOWrapper(archive.extractfile("files/standby/" + session + ".csv")) as source:
            gates = [g for g in csv.DictReader(source) if g["event"] == "attempt_hit"]
        with io.TextIOWrapper(archive.extractfile(stem + "/events.csv")) as source:
            accel = [e for e in csv.DictReader(source) if e["sensor_type"] == "1"]
        for index, mark in enumerate(meta["walk_attempts"], 1):
            if mark["cancelled"]:
                continue
            start = meta["start_boottime_ns"] + mark["action_ms"] * 1000000
            end = meta["start_boottime_ns"] + mark["until_ms"] * 1000000
            match = next((g for g in gates if start <= int(g["sensor_boottime_ns"]) < end), None)
            if match is None:
                continue
            gate_time = int(match["delivery_boottime_ns"])
            for event in accel:
                if gate_time <= int(event["event_boottime_ns"]) < gate_time + 3000000000:
                    rows.append(",".join([f"{session}/{index}", event["event_boottime_ns"],
                                          event["x"], event["y"], event["z"]]))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    with tarfile.open(args.archive) as archive:
        rows = stream_segments(archive)
    with tempfile.TemporaryDirectory() as classes:
        rule = PROJECT / "android/src" / PACKAGE.replace(".", "/") / "DemoFlip.java"
        subprocess.run(["javac", "--release", "8", "-d", classes, rule,
                        PROJECT / "benchmarks/DemoFlipCheck.java"], check=True)
        command = ["java", "-cp", classes, PACKAGE + ".DemoFlipCheck"]
        subprocess.run(command, check=True, stdout=sys.stderr)
        result = subprocess.run(command + ["--replay"], input="\n".join(rows), capture_output=True,
                                text=True, check=True).stdout.splitlines()
    if not result:
        raise SystemExit("No reviewed detected raises with acceleration data.")
    print(json.dumps(dict(segments=len(result), sample_count=len(rows),
                          candidate_flips=sum(r.endswith(",true") for r in result),
                          intervals=result), indent=2))


if __name__ == "__main__":
    main()
