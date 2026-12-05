"""Label six independent movements during one already-running sensor-only DailyWalk trial."""

import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET


import team_files as team

PACKAGE = team.PACKAGE
OUTPUT = Path(__file__).resolve().parents[1] / ".runtime" / "face-table"
FACE, TABLE = "raise_to_face", "place_face_down_on_table"
TRACE_EVENTS = "start_dry|armed|tilt_on|pickup_on|dry_gate|stop|voice_trigger|call_suppressed"


def order(hand, session):
    face_first = hand == "left" or hand == "unspecified" and uuid.UUID(session).int % 2 == 0
    return [(pair + 1, condition) for pair in range(3)
            for condition in ((FACE, TABLE) if face_first != bool(pair % 2) else (TABLE, FACE))]


def score(rows, cue, end):
    if any(event == "call_suppressed" and cue[0] <= delivered <= end[1] for event, _, delivered in rows):
        return "suppressed"
    hits = candidate_edges(rows, cue, end)
    if any(cue[1] <= sensed <= delivered < end[0] for sensed, delivered in hits):
        return "hit"
    return "boundary_uncertain" if hits else "no_hit"


def candidate_edges(rows, cue, end):
    return [(sensed, delivered) for event, sensed, delivered in rows if event == "dry_gate"
            and min(sensed, delivered) <= end[1] and max(sensed, delivered) >= cue[0]]


def adb_command(*args):
    proc = subprocess.run(list(args), capture_output=True, encoding="utf-8", errors="replace",
                          timeout=90 if "pull" in args else 15, creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode:
        raise RuntimeError("USB read failed. Check authorization and the running DailyWalk trial.")
    return proc.stdout.strip()


class Phone:
    def __init__(self):
        self.adb = shutil.which("adb")
        if not self.adb:
            raise RuntimeError("ADB is missing from the Windows PATH.")
        self.serial = adb_command(self.adb, "-d", "get-serialno")
        team.check_observer(self.serial)
        if self.shell("getprop", "ro.product.device") != "shamu":
            raise RuntimeError("The USB device is not the Nexus 6.")
        apk = self.shell("pm", "path", PACKAGE)
        if not re.fullmatch(r"package:/[^\s]+/base\.apk", apk):
            raise RuntimeError("Unexpected installed package.")
        try:
            digest = self.shell("sha256sum", apk[8:]).split()[0].lower()
        except (RuntimeError, IndexError):
            with tempfile.TemporaryDirectory(prefix="nexus6-certificate-check-") as temp:
                local = Path(temp) / "base.apk"
                adb_command(self.adb, "-s", self.serial, "pull", apk[8:], str(local))
                digest = hashlib.sha256(local.read_bytes()).hexdigest()
        self.apk_sha = hashlib.sha256(team.default_apk().read_bytes()).hexdigest()
        team.check_build(team.default_apk(), self.apk_sha)
        if digest != self.apk_sha:
            raise RuntimeError("The installed app differs from the verified diagnostic APK.")

    def shell(self, *args):
        return adb_command(self.adb, "-s", self.serial, "shell", shlex.join(args))

    def private(self, script):
        return self.shell("run-as", PACKAGE, "sh", "-c", script)

    def clock(self):
        # Linux /proc/uptime includes suspend; its first column is truncated to 10 ms.
        stamp = self.shell("cat", "/proc/uptime").split()[0]
        whole, fraction = stamp.split(".")
        return int(whole) * 1000 + int(fraction.ljust(3, "0")[:3])

    def session(self, optional=False):
        value = self.private("""if test -f shared_prefs/walk.xml; then grep -E 'name="(pending|role)"' shared_prefs/walk.xml || :; fi""")
        settings = {e.get("name"): e.text for e in ET.fromstring("<map>" + value + "</map>")}
        session = settings.get("pending") or ""
        if optional and not session:
            return None
        if not re.fullmatch(r"[0-9a-f-]{36}", session) or str(uuid.UUID(session)) != session:
            raise RuntimeError("No pending DailyWalk UUID. Start a new dedicated outing on the phone first.")
        role = settings.get("role")
        if role not in ("development", "evaluation"):
            raise RuntimeError("DailyWalk did not provide a recognized native study role.")
        return session, role

    def check(self, session, native_role, minimum_remaining_ms=0, after=None):
        if self.session() != (session, native_role):
            raise RuntimeError("The active DailyWalk session or its native study role changed.")
        trial = "files/trials/" + session
        trace = "files/standby/" + session + ".csv"
        deadline = time.monotonic() + 2.5
        while True:
            heartbeat = self.private(f"test ! -f {trial}/summary.json && "
                                     f"tail -n 1 {trial}/events.csv | cut -d, -f3")
            if heartbeat.isdigit() and (after is None or int(heartbeat) // 1000000 >= after):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("No live sensor callback covering this window; the trial may have finished.")
            time.sleep(0.3)
        # The app flushes its stream once a second. Only the callback timestamp leaves the phone.
        rows = self.private(f"grep -E '^motion_first,({TRACE_EVENTS}),' {trace} | cut -d, -f2-4")
        rows = [(event, int(sensor) // 1000000, int(delivery) // 1000000)
                for line in rows.splitlines() for event, sensor, delivery in [line.split(",")]]
        markers = {e for e, _, _ in rows}
        now = self.clock()
        fresh = -10 <= now - int(heartbeat) // 1000000 <= 3000
        if not fresh or not {"start_dry", "armed"} <= markers or not markers & {"tilt_on", "pickup_on"}:
            raise RuntimeError("Fresh sensor recording and armed dry B coverage could not be verified.")
        if markers & {"stop", "voice_trigger"}:
            raise RuntimeError("This session's dry gate is no longer active.")
        # The dry service starts after SensorCapture. Keep a safety margin before ten minutes.
        earliest = min(t for _, _, t in rows)
        if now - earliest + minimum_remaining_ms >= 590000:
            raise RuntimeError("The ten-minute outing is ending. Start a fresh controlled session.")
        return rows


def cue(phone, frequency):
    import winsound
    before = phone.clock()
    winsound.Beep(frequency, 100)
    after = phone.clock() + 10
    if after < before or after - before > 750:
        raise RuntimeError("USB clock bracket was too wide for a reliable cue.")
    return [before, after]


def save(path, record):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def collect():
    print("Start a new sensor-only walk trial for these six actions. Finish any USB demo first.")
    print("Do not tap Mark a raise. Start each action seated, holding the phone the same way.")
    print("At the high tone, raise the phone to your cheek silently or lay it face down on the table.")
    print("Wait for the low tone before resetting. At the end, tap End walk, then Save as uncertain.")
    phone = Phone()
    previous = phone.session(optional=True)
    if previous:
        print("An earlier trial is open or awaiting review. Finish and review it first.")
    print("In Nexus 6 Lab Diagnostic, tap Walk trial. Select the participant code. Tap Start walk.")
    if input("Press Enter once the new walk has started. Q exits. ").strip().lower() == "q":
        return
    session, native_role = phone.session()
    if previous and previous[0] == session:
        raise RuntimeError("That outing was already pending when this helper opened. Start a new dedicated outing.")
    phone.check(session, native_role, 60000)
    if native_role == "evaluation":
        print("Evaluation session. Score fixed rules only. Do not use this session for tuning.")
    hand = input("Use the same hand throughout. Left [L], right [R], or unspecified [Enter]: ").strip().lower()
    if hand not in ("l", "r", ""):
        raise ValueError("Please choose L, R, or Enter.")
    hand = {"l": "left", "r": "right", "": "unspecified"}[hand]
    plan = order(hand, session)
    run_id = str(uuid.uuid4())
    path = OUTPUT / (session + "-" + run_id + ".json")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    record = dict(protocol="face-table-v1", session=session, run=run_id, hand=hand, role=native_role,
                  native_role=native_role, purpose="controlled_face_table",
                  clock="phone_boottime_ms", plan=plan, attempts=[], state="in_progress")
    save(path, record)
    print("Labels:", path)
    try:
        for index, (pair, condition) in enumerate(plan, 1):
            while True:
                prompt = "Raise to cheek" if condition == FACE else "Lay face down on the table"
                print(f"\n{index}/6 · Pair {pair} · {prompt}")
                answer = input("Press Enter when ready. Q exits. ").strip().lower()
                if answer == "q":
                    return
                if answer:
                    continue
                phone.check(session, native_role, 12000)
                attempt = dict(pair=pair, condition=condition, review="unreviewed", coverage_verified=False)
                record["attempts"].append(attempt)
                save(path, record)
                print("Get ready. Three seconds...", flush=True)
                time.sleep(3)
                attempt["cue_boottime_ms"] = cue(phone, 950)
                time.sleep(5)
                attempt["end_boottime_ms"] = cue(phone, 500)
                start, end = attempt["cue_boottime_ms"], attempt["end_boottime_ms"]
                if not 4900 <= end[0] - start[1] <= 6500:
                    raise RuntimeError("The timed window was interrupted; this attempt remains unscored.")
                save(path, record)
                rows = phone.check(session, native_role, after=end[1])
                attempt["coverage_verified"] = True
                # Do not display gate outcomes until every independent user review is complete.
                while True:
                    review = input("Action as instructed? A to accept, R to discard and repeat, Q to discard and quit: ").strip().lower()
                    if review in ("a", "r", "q"):
                        break
                attempt["review"] = {"a": "accepted", "r": "redraw", "q": "aborted"}[review]
                if review == "a":
                    attempt["dry_gate"] = score(rows, attempt["cue_boottime_ms"], attempt["end_boottime_ms"])
                    attempt["dry_gate_edges"] = [
                        dict(sensor_boottime_ms=s, delivery_boottime_ms=d)
                        for s, d in candidate_edges(rows, start, end)]
                save(path, record)
                if review == "q":
                    return
                if review == "a":
                    break
        record["state"] = "complete"
        for condition in (FACE, TABLE):
            results = [a["dry_gate"] for a in record["attempts"] if a["condition"] == condition and a["review"] == "accepted"]
            scored = [r for r in results if r in ("hit", "no_hit")]
            print(f"{condition}: {scored.count('hit')}/{len(scored)} would-open; unscored {len(results)-len(scored)}")
    finally:
        if record["state"] == "in_progress":
            record["state"] = "incomplete"
        save(path, record)
        print("Tap End walk, then Save as uncertain.")


if __name__ == "__main__":
    try:
        collect()
    except (RuntimeError, OSError, ValueError, EOFError, KeyboardInterrupt, subprocess.TimeoutExpired) as error:
        print("Stopped:", str(error) or "cancelled")
        raise SystemExit(1)
