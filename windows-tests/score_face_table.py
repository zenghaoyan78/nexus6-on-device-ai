"""Score one finished and independently labelled face/table run over wired USB."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time
from uuid import UUID

sys.dont_write_bytecode = True
from collect_face_table import OUTPUT, PACKAGE, Phone
from replay_start_orientation import paired_labels

RESULTS = OUTPUT.parent / "face-table-results"


def pick_labels(explicit):
    candidates = [explicit] if explicit else sorted(OUTPUT.glob("*.json"),
                                                    key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for path in candidates:
        data = path.read_bytes()
        record = json.loads(data)
        if record.get("protocol") == "face-table-v1" and record.get("state") == "complete":
            for key in ("session", "run"):
                if str(UUID(record[key])) != record[key]:
                    raise ValueError("Invalid session or run UUID in labels")
            return record, hashlib.sha256(data).hexdigest()
    raise ValueError("No completed face-table-v1 label record was found.")


class WiredPhone(Phone):
    def _read(self, *args):
        proc = subprocess.run([self.adb, "-s", self.serial, "exec-out", *args],
                              capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.returncode:
            raise RuntimeError("USB read failed. Check the cable and phone authorization.")
        return proc.stdout

    def collect_session(self, session):
        folder = "files/trials/" + session
        summary = folder + "/summary.json"
        standby = "files/standby/" + session + ".csv"
        check = (f"if test -s {summary} && grep -q '^motion_first,stop,' {standby}; "
                 "then echo CLOSED; else echo OPEN; fi")
        deadline = time.monotonic() + 60
        while self.private(check) != "CLOSED":
            if time.monotonic() >= deadline:
                raise RuntimeError("The selected outing has no closed summary and dry-stop yet. "
                                   "End that outing on the phone, then reopen Score-Face-Table.cmd.")
            time.sleep(2)
        metadata = self._read("run-as", PACKAGE, "cat", summary)
        meta = json.loads(metadata)
        if (meta.get("session") != session or meta.get("protocol") != "natural-walk-v1"
                or meta.get("outcome") not in ("complete", "stopped_by_user")):
            raise ValueError("The handset summary does not match the completed labelled outing.")
        # Discard trailing trace columns on the handset. These four are the
        # dry event kind, mode and its two clocks used by the scorer.
        trace = self._read("run-as", PACKAGE, "cut", "-d,", "-f1-4", standby)
        if b",start_dry," not in trace or b",voice_trigger," in trace:
            raise ValueError("This is not a microphone-free dry gate trace.")
        events = folder + "/events.csv"
        return {summary: metadata, standby: trace, events: self._read("run-as", PACKAGE, "cat", events)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", type=Path, help="Completed labels JSON; defaults to newest completed collection.")
    args = parser.parse_args()
    labels, digest = pick_labels(args.labels)
    session, run = labels["session"], labels["run"]
    print("Scoring labelled outing", session, "on the USB Nexus 6.", flush=True)
    print("If it is still recording, end that outing on the phone. Waiting up to one minute.", flush=True)
    phone = WiredPhone()
    members = phone.collect_session(session)
    with tempfile.TemporaryDirectory(prefix="nexus6-face-table-") as directory:
        temp = Path(directory)
        archive_path = temp / "session.tar"
        with tarfile.open(archive_path, "w") as archive:
            for name, content in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
        with tarfile.open(archive_path) as archive:
            result = paired_labels(archive, labels, temp)
    if result["status"] != "scored":
        raise RuntimeError("Could not score this outing: " + result["status"])
    result.update(run=run, label_sha256=digest, apk_sha256=phone.apk_sha,
                  raw_session_outcome=json.loads(members["files/trials/" + session + "/summary.json"])["outcome"])
    RESULTS.mkdir(parents=True, exist_ok=True)
    output = RESULTS / (run + ".json")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=RESULTS, suffix=".tmp", delete=False) as f:
        temp_path = Path(f.name)
        json.dump(result, f, indent=2)
    try:
        temp_path.replace(output)
    finally:
        temp_path.unlink(missing_ok=True)
    print(json.dumps(result["conditions"], indent=2))
    print("\nTrigger counts on the same scored attempts (fewer table triggers is better)")
    print(f"{'Condition':26} {'Scored':>6} {'Fixed 3s':>9} {'Down 350ms':>11} {'Down at NEAR':>13}")
    for condition, report in result["conditions"].items():
        comparison = report["rule_comparison"]
        hits = comparison["hits"]
        print(f"{condition:26} {comparison['scored']:>6} {hits['fixed_3000']:>9} "
              f"{hits['stable_down_350ms']:>11} {hits['endpoint_down']:>13}")
    print("Saved aggregate results to", output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        print("Stopped:", error)
        raise SystemExit(1)
