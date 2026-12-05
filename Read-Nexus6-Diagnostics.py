"""Read sanitized Nexus6Lab diagnostics for failed turns from the active observer."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
STATUS = ROOT / ".runtime/Nexus6-USB-status.json"
REPORT = ROOT / ".runtime/Nexus6-USB-diagnostics.json"
LINE = re.compile(r"^\s*(\d+)\.(\d+)\s+\d+\s+\d+\s+[VDIWEF]\s+(Nexus6Lab|Nexus6Standby)\s*:\s*(.*)$")
CAPTURE = re.compile(r"v2 capture first_read_ms=(-?\d+) audio_ms=(\d+) stop=(\S+) error=(true|false)")
RESULT = re.compile(r"v2 result after_close_ms=(-?\d+)")
PROXIMITY = re.compile(r"motion_first,(near|far),(\d+),(\d+),[01]")
STOPS = {"QUIET", "FAR", "END", "LIMIT", "START", "NONE"}


def summarize(lines, start, end, *, proximity_start=None):
    records = []
    for line in lines:
        row = LINE.match(line)
        if not row:
            continue
        instant = int(row[1]) * 1000 + int(row[2][:3].ljust(3, "0"))
        message = row[4].strip()
        if row[3] == "Nexus6Standby":
            reading = PROXIMITY.fullmatch(message)
            lower = start if proximity_start is None else proximity_start
            if reading and lower <= instant <= end:
                records.append(dict(log_ms=instant, kind="proximity", state=reading[1].upper(),
                                    sensor_boottime_ns=int(reading[2]), delivery_boottime_ns=int(reading[3])))
            continue
        if not start <= instant <= end:
            continue
        capture = CAPTURE.fullmatch(message)
        result = RESULT.fullmatch(message)
        if capture:
            reason = capture[3] if capture[3] in STOPS else "other"
            records.append(dict(log_ms=instant, kind="capture", first_read_ms=int(capture[1]),
                                audio_ms=int(capture[2]), stop=reason, capture_error=capture[4] == "true"))
        elif result:
            records.append(dict(log_ms=instant, kind="asr_result", after_close_ms=int(result[1])))
    return records


def read_device(adb, serial, *args):
    process = subprocess.run([adb, "-s", serial, *args], capture_output=True, timeout=25,
                             encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    if process.returncode:
        raise RuntimeError("Device query failed. Check that the same Nexus 6 is connected and authorized.")
    return process.stdout


def diagnose(out):
    if not STATUS.is_file():
        raise ValueError("Run Start-Nexus6-USB.cmd before reading its diagnostics.")
    status = json.loads(STATUS.read_text(encoding="utf-8"))
    out["session_id"] = status["session_id"]
    if status.get("device_product") != "shamu" or not status.get("usb_serial_sha256"):
        raise ValueError("The observer has not verified the Nexus 6 yet.")
    adb = shutil.which("adb")
    if not adb:
        raise RuntimeError("Install Android Platform Tools and put adb on PATH.")
    serial = subprocess.check_output([adb, "-d", "get-serialno"], text=True, timeout=15).strip()
    import hashlib
    if hashlib.sha256(serial.encode("ascii")).hexdigest() != status["usb_serial_sha256"]:
        raise RuntimeError("The USB phone does not match the last verified session.")
    if read_device(adb, serial, "shell", "getprop", "ro.product.device").strip() != "shamu":
        raise RuntimeError("The Nexus 6 from this session is unavailable.")
    events = status.get("events", [])
    failed = [e for e in events if e["kind"] == "error"]
    out["turns"] = []
    for error in failed:
        uid, end_ms = error["utterance_id"], error["at_ms"]
        starts = [e["at_ms"] for e in events if e["utterance_id"] == uid and e["kind"] == "listening"]
        if not starts:
            out["turns"].append(dict(utterance_id=uid, error_ms=end_ms, finding="no_listening_event"))
            continue
        listen_ms = min(starts)
        other = [e["at_ms"] for e in events if e["utterance_id"] != uid]
        lower = max([listen_ms - 250] + [t + 1 for t in other if t < listen_ms])
        proximity_start = max([listen_ms - 2000] + [t + 1 for t in other if t < listen_ms])
        upper = min([end_ms + 250] + [t - 1 for t in other if t > end_ms])
        since = f"{proximity_start // 1000}.{proximity_start % 1000:03d}"
        def app_log(start):
            return read_device(adb, serial, "logcat", "-b", "main", "-v", "epoch", "-d", "-T", start,
                               "Nexus6Lab:I", "Nexus6Standby:I", "*:S")

        try:
            log = app_log(since)
        except RuntimeError:
            # Older logcat builds accept a local calendar start time only.
            offset = read_device(adb, serial, "shell", "date", "+%z").strip()
            if not re.fullmatch(r"[+-]\d{4}", offset):
                raise
            minutes = int(offset[1:3]) * 60 + int(offset[3:])
            local = timezone(timedelta(minutes=minutes if offset[0] == "+" else -minutes))
            since = datetime.fromtimestamp(proximity_start / 1000, local).strftime("%m-%d %H:%M:%S.%f")[:-3]
            log = app_log(since)
        rows = summarize(log.splitlines(), lower, upper, proximity_start=proximity_start)
        capture = [r for r in rows if r["kind"] == "capture"]
        finding = "no_matching_capture_line"
        if len(capture) == 1:
            row = capture[0]
            finding = ("capture_exception" if row["capture_error"] else
                       "quiet_no_speech" if row["stop"] == "QUIET" else "capture_completed")
        elif len(capture) > 1:
            finding = "ambiguous_multiple_capture_lines"
        out["turns"].append(dict(utterance_id=uid, listening_ms=listen_ms, error_ms=end_ms,
                                 finding=finding, app_log_records=rows))
    if json.loads(STATUS.read_text(encoding="utf-8"))["session_id"] != out["session_id"]:
        raise RuntimeError("The observer started another session. Rerun diagnostics for the new session.")


if __name__ == "__main__":
    report = {}
    try:
        diagnose(report)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        report["error"] = str(error)
    REPORT.parent.mkdir(exist_ok=True)
    temp = REPORT.with_suffix(".tmp")
    temp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    temp.replace(REPORT)
    print("Project diagnostics written to", REPORT)
    if "error" in report:
        print(report["error"], file=sys.stderr)
        sys.exit(1)
