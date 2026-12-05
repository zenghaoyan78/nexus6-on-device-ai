"""Build the side-by-side Windows diagnostic APK and run the independent desktop ASR comparison."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import prepare_android_toolchain as toolchain


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROJECT = ROOT / "windows-dev/final-project"
STATUS = ROOT / ".runtime/windows-development-status.json"
PACKAGE = "edu.rutgers.ondevice.probe.diagnostic"
TOOL_OPTIONS = SimpleNamespace(jdk=None, jdk_zip=None, jdk_sha256=None, android_sdk=None,
                               cmdline_zip=None, cmdline_sha256=None)
PYTHON = [sys.executable, "-B", "-u"]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def message_category(message):
    """Recognize subprocess errors without copying command lines, paths or messages to the status."""
    lower = message.lower()
    if any(s in lower for s in ("getaddrinfo failed", "no such host", "name or service not known",
                                "temporary failure in name resolution", "errno 11001", "winerror 11001")):
        return "dns_unavailable"
    if re.search(r"http error (401|403|407)\b", lower):
        return "http_access_denied"
    if re.search(r"http error \d{3}\b", lower):
        return "http_download_failed"
    if "certificate_verify_failed" in lower or "certificate verify failed" in lower:
        return "tls_verification_failed"
    if "timed out" in lower:
        return "network_timeout"
    if "winerror 10013" in lower or "winerror 5]" in lower or "permission denied" in lower:
        return "permission_denied"
    if any(s in lower for s in ("sha-256 mismatch", "published checksum", "badzipfile", "bad crc",
                                "not a zip file", "unexpected apk", "empty archive", "zip contains an invalid path")):
        return "asset_invalid"
    if any(s in lower for s in ("could not find module", "dll load failed", "winerror 126", "winerror 193")):
        return "native_runtime_unavailable"
    if "sdkmanager returned without both" in lower:
        return "sdk_packages_missing"
    if "license" in lower and any(s in lower for s in ("not accepted", "not been accepted", "declined")):
        return "license_not_accepted"
    if "could not initialize a recognizer" in lower or "vosk could not load" in lower:
        return "model_load_failed"
    if "without publishing a new comparison" in lower:
        return "report_missing"
    return None


def failure_category(exc):
    current = exc
    while isinstance(current, BaseException):
        if isinstance(current, HTTPError):
            return "http_access_denied" if current.code in (401, 403, 407) else "http_download_failed"
        if isinstance(current, socket.gaierror):
            return "dns_unavailable"
        if isinstance(current, (PermissionError, FileNotFoundError)):
            return "permission_denied" if isinstance(current, PermissionError) else "asset_missing"
        if isinstance(current, (toolchain.zipfile.BadZipFile, toolchain.ET.ParseError, json.JSONDecodeError)):
            return "asset_invalid"
        reason = message_category(str(current))
        if reason:
            return reason
        if isinstance(current, URLError) and isinstance(current.reason, BaseException):
            current = current.reason
        else:
            current = current.__cause__
    if isinstance(exc, subprocess.CalledProcessError):
        return getattr(exc, "reported_category", "subprocess_failed")
    if isinstance(exc, toolchain.DownloadUnavailable):
        return "download_unavailable"
    return "stage_failed"


def publish(report):
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=STATUS.parent, delete=False) as out:
        json.dump(report, out, indent=2)
    stage = Path(out.name)
    try:
        # Readers and OneDrive can briefly hold the previous status file without delete sharing.
        for retry in range(21):
            try:
                stage.replace(STATUS)
                break
            except PermissionError:
                if retry == 20:
                    raise
                time.sleep(0.15)
    finally:
        stage.unlink(missing_ok=True)


def run_jdk():
    jdk = toolchain.find_java(TOOL_OPTIONS)
    toolchain.validate_java(jdk)
    toolchain.activate(jdk)
    return jdk


def run_sdk(jdk):
    sdk = toolchain.android_sdk(TOOL_OPTIONS, jdk)
    toolchain.activate(jdk, sdk)
    return sdk


def java_environment(jdk):
    return dict(os.environ, JAVA_HOME=str(jdk), PATH=str(jdk / "bin") + os.pathsep + os.environ["PATH"])


def run_harness(jdk):
    subprocess.run([*PYTHON, PROJECT / "benchmarks/check_demo_turn.py"], cwd=PROJECT,
                   env=java_environment(jdk), check=True)


def run_usb_tests():
    subprocess.run([*PYTHON, "-m", "unittest", "-v", "test_host", "test_drafts"],
                   cwd=PROJECT / "demo", check=True)


def diagnostic_key(jdk, env):
    # This dedicated local debug key persists across rebuilds, outside the project and OneDrive.
    folder = Path(os.environ["LOCALAPPDATA"]) / "Nexus6-Lab-Development"
    key = folder / "diagnostic-debug.keystore"
    if not key.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            staged = Path(tmp) / key.name
            subprocess.run([jdk / "bin/keytool.exe", "-genkeypair", "-keystore", staged, "-alias", "androiddebugkey",
                            "-storepass:env", "NEXUS_DIAG_DEBUG_PASS", "-keypass:env", "NEXUS_DIAG_DEBUG_PASS",
                            "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                            "-dname", "CN=Android Debug,O=Android,C=US"], env=env, check=True)
            try:
                staged.rename(key)
            except FileExistsError:
                pass  # A simultaneous Windows build published the same persistent key path first.
    return key


def run_build(jdk, sdk):
    env = java_environment(jdk)
    env.update(ANDROID_HOME=str(sdk), ANDROID_SDK_ROOT=str(sdk), NEXUS_DIAG_DEBUG_PASS="android")
    key = diagnostic_key(jdk, env)
    command = [*PYTHON, PROJECT / "scripts/build_probe.py", "--diagnostic", "--keystore", key,
               "--ks-pass-env", "NEXUS_DIAG_DEBUG_PASS"]
    subprocess.run(command, cwd=PROJECT, env=env, check=True)
    apk = PROJECT.parent / ".runtime/nexus6/Nexus6Lab-Diagnostic.apk"
    tools = sdk / toolchain.TOOLS
    badging = subprocess.check_output([tools / "aapt.exe", "dump", "badging", apk], env=env)
    if not re.search(rb"^package: name='" + re.escape(PACKAGE.encode()) + rb"'(?: |$)", badging, re.M):
        raise RuntimeError("The APK package name does not match the diagnostic application.")
    cert = subprocess.check_output([jdk / "bin/keytool.exe", "-exportcert", "-alias", "androiddebugkey",
                                    "-keystore", key, "-storepass:env", "NEXUS_DIAG_DEBUG_PASS"], env=env)
    public_digest = hashlib.sha256(cert).hexdigest()
    verified = subprocess.check_output([tools / "apksigner.bat", "verify", "--min-sdk-version", "25",
                                        "--print-certs", apk], env=env)
    signers = re.findall(rb"^Signer #\d+ certificate SHA-256 digest: ([a-fA-F0-9]{64})\s*$", verified, re.M)
    if [s.decode().lower() for s in signers] != [public_digest]:
        raise RuntimeError("The APK was not signed with this Windows diagnostic key.")
    print("Verified signed diagnostic APK:", apk, flush=True)
    return {"package": PACKAGE, "apk": apk.relative_to(ROOT).as_posix(),
            "apk_sha256": hashlib.sha256(apk.read_bytes()).hexdigest()}


def run_asr():
    folder = ROOT / ".runtime/asr-eval"
    before = set(folder.glob("windows-vosk-*.json"))
    command = [*PYTHON, HERE / "compare_asr_models.py", "--fetch"]
    with subprocess.Popen(command, cwd=ROOT, stderr=subprocess.PIPE, text=True, errors="replace") as process:
        reason = None
        for line in process.stderr:
            print(line, end="", file=sys.stderr, flush=True)
            reason = reason or message_category(line)
        if process.wait() != 0:
            error = subprocess.CalledProcessError(process.returncode, command)
            error.reported_category = reason or "subprocess_failed"
            raise error
    results = sorted(folder.glob("windows-vosk-*.json"), key=lambda p: p.stat().st_mtime_ns)
    fresh = [p for p in results if p not in before]
    if not fresh:
        raise RuntimeError("ASR exited without publishing a new comparison.")
    return {"report": fresh[-1].relative_to(ROOT).as_posix()}


def main():
    stages = {}
    report = {"started_utc": now(), "stages": stages}
    def stage(name, action, requires=()):
        unavailable = [r for r in requires if stages[r]["status"] != "passed"]
        if unavailable:
            stages[name] = {"status": "skipped", "requires": unavailable}
            print(f"[{name}] skipped; requires {', '.join(unavailable)}", flush=True)
            publish(report)
            return None
        stages[name] = {"status": "running", "started_utc": now()}
        publish(report)
        print(f"[{name}] running", flush=True)
        try:
            result = action()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError,
                toolchain.zipfile.BadZipFile, toolchain.ET.ParseError) as exc:
            stages[name].update(status="failed", error=type(exc).__name__, failure_reason=failure_category(exc))
            for code in ("winerror", "errno"):
                number = getattr(exc, code, None)
                if isinstance(number, int):
                    stages[name][code] = number
            if name == "android_sdk" and isinstance(exc, OSError) and exc.filename:
                basename = Path(exc.filename).name
                if re.fullmatch(r"[\w.-]{1,100}\.(?:jar|bat|exe|zip)", basename, re.ASCII):
                    stages[name]["sdk_file"] = basename
                    stages[name]["path_chars"] = len(str(exc.filename))
            if isinstance(exc, subprocess.CalledProcessError):
                stages[name]["exit_code"] = exc.returncode
            print(f"[{name}] {exc}", flush=True)
            result = None
        else:
            stages[name]["status"] = "passed"
            if isinstance(result, dict):
                stages[name].update(result)
            print(f"[{name}] passed", flush=True)
        stages[name]["finished_utc"] = now()
        publish(report)
        return result

    jdk = stage("jdk", run_jdk)
    stage("far_java", lambda: run_harness(jdk), ("jdk",))
    sdk = stage("android_sdk", lambda: run_sdk(jdk), ("jdk",))
    stage("diagnostic_apk", lambda: run_build(jdk, sdk), ("far_java", "android_sdk"))
    stage("usb_drafts", run_usb_tests)
    stage("asr", run_asr)
    report["finished_utc"] = now()
    publish(report)
    print("Development status:", STATUS, flush=True)
    return 0 if all(s["status"] == "passed" for s in stages.values()) else 1


if __name__ == "__main__":
    while True:
        code = main()
        if code == 0 or not sys.stdin.isatty():
            break
        retry = input("One or more stages failed. Press R then Enter to retry here, or Enter to exit: ")
        if retry.strip().lower() != "r":
            break
    sys.exit(code)
