r"""Measure Vosk on an idle, USB-connected diagnostic installation (default: Nexus 6).

The CLI expects the verified APK to be installed. --install-diagnostic can
install the verified team APK or Windows build on the Nexus 6 only. Stop active phone
experiments and leave both apps before the run. Run with --help for options.
Both this script and compare_asr_models.py accept the same --wav/--reference.
Use Compare-Saved-Trial.cmd on Windows for a manually saved phone recording.
When testing a supplied WAV, enter its independent reference text and keep
the recording and output local.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from zipfile import ZipFile

import compare_asr_models as bench
import team_files as team
from team_files import check_build


DEMO = "edu.rutgers.ondevice.probe"
PACKAGE = DEMO + ".diagnostic"
COMPONENT = PACKAGE + "/" + DEMO + ".SpeechBenchmark"
DEFAULT_APK = team.default_apk()
STATUS = bench.ROOT / ".runtime/phone-asr-status.json"
BUILD = bench.ROOT / ".runtime/windows-development-status.json"
progress = {}
transport = ["-d"]


def publish(stage, **fields):
    progress.update(stage=stage, updated_epoch_ms=int(time.time() * 1000), **fields)
    STATUS.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=STATUS.parent, encoding="utf-8", delete=False) as file:
        json.dump(progress, file, indent=2)
    pending = Path(file.name)
    try:
        for attempt in range(11):
            try:
                pending.replace(STATUS)
                break
            except PermissionError:
                if attempt == 10:
                    raise
                time.sleep(0.1)
    finally:
        pending.unlink(missing_ok=True)


class PhoneBusy(ValueError):
    pass


def adb(*args, **kwargs):
    return subprocess.run(["adb", *transport, *args], check=True, timeout=kwargs.pop("timeout", 25),
                          stdout=kwargs.pop("stdout", subprocess.PIPE), stderr=subprocess.PIPE, **kwargs)


def shell(*args, timeout=25):
    return adb("shell", "-T", *args, timeout=timeout).stdout.decode("utf-8", "replace").strip()


def verify_idle():
    pattern = re.escape(DEMO) + r"(?:\.diagnostic)?/"
    for package in (DEMO, PACKAGE):
        services = shell("dumpsys", "activity", "services", package)
        if "ACTIVITY MANAGER SERVICES" not in services:
            raise ValueError("Unable to verify phone service state")
        if any("ServiceRecord{" in line and re.search(pattern, line) for line in services.splitlines()):
            raise PhoneBusy("Stop the active demo/collection service before benchmarking")
    activities = shell("dumpsys", "activity", "activities")
    resumed = [line for line in activities.splitlines() if "mResumedActivity" in line or "topResumedActivity" in line]
    if not resumed:
        raise PhoneBusy("Unable to verify the foreground activity. Unlock the phone and return to Home.")
    if any(re.search(pattern, line) for line in resumed):
        raise PhoneBusy("Leave both project apps before starting the isolated ASR test")


def wait_idle(interactive):
    while True:
        try:
            verify_idle()
            return
        except PhoneBusy:
            if not interactive:
                raise
            publish("waiting_for_idle")
            choice = input("End any recording session, tap Stop standby, then return to Home on the phone.\n"
                           "Press Enter to retry or enter Q to quit. ")
            if choice.strip().lower() == "q":
                raise KeyboardInterrupt


def installed_hash():
    if f"package:{PACKAGE}" not in shell("pm", "list", "packages", PACKAGE).splitlines():
        return None
    match = re.fullmatch(r"package:(/data/app/[a-zA-Z0-9_=./~+-]+/base\.apk)", shell("pm", "path", PACKAGE))
    if not match:
        raise ValueError("Expected one installed diagnostic base APK")
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "base.apk"
        adb("pull", match[1], str(local), timeout=120)
        return bench.digest(local)


def verify_device(local_apk, profile, install=False):
    if not local_apk.is_file():
        raise FileNotFoundError(f"Missing diagnostic APK. Add the team release or build locally: {local_apk}")
    if not shutil.which("adb"):
        raise FileNotFoundError("ADB must be on PATH")
    transport[:] = ["-d"]
    serial = adb("get-serialno").stdout.decode("ascii").strip()
    if not serial or serial == "unknown":
        raise ValueError("Connect one authorized USB phone")
    transport[:] = ["-s", serial]
    info = {key: shell("getprop", key) for key in
            ("ro.product.model", "ro.product.device", "ro.build.version.sdk", "ro.product.cpu.abi", "ro.build.id")}
    if profile == "nexus6" and (info["ro.product.model"], info["ro.product.device"], info["ro.build.version.sdk"],
                                info["ro.product.cpu.abi"]) != ("Nexus 6", "shamu", "25", "armeabi-v7a"):
        raise ValueError("Expected the USB Nexus 6 with SDK 25 and armeabi-v7a")
    if profile == "arm64" and (info["ro.product.cpu.abi"] != "arm64-v8a" or int(info["ro.build.version.sdk"]) < 25):
        raise ValueError("The arm64 profile requires an arm64-v8a phone running Android API 25+")
    local_hash = bench.digest(local_apk)
    if install:
        if profile != "nexus6":
            raise ValueError("Installation is only available for the USB Nexus 6")
        team.check_observer(serial)
        publish("checking_build")
        check_build(local_apk, local_hash)
    wait_idle(install)
    publish("checking_installation")
    actual = installed_hash()
    if install and actual is not None and actual != local_hash:
        raise ValueError("Another diagnostic build is installed. No changes made. Ask the device owner before updating.")
    if install and actual is None:
        publish("installing")
        with tempfile.TemporaryDirectory() as staging:
            apk = Path(staging) / DEFAULT_APK.name
            shutil.copyfile(local_apk, apk)
            if bench.digest(apk) != local_hash:
                raise ValueError("Windows build changed while waiting for the phone")
            check_build(local_apk, local_hash)
            adb("install", str(apk), timeout=180)
        actual = installed_hash()
    if actual != local_hash:
        raise ValueError("Installed diagnostic APK does not match this build")
    publish("installed", installed=True)
    declaration = f"instrumentation:{COMPONENT} (target={PACKAGE})"
    if declaration not in shell("pm", "list", "instrumentation", PACKAGE).splitlines():
        raise ValueError("Expected the diagnostic benchmark targeting only its own package")
    return dict(profile=profile, properties=info, diagnostic_apk_sha256=local_hash)


def transfer(remote, clips, models):
    # adb shell stdin on Windows is not a reliable raw-byte channel. Use
    # ADB file sync, then pipe on Android between the shell and app UIDs.
    if not re.fullmatch(r"files/asr-benchmark/[0-9a-f]{32}", remote):
        raise ValueError("Unexpected benchmark directory")
    scratch = "/data/local/tmp/asr-" + remote.rsplit("/", 1)[1]
    publish("creating_directory", transport_method="adb_push")
    shell("mkdir", "-m", "700", scratch)
    try:
        with tempfile.TemporaryDirectory() as local:
            stage_inputs(remote, clips, models, Path(local) / "payload", scratch + "/payload")
    finally:
        try:
            shell("rm", "-f", scratch + "/payload")
            shell("rmdir", scratch)
        except (OSError, subprocess.SubprocessError):
            publish(progress.get("stage", "cleanup"), leftover_scratch=scratch)
            print("Unable to clean this run's temporary directory:", scratch, file=sys.stderr)


def stage_inputs(remote, clips, models, local, payload):
    hashes = {}
    sizes = {}
    dirs = set()

    def send(name, source, expected=None):
        path = remote + "/" + name
        parent = path.rsplit("/", 1)[0]
        if parent not in dirs:
            publish("creating_directory", staged_files=len(hashes))
            shell("run-as", PACKAGE, "mkdir", "-p", parent)
            dirs.add(parent)
        publish("transferring", staged_files=len(hashes), file=name)
        with local.open("wb") as staged:
            h = hashlib.sha256()
            for block in iter(lambda: source.read(1024 * 1024), b""):
                h.update(block)
                staged.write(block)
            if expected and h.hexdigest() != expected:
                raise ValueError("Input WAV changed during preparation")
            sizes[name] = staged.tell()
        adb("push", str(local), payload, timeout=180)
        # The outer shell opens the shell-only file. run-as sees a pipe
        # and writes a private destination. All path parts are validated.
        shell(f"cat {payload} | run-as {PACKAGE} sh -c 'cat > {path}'", timeout=180)
        shell("rm", "-f", payload)
        hashes[name] = h.hexdigest()

    for key, clip in clips.items():
        pcm = bench.audio(Path(clip["path"]))
        if key not in ("digits", "command", "provided") or len(pcm) > 30 * 32000:
            raise ValueError("Unexpected PCM label or duration")
        send(key + ".pcm", io.BytesIO(pcm), clip["pcm_sha256"])
    publish("verifying_pcm", staged_files=len(hashes), file=None)
    verify_transfer(remote, hashes, sizes, local, payload)
    print(f"PCM verified ({len(hashes)} clips). Transferring models...", flush=True)
    for model, path in models.items():
        with ZipFile(path) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                name = member.filename
                parts = name.split("/")
                if (len(parts) < 2 or parts[0] != model or name in hashes or
                        any(p in {".", ".."} or not re.fullmatch(r"[\w.-]+", p, re.ASCII) for p in parts)):
                    raise ValueError("Unexpected model entry")
                with archive.open(member) as source:
                    send(name, source)
        if model + "/am/final.mdl" not in hashes:
            raise ValueError("Missing acoustic model")
    publish("verifying_transfer", staged_files=len(hashes), file=None)
    verify_transfer(remote, hashes, sizes, local, payload)
    print(f"SHA-256 verified for all {len(hashes)} files.", flush=True)


def verify_transfer(remote, hashes, sizes, local, payload):
    expected = {remote + "/" + name: digest for name, digest in hashes.items()}
    def mismatch(path, actual_hash, actual_size):
        name = path[len(remote)+1:]
        publish(progress.get("stage", "verifying_transfer"), file=name, expected_bytes=sizes[name],
                received_bytes=actual_size, expected_sha256=expected[path], received_sha256=actual_hash)
        raise ValueError(f"Staged file hash mismatch: {name}\n"
                         f"Expected {sizes[name]} bytes, SHA-256 {expected[path]}\n"
                         f"Received {actual_size} bytes, SHA-256 {actual_hash}")

    try:
        lines = shell("run-as", PACKAGE, "sha256sum", *expected, timeout=240).splitlines()
    except subprocess.CalledProcessError:
        # Some older Android builds lack sha256sum. Keep raw bytes off
        # Windows shell stdout (LF can expand to CRLF). Read the private
        # destination afresh via the shell-only directory and ADB file sync.
        publish(progress.get("stage", "verifying_transfer"), verification_method="adb_pull")
        for path, expected_hash in expected.items():
            shell(f"run-as {PACKAGE} cat {path} | cat > {payload}", timeout=180)
            local.unlink(missing_ok=True)
            adb("pull", payload, str(local), timeout=180)
            shell("rm", "-f", payload)
            received = bench.digest(local)
            if received != expected_hash:
                mismatch(path, received, local.stat().st_size)
        return
    actual = {}
    for line in lines:
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(\S+)", line)
        if match:
            actual[match[2]] = match[1].lower()
    if actual.keys() != expected.keys():
        raise ValueError("Incomplete phone SHA-256 report")
    for path, digest in expected.items():
        if actual[path] != digest:
            mismatch(path, actual[path], int(shell("run-as", PACKAGE, "wc", "-c", path).split()[0]))


def validated_result(output, run, model, key, clip, device):
    lines = output.rstrip().splitlines()
    results = [line.removeprefix("INSTRUMENTATION_RESULT: report=") for line in lines
               if line.startswith("INSTRUMENTATION_RESULT: report=")]
    if (len(results) != 1 or not lines or lines[-1].strip() != "INSTRUMENTATION_CODE: -1" or
            any(line.startswith(("INSTRUMENTATION_FAILED", "INSTRUMENTATION_ABORTED",
                                 "INSTRUMENTATION_RESULT: failure=", "INSTRUMENTATION_RESULT: shortMsg="))
                for line in lines)):
        reasons = [line for line in lines if line.startswith((
            "INSTRUMENTATION_FAILED", "INSTRUMENTATION_ABORTED",
            "INSTRUMENTATION_RESULT: failure=", "INSTRUMENTATION_RESULT: shortMsg=", "INSTRUMENTATION_CODE:"))]
        raise ValueError(f"Phone failed to return a completed {model}/{key} benchmark. " + " ".join(reasons)[:400])
    report = json.loads(results[0])
    expected = dict(package=PACKAGE, bench_run=run, model=model, clip=key,
                    sdk=int(device["properties"]["ro.build.version.sdk"]), build=device["properties"]["ro.build.id"],
                    process_64bit=device["profile"] == "arm64",
                    pcm_sha256=clip["pcm_sha256"], samples=round(clip["seconds"] * 16000))
    if any(report.get(k) != v for k, v in expected.items()) or report.get("clip_ms") != expected["samples"] // 16:
        raise ValueError("Phone benchmark identity, model, or PCM receipt mismatch")
    for field in ("model_load_ms", "baseline_pss_kib", "loaded_pss_kib", "process_peak_rss_kib"):
        if not isinstance(report.get(field), int) or report[field] <= 0:
            raise ValueError(f"Missing phone measurement: {field}")
    trials = report.get("trials")
    if not isinstance(trials, list) or len(trials) != 3:
        raise ValueError("Expected three measured Vosk decodes")
    for trial in trials:
        if (not isinstance(trial.get("text"), str) or trial.get("decode_total_ms", 0) <= 0 or
                trial.get("recognizer_init_ms", -1) < 0 or trial.get("process_cpu_ms", -1) < 0 or
                trial.get("pss_after_kib", 0) <= 0 or
                abs(trial.get("rtf", -1) - trial["decode_total_ms"] / (clip["seconds"] * 1000)) > 0.001):
            raise ValueError("Invalid phone decode metrics")
        trial.update(bench.score(clip["reference"], trial["text"], clip["slots"]))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--diagnostic-apk", type=Path, default=DEFAULT_APK)
    parser.add_argument("--install-diagnostic", action="store_true",
                        help="on Nexus 6 only, install if absent or reuse the matching APK, and prompt if busy")
    parser.add_argument("--device-profile", choices=("nexus6", "arm64"), default="nexus6",
                        help="default pins Nexus 6/API25; arm64 requires a 64-bit process and validates the phone's SDK/build")
    parser.add_argument("--apk", type=Path, default=DEFAULT_APK,
                        help="diagnostic APK supplying the small model and public digit recording")
    parser.add_argument("--wav", type=Path, help="Optional third labelled 16 kHz mono PCM16 WAV, <=30 s")
    parser.add_argument("--reference")
    parser.add_argument("--name")
    parser.add_argument("--time-phrase")
    args = parser.parse_args()
    if bool(args.wav) != bool(args.reference) or ((args.name or args.time_phrase) and not args.wav):
        parser.error("A custom WAV and its reference go together")
    if args.install_diagnostic and args.device_profile != "nexus6":
        parser.error("Only the verified USB Nexus 6 supports --install-diagnostic")
    run = uuid.uuid4().hex
    progress.clear()
    publish("preparing", bench_run=run, installed=False, completed_measurements=0,
            expected_measurements=6 if args.wav else 4, profile=args.device_profile)
    if args.install_diagnostic:
        print("Checking Nexus 6 Lab Diagnostic on USB. Installation happens only if the package is absent.")
        print("Keep the phone idle. Each model transcribes the public digits and synthetic email three times.")
    candidate = bench.artifact(bench.LGRAPH + ".zip", bench.CANDIDATE_URL, False, bench.LGRAPH_HASH)
    base, items = bench.prepare(args.apk, args)
    clips = dict(zip(("digits", "command", "provided"), items))
    publish("checking_device")
    device = verify_device(args.diagnostic_apk, args.device_profile, args.install_diagnostic)
    remote = "files/asr-benchmark/" + run
    report = dict(status="incomplete", bench_run=run, target=device["properties"]["ro.product.model"],
                  measurement="Android diagnostic instrumentation. Fresh process loads one model per clip, then performs three 20 ms batched replays at maximum speed. Decode includes recognizer construction and finalization. OS file cache uncontrolled. Memory in KiB. No microphone, VAD, USB notification, or energy measurement.",
                  device=device, model_zip_sha256={bench.SMALL: bench.digest(base), bench.LGRAPH: bench.digest(candidate)},
                  clips={label: {k: v for k, v in item.items() if k != "path"}
                         for label, item in clips.items()}, measurements=[])
    output = bench.WORK / f"{args.device_profile}-vosk-{run}.json"
    publish("creating_directory", staged_files=0)
    shell("run-as", PACKAGE, "mkdir", "-p", "files/asr-benchmark")
    shell("run-as", PACKAGE, "mkdir", remote)
    try:
        transfer(remote, clips, {bench.SMALL: base, bench.LGRAPH: candidate})
        for key, clip in clips.items():
            for model in (bench.SMALL, bench.LGRAPH):
                wait_idle(args.install_diagnostic)
                publish("measuring", clip=key, model=model)
                print(f"Measuring {key} / {model}", flush=True)
                result = adb("shell", "-T", "am", "instrument", "-w", "-r",
                             "-e", "bench_run", run, "-e", "bench_model", model, "-e", "bench_clip", key,
                             COMPONENT, timeout=240)
                report["measurements"].append(validated_result(result.stdout.decode("utf-8"), run, model, key, clip, device))
                publish("measuring", completed_measurements=len(report["measurements"]))
        report["status"] = "complete"
    finally:
        # remote is constructed exclusively from a literal private prefix and UUID.
        output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(output)
        try:
            adb("shell", "-T", "run-as", PACKAGE, "rm", "-r", remote)
        except (OSError, subprocess.SubprocessError):
            print("Unable to remove this run's staging directory:", remote, file=sys.stderr)
    publish("complete", report=output.name)
    print("Comparison complete.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        publish("cancelled")
        sys.exit(130)
    except Exception as exc:
        details = {}
        if isinstance(exc, ValueError):
            details["failure_detail"] = str(exc)[:500]
        if isinstance(exc, subprocess.CalledProcessError):
            details["exit_code"] = exc.returncode
            message = (exc.stderr or b"").decode("utf-8", "replace").lower()
            for reason in ("permission denied", "no space left", "not found", "device offline",
                           "broken pipe", "bad option", "invalid argument", "connection reset", "no such file"):
                if reason in message:
                    details["adb_error"] = reason
                    break
            print(message[:500], file=sys.stderr)
        publish("failed", failed_stage=progress.get("stage"), failure_reason=type(exc).__name__, **details)
        sys.exit(str(exc))
