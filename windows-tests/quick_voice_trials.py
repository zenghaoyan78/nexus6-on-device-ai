"""Three explicitly saved USB Nexus 6 takes, scored offline on Windows."""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import time
import uuid

import compare_asr_models as bench
import compare_nexus_asr as phone
import team_files as team


SAMPLE = "files/asr-compare/latest.wav"
SLOTS = {"name": "Alex", "time": "ten minutes late"}
STATUS = bench.ROOT / ".runtime/quick-voice-status.json"
RUN = uuid.uuid4().hex
SCOPE = "Nexus 6 foreground manual saves. Windows USB replay, one decode per model per take."
deadline = float("inf")


def remaining(cap=15):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("15 minutes elapsed. Stopped waiting for recordings.")
    return min(left, cap)


def shell(*args):
    return phone.shell(*args, timeout=remaining())


def verify():
    phone.transport[:] = ["-d"]
    serial = phone.adb("get-serialno", timeout=remaining()).stdout.decode("ascii").strip()
    team.check_observer(serial)
    phone.transport[:] = ["-s", serial]
    for key, expected in (("ro.product.model", "Nexus 6"), ("ro.product.device", "shamu"),
                          ("ro.build.version.sdk", "25"), ("ro.product.cpu.abi", "armeabi-v7a")):
        if shell("getprop", key) != expected:
            raise ValueError("Expected the USB Nexus 6 with SDK 25 and armeabi-v7a.")
    apk_hash = bench.digest(phone.DEFAULT_APK)
    phone.check_build(phone.DEFAULT_APK, apk_hash)
    if phone.installed_hash() != apk_hash:
        raise ValueError("The installed diagnostic APK does not match this copy.")
    return apk_hash


def stamp():
    # VoiceTrial writes a separate temporary inode and atomically renames it.
    # Metadata only. Never fetch the previous sample to calculate a baseline.
    result = shell("run-as", phone.PACKAGE, "sh", "-c",
                   f"'if [ -f {SAMPLE} ]; then ls -i {SAMPLE}; else echo absent; fi'")
    if result == "absent":
        return None
    match = re.fullmatch(r"([0-9]+)\s+\S+", result)
    if not match:
        raise ValueError("Cannot check for a newly saved WAV.")
    return match[1]


def parse_wav(data):
    size = len(data) - 44
    if not 0 < size <= 8 * 32000 or size % 2:
        raise ValueError("The recording is empty, incomplete, or longer than 8 seconds.")
    expected = struct.pack("<4sI8sIHHIIHH4sI", b"RIFF", 36 + size, b"WAVEfmt ", 16,
                           1, 1, 16000, 32000, 2, 16, b"data", size)
    if data[:44] != expected:
        raise ValueError("Expected a complete 16 kHz mono PCM16 WAV from the diagnostic app.")
    return data[44:]


def capture(mark, *, full_wav=False):
    if mark is None or stamp() != mark:
        return None
    scratch = "/data/local/tmp/asr-" + RUN
    staged = scratch + "/take"
    shell("mkdir", "-m", "700", scratch)
    try:
        # Raw WAV bytes never cross adb shell on Windows. Limit the copy and
        # use an Android pipe between the app UID and the shell UID.
        shell(f"run-as {phone.PACKAGE} dd if={SAMPLE} bs=4096 count=63 2>/dev/null | cat > {staged}")
        if stamp() != mark:
            return None
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "take"
            phone.adb("pull", staged, str(path), timeout=remaining())
            data = path.read_bytes()
            pcm = parse_wav(data)
            return data if full_wav else pcm
    finally:
        try:
            phone.shell(f"rm -f {staged} && rmdir {scratch}", timeout=5)
        except (OSError, subprocess.SubprocessError) as err:
            raise RuntimeError(f"Could not remove the temporary phone folder. Check {scratch}") from err


def prepare():
    if not (bench.WORK / (bench.SMALL + ".zip")).is_file():
        bench.WORK.mkdir(parents=True, exist_ok=True)
        bench.baseline_model(phone.DEFAULT_APK)
    dll = bench.unpack(bench.artifact(bench.WHEEL, "", False, bench.WHEEL_HASH), "vosk-win64")
    models = {}
    for name, digest in ((bench.SMALL, bench.BASE_HASH), (bench.LGRAPH, bench.LGRAPH_HASH)):
        model = bench.artifact(name + ".zip", "", False, digest)
        models[name] = str(bench.unpack(model, name) / name)
    return str(dll / "vosk/libvosk.dll"), models


def score_take(pcm, dll, models):
    import wave

    sha = hashlib.sha256(pcm).hexdigest()
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        wav = str(Path(tmp) / "take.wav")
        with wave.open(wav, "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(pcm)
        clip = dict(label="Nexus 6 manual save", path=wav, reference=bench.COMMAND,
                    slots=SLOTS, pcm_sha256=sha)
        for name, model in models.items():
            spec = dict(model=model, dll=dll, clips=[clip], repeats=1)
            child = subprocess.run([sys.executable, "-B", bench.__file__, "--worker"],
                                   input=json.dumps(spec).encode(), capture_output=True,
                                   check=True, timeout=remaining(90))
            result = json.loads(child.stdout)["clips"][0]["trials"][0]
            print(f"{name}   {result['text']}")
            results[name] = result
    return dict(seconds=len(pcm) / 32000, pcm_sha256=sha, models=results)


def collect(previous, compare, publish):
    results = []
    seen = set()
    while len(results) < 3:
        mark = stamp()
        if mark is None or mark == previous:
            time.sleep(remaining(0.8))
            continue
        pcm = capture(mark)
        if pcm is None:
            continue
        previous = mark
        digest = hashlib.sha256(pcm).digest()
        if digest in seen:
            print("Duplicate take. Tap Try again to record a new one.")
            continue
        seen.add(digest)
        n = len(results) + 1
        print(f"Received {n}/3. " + ("Tap Try again." if n < 3 else "No more takes needed."))
        publish("comparing", received=n)
        results.append(compare(pcm))
        publish("waiting" if n < 3 else "complete", results=results)
    return results


def main():
    global deadline
    deadline = time.monotonic() + 900
    STATUS.parent.mkdir(exist_ok=True)
    state = dict(run=RUN, target=3, received=0, reference=bench.COMMAND, measurement=SCOPE, results=[])

    def publish(stage, **fields):
        state.update(stage=stage, updated_epoch_ms=int(time.time() * 1000), **fields)
        pending = STATUS.with_suffix("." + RUN + ".tmp")
        pending.write_text(json.dumps(state, indent=2), encoding="utf-8")
        for attempt in range(11):
            try:
                pending.replace(STATUS)
                break
            except PermissionError:
                if attempt == 10:
                    raise
                time.sleep(0.1)

    try:
        print("Checking the phone, diagnostic APK and models. Wait for READY before saving a take.")
        publish("checking")
        apk_hash = verify()
        dll, models = prepare()
        first = stamp()
        try:
            phone.verify_idle()
        except phone.PhoneBusy:
            print("Stop any active standby session. Open Nexus 6 Lab Diagnostic.")
        else:
            shell("am", "start", "-n", phone.PACKAGE + "/" + phone.DEMO + ".ProbeActivity")
        publish("waiting", apk_sha256=apk_hash)
        print("READY. You have 15 minutes to save 3 takes. Ctrl+C ends the session early.")
        print("Windows scores both models on each take. Only the phone keeps the last saved WAV.")
        print("1. Open Nexus 6 Lab Diagnostic and tap Voice trial.")
        print("   Check the title. Only Diagnostic voice trial has a Save WAV button.")
        print("2. Move the phone away, then lift it to your cheek. Speak after one pulse.")
        print("   " + bench.COMMAND)
        print("3. Wait for two pulses and the result. Tap Save WAV. This replaces the previous WAV.")
        print("   Can't see Save WAV? Stay on the result page and run Check-Voice-Trials.cmd.")
        print("4. After Windows shows Received, tap Try again and repeat the same sentence.")
        collect(first, lambda pcm: score_take(pcm, dll, models), publish)
        print("Done. Windows results saved to " + str(STATUS))
    except KeyboardInterrupt:
        publish("cancelled")
        return 130
    except Exception as err:
        detail = str(err)
        if isinstance(err, subprocess.CalledProcessError):
            detail = (err.stderr or b"").decode("utf-8", "replace")[:300] or type(err).__name__
        publish("failed", detail=detail)
        print(detail, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
