"""Read-only USB project activity and recent voice timings. Never reads recordings."""
import datetime as dt
import json
import re
import sys
import time
import uuid

import compare_nexus_asr as phone
import team_files as team


ROOT = phone.bench.ROOT
STATUS = ROOT / ".runtime/check-voice-status.json"
ACTIVITY = r"edu[.]rutgers[.]ondevice[.]probe([.]diagnostic)?/[.A-Za-z0-9_]+"
METRIC = (r"v2 (capture first_read_ms=-?[0-9]+ audio_ms=[0-9]+ stop=[A-Z_]+ "
          r"error=(true|false)|result after_close_ms=[0-9]+)$")


def recent(log, clock, ended_ago=0):
    now = dt.datetime.strptime(clock, "%Y%m%d%H%M%S")
    rows = []
    for line in log.splitlines():
        match = re.fullmatch(r"(\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\s+"
                             r"I/Nexus6Lab\s*\(\s*(\d+)\s*\):\s+(" + METRIC + ")", line.strip())
        if not match:
            continue
        for year in (now.year, now.year - 1):
            try:
                stamp = dt.datetime.strptime(str(year) + "-" + match[1], "%Y-%m-%d %H:%M:%S.%f")
            except ValueError:
                continue
            age = (now - stamp).total_seconds()
            if ended_ago - 1 < age <= ended_ago + 900:
                _, kind, *fields = match[3].split()
                row = dict(kind=kind, age_s=max(0, round(age)), pid=int(match[2]))
                for item in fields:
                    key, value = item.split("=")
                    row[key] = int(value) if key.endswith("_ms") else (
                        value == "true" if key == "error" else value)
                rows.append(row)
                break
    return rows[-12:]


def target_window(now_ms):
    # After a timeout, look back at that particular 15-minute test instead
    # of losing the first trials as soon as the wait ends. Use elapsed time
    # to avoid assumptions about matching phone and computer wall clocks.
    path = ROOT / ".runtime/quick-voice-status.json"
    if path.exists():
        state = json.loads(path.read_bytes())
        if state.get("stage") == "failed" and state.get("detail", "").startswith("15 minutes elapsed"):
            ago = (now_ms - state["updated_epoch_ms"]) / 1000
            if 0 <= ago <= 4 * 3600:
                return ago, state["run"]
    return 0, None


def check():
    phone.transport[:] = ["-d"]
    serial = phone.adb("get-serialno", timeout=10).stdout.decode("ascii").strip()
    team.check_observer(serial)
    phone.transport[:] = ["-s", serial]
    if phone.shell("getprop", "ro.product.device") != "shamu":
        raise ValueError("Connect the project Nexus 6 over USB.")
    match = phone.shell("dumpsys activity activities | grep -E '(mResumedActivity|topResumedActivity)'"
                        f" | grep -Eo '{ACTIVITY}' | head -n 1")
    resumed = match if re.fullmatch(ACTIVITY, match) else "other"
    package = resumed.split("/")[0]
    print("Current phone screen: " + {phone.DEMO: "Standard app", phone.PACKAGE: "Diagnostic app"}.get(package, "other"))
    if resumed != "other":
        print(resumed)
    log = phone.shell("logcat -b main -d -v time -s Nexus6Lab:I '*:S' "
                      f"| grep -E '{METRIC}' | tail -n 24", timeout=15)
    clock = phone.shell("date", "+%Y%m%d%H%M%S")
    ago, run = target_window(int(1000 * time.time()))
    rows = recent(log, clock, ago)
    window = "the timed-out 15-minute trial" if run else "the last 15 minutes"
    print(f"Found {len(rows)} timing events in {window}. Both apps use the same log tag.")
    for row in rows:
        print(row)
    return dict(stage="complete", resumed=resumed, timed_out_run=run, events=rows)


if __name__ == "__main__":
    try:
        state = check()
    except Exception as err:
        print("Check failed. Verify the USB connection.", type(err).__name__)
        state = dict(stage="failed", reason=type(err).__name__)
    STATUS.parent.mkdir(exist_ok=True)
    state["updated_epoch_ms"] = int(1000 * time.time())
    pending = STATUS.with_suffix("." + uuid.uuid4().hex + ".tmp")
    pending.write_text(json.dumps(state, indent=2), encoding="utf-8")
    pending.replace(STATUS)
    sys.exit(int(state["stage"] != "complete"))
