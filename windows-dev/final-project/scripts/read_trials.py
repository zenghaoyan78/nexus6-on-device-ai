#!/usr/bin/env python3
"""Export completed lab trials without deleting the originals. Set ANDROID_SERIAL for multiple devices."""
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
from uuid import UUID

PACKAGE = "edu.rutgers.ondevice.probe"
DEST = Path(__file__).resolve().parents[2] / ".runtime/nexus6/runs/trials"


def adb(*args):
    return subprocess.run(["adb", "exec-out", "run-as", PACKAGE, *args],
                          check=True, stdout=subprocess.PIPE).stdout


def summarize_locked_raise(events):
    """Compare wake and proximity delivery on the independently recorded 15 s trial."""
    far = False
    motion = []
    locked_callbacks = 0
    output = []
    for row in csv.DictReader(io.StringIO(events.decode())):
        sensor = int(row["sensor_type"])
        delivery = int(row["callback_boottime_ns"])
        if row["interactive"] == "0":
            locked_callbacks += 1
        if sensor in (22, 25):
            motion.append((sensor, int(row["event_boottime_ns"]), delivery))
        if sensor != 8:
            continue
        near = float(row["x"]) < 5
        if near and far and row["interactive"] == "0":
            near_time = int(row["event_boottime_ns"])
            # Only callbacks already delivered by the physical near event could arm proximity in time.
            candidates = [(s, (near_time - cb) / 1e6) for s, event, cb in motion
                          if event <= cb <= near_time and near_time - event < 2_500_000_000]
            output.append({"near_ms_since_boot": round(near_time / 1e6),
                           "prior_wake_lead_ms": {str(s): round(lead) for s, lead in candidates}})
        far = not near
    return {"screen_off_callbacks": locked_callbacks, "screen_off_far_to_near": output}


def main():
    subprocess.run(["adb", "get-state"], check=True)
    trials = adb("ls", "files/trials").decode().split()
    if not trials:
        print("No trials yet.")
    for session in trials:
        if str(UUID(session)) != session:
            raise ValueError("Unexpected session directory")
        remote = "files/trials/" + session + "/"
        files = adb("ls", remote).split()
        if b"summary.json" not in files:
            print("Unfinished trial:", session)
            continue
        record = json.loads(adb("cat", remote + "summary.json"))
        if record["session"] != session:
            raise ValueError("Mismatched session receipt")
        csv = adb("cat", remote + "events.csv")
        if len(csv.splitlines()) - 1 != sum(record["event_counts"].values()):
            raise ValueError("Incomplete CSV for " + session)
        directory = DEST / session
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "events.csv").write_bytes(csv)
        (directory / "summary.json").write_text(json.dumps(record, indent=2) + "\n")
        if record.get("protocol") in ("pose-pilot-v1", "natural-walk-v1"):
            if b"review.json" in files:
                review = json.loads(adb("cat", remote + "review.json"))
                if review["session"] != session:
                    raise ValueError("Mismatched review")
                (directory / "review.json").write_text(json.dumps(review) + "\n")
            trace = session + ".csv"
            if trace.encode() in adb("ls", "files/standby").split():
                (directory / "b_trace.csv").write_bytes(adb("cat", "files/standby/" + trace))
        print(session, record["outcome"], record["label"], record["event_counts"],
              "CSV sha256", hashlib.sha256(csv).hexdigest())
        if record["label"] in ("bring_to_face", "other_motion"):
            print(json.dumps(summarize_locked_raise(csv)))


if __name__ == "__main__":
    main()
