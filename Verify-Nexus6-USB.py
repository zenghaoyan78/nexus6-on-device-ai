"""Run the two-gesture Nexus 6 acceptance session from the user's Windows desktop."""

import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener
import uuid
import webbrowser


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "windows-tests"))
import team_files as team

STATUS = team.OBSERVER
KIT = ROOT / "windows-dev/final-project/demo"
PACKAGE = team.PACKAGE
LOCAL = build_opener(ProxyHandler({}))
HIDDEN = subprocess.CREATE_NO_WINDOW
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def run(args, timeout=20, check=True):
    process = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace",
                             creationflags=HIDDEN, timeout=timeout)
    if check and process.returncode:
        raise RuntimeError((process.stderr or process.stdout or "Command failed").strip()[:400])
    return process


def publish(record):
    STATUS.parent.mkdir(exist_ok=True)
    temporary = STATUS.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    for attempt in range(6):
        try:
            temporary.replace(STATUS)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.1)


def apk_hash(path):
    with open(path, "rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        return digest.hexdigest()


def installed_hash(phone, temp):
    matches = phone("shell", "pm", "list", "packages", PACKAGE).stdout.strip().splitlines()
    if "package:" + PACKAGE not in matches:
        if any(line and not line.startswith("package:") for line in matches):
            raise RuntimeError("Android package manager did not return a valid package list.")
        return None
    paths = phone("shell", "pm", "path", PACKAGE).stdout.splitlines()
    base = [p[8:] for p in paths if p.startswith("package:/") and p.endswith("/base.apk")]
    if len(paths) != 1 or len(base) != 1:
        raise RuntimeError("Unrecognized installed APK layout. Check the installed build.")
    local = Path(temp) / "base.apk"
    phone("pull", base[0], str(local), timeout=90)
    return apk_hash(local)


def phone_baseline(phone):
    folder = "files/demo/events"
    listing = phone("shell", "run-as", PACKAGE, "ls", "-1", folder, check=False)
    if listing.returncode and "No such file or directory" not in listing.stdout + listing.stderr:
        raise RuntimeError("Could not read the app's demo event directory.")
    return {n[:-5] for n in listing.stdout.splitlines() if n.endswith(".json") and UUID.fullmatch(n[:-5])}


def snapshot(port):
    with LOCAL.open(f"http://127.0.0.1:{port}/api/state", timeout=1.2) as response:
        state = json.load(response)
    if state.get("mode") != "usb-diagnostic" or not isinstance(state.get("events"), list):
        raise ValueError("This dashboard is not in USB mode.")
    return state


def existing_dashboard():
    query = ("Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%.exe'\" "
             "| Where-Object { $_.CommandLine -match 'host\\.py' } "
             "| Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    output = run(["powershell.exe", "-NoProfile", "-Command", query], check=False).stdout.strip()
    if not output:
        return None
    processes = json.loads(output)
    if isinstance(processes, dict):
        processes = [processes]
    listeners = run(["netstat.exe", "-ano", "-p", "tcp"]).stdout.splitlines()
    for process in processes:
        command = process.get("CommandLine") or ""
        if "--replay" in command or "--diagnostic" not in command or str(KIT / "host.py").lower() not in command.lower():
            continue
        for line in listeners:
            fields = line.split()
            if (len(fields) != 5 or fields[0] != "TCP" or fields[2] != "0.0.0.0:0"
                    or fields[-1] != str(process["ProcessId"]) or not fields[1].startswith("127.0.0.1:")):
                continue
            port = int(fields[1].rsplit(":", 1)[1])
            try:
                state = snapshot(port)
            except (OSError, URLError, ValueError):
                continue
            if "--model-endpoint" in command:
                raise RuntimeError("A USB dashboard with a model endpoint is running. Close it and rerun for local template testing.")
            if state["connection"] == "connected":
                match = re.search(r'--state-dir(?:=|\s+)(?:"([^"]+)"|(\S+))', command)
                directory = Path(match.group(1) or match.group(2)) if match else Path.home() / ".nexus6-demo"
                database = str(directory / "diagnostic.sqlite3") if directory.is_absolute() else None
                return port, database
    return None


def dashboard(adb):
    existing = existing_dashboard()
    if existing:
        return existing
    directory = Path(os.environ["LOCALAPPDATA"]) / "Nexus6-Team"
    directory.mkdir(parents=True, exist_ok=True)
    log = directory / "dashboard-startup.log"
    with log.open("w", encoding="utf-8") as output:
        server = subprocess.Popen([sys.executable, "-B", str(KIT / "host.py"), "--diagnostic", "--port", "0",
                                   "--adb", adb, "--state-dir", str(directory)], cwd=KIT,
                                  stdout=output, stderr=output, creationflags=HIDDEN)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        match = re.search(r"usb-diagnostic dashboard: http://127\.0\.0\.1:(\d+)/", log.read_text(errors="replace"))
        if match:
            return int(match[1]), str(directory / "diagnostic.sqlite3")
        if server.poll() is not None:
            break
        time.sleep(0.2)
    raise RuntimeError(f"USB dashboard did not start. See {log}.")


def monitor(phone, port, initial, historical_ids, record):
    historical_turns = {i["utterance_id"] for i in initial["events"]}
    recent_deadlines = {}
    timings = {}
    last = None
    while True:
        try:
            state = snapshot(port)
        except (OSError, URLError, ValueError):
            raise RuntimeError("Dashboard connection lost. Reopen the launcher to begin a new session.")
        historical_turns.update(e["utterance_id"] for e in state["events"] if e["event_id"] in historical_ids)
        events = []
        for event in state["events"]:
            if event["utterance_id"] in historical_turns:
                continue
            summary = {k: event[k] for k in ("utterance_id", "event_id", "kind", "at_ms")}
            if event["kind"] == "transcript":
                transcript = event.get("text", "")
                summary["transcript_utf8_bytes"] = len(transcript.encode("utf-8"))
                summary["matches_test_phrase"] = re.findall(r"[a-z]+", transcript.lower()) == (
                    "email alex that i will be ten minutes late".split())
            events.append(summary)
        new_ids = {e["utterance_id"] for e in events}
        cards = [{k: c.get(k) for k in ("utterance_id", "type", "status", "source")}
                 for c in state["cards"] if c["utterance_id"] in new_ids]
        for card in cards:
            uid = card["utterance_id"]
            if not UUID.fullmatch(uid) or card["status"] != "delivered" or uid in timings:
                continue
            if time.monotonic() < recent_deadlines.get(uid, 0):
                continue
            recent_deadlines[uid] = time.monotonic() + 5
            receipt = phone("shell", "run-as", PACKAGE, "cat", f"files/demo/results/{uid}.json", check=False)
            if receipt.returncode == 0:
                value = json.loads(receipt.stdout)
                if value.get("utterance_id") == uid:
                    timings[uid] = value.get("capture_to_notification_ms")
        current = (state["connection"], events, cards, dict(timings))
        if current != last:
            record.update(stage="observing", connection=current[0], events=events, cards=cards,
                          phone_receipt_ms=dict(timings), updated_epoch_ms=int(time.time() * 1000))
            publish(record)
            last = current
        time.sleep(1)


def main(record):
    if sys.version_info < (3, 9):
        raise RuntimeError("Python 3.9 or later is required.")
    apk = team.default_apk()
    if not (KIT / "host.py").is_file() or not apk.is_file():
        raise RuntimeError("Missing team assets. Place the diagnostic APK and checksum next to the README.")
    expected_sha = apk_hash(apk)
    team.check_build(apk, expected_sha)
    adb = shutil.which("adb")
    if not adb:
        raise RuntimeError("ADB is unavailable in this Windows user's PATH.")
    print("Checking the USB phone. If Android asks, allow USB debugging on this laptop.", flush=True)
    deadline = time.monotonic() + 90
    while True:
        state = run([adb, "-d", "get-state"], check=False)
        if state.returncode == 0 and state.stdout.strip() == "device":
            break
        detail = (state.stderr + state.stdout).strip()
        if "unauthorized" not in detail.lower() or time.monotonic() >= deadline:
            raise RuntimeError(detail[:400] or "The USB phone is not authorized and online.")
        if record["stage"] != "awaiting_authorization":
            record["stage"] = "awaiting_authorization"
            publish(record)
            print("Unlock the Nexus 6 and tap Allow on the USB debugging dialog. Waiting 90 seconds.", flush=True)
        time.sleep(2)
    serial = run([adb, "-d", "get-serialno"]).stdout.strip()

    def phone(*args, **kwargs):
        return run([adb, "-s", serial, *args], **kwargs)

    model = phone("shell", "getprop", "ro.product.model").stdout.strip()
    product = phone("shell", "getprop", "ro.product.device").stdout.strip()
    if (model, product) != ("Nexus 6", "shamu"):
        raise RuntimeError(f"Unexpected USB phone: {model} / {product}.")
    record.update(device_model=model, device_product=product, usb_serial_sha256=team.device_id(serial))
    with tempfile.TemporaryDirectory(prefix="nexus6-apk-") as temp:
        before = installed_hash(phone, temp)
        record.update(installed_sha256_before=before, diagnostic_sha256=expected_sha)
        if before is None:
            print("Installing the verified English diagnostic app alongside the standard app.")
            phone("install", str(apk), timeout=120)
            if installed_hash(phone, temp) != expected_sha:
                raise RuntimeError("Installed APK did not match after installation.")
        elif before != expected_sha:
            raise RuntimeError("Another diagnostic build is installed. Ask the device owner before updating.")
        record.update(installed_sha256=expected_sha, apk_changed=before is None)
    baseline = phone_baseline(phone)
    record.update(stage="starting_dashboard", baseline_phone_event_ids=sorted(baseline))
    publish(record)
    port, database = dashboard(adb)
    url = f"http://127.0.0.1:{port}/"
    record.update(dashboard_url=url)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            initial = snapshot(port)
            if initial.get("connection") == "connected":
                break
        except (OSError, URLError, ValueError):
            pass
        time.sleep(0.5)
    else:
        raise RuntimeError("Dashboard did not reach connected USB mode within two minutes.")
    record["baseline_dashboard_event_ids"] = [e["event_id"] for e in initial["events"]]
    record["baseline_latency"] = initial["latency"]
    phone("shell", "am", "start", "-n", PACKAGE + "/edu.rutgers.ondevice.probe.ProbeActivity")
    webbrowser.open(url)
    print(f"USB dashboard: {url}\nLeave this window open. Tap USB demo (stop on FAR) on the phone.\nRaise it to your cheek and speak after one pulse. Check the draft after two pulses.\nTry again and turn the screen face down before the capture closes to cancel.", flush=True)
    monitor(phone, port, initial, baseline, record)


if __name__ == "__main__":
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, "Local\\OnDeviceAI-Nexus6-USB-verification")
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        print("The USB verification window is already running.")
        sys.exit(0)
    session = dict(session_id=str(uuid.uuid4()), started_epoch_ms=int(time.time() * 1000), stage="checking")
    try:
        publish(session)
        main(session)
    except KeyboardInterrupt:
        session["stage"] = "observer_stopped"
        publish(session)
    except Exception as error:
        session.update(stage="error", error=str(error), updated_epoch_ms=int(time.time() * 1000))
        publish(session)
        print(str(error), file=sys.stderr)
        sys.exit(1)
