"""Start the Windows speech recognizer and the USB Nexus 6 demo together."""

import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from zipfile import ZipFile

import compare_asr_models as bench
import compare_nexus_asr as phone
import team_files as team


ROOT = team.ROOT
DEMO = ROOT / "windows-dev/final-project/demo"


def usb_apk():
    # Prefer the published pair. A developer checkout can use its verified local build.
    apk = team.RELEASE if team.RELEASE.is_file() else team.default_apk()
    if not apk.is_file():
        raise FileNotFoundError("Extract the complete Desktop Voice kit with the signed APK and its .sha256, "
                                "or build the current diagnostic source with Run-Windows-Development.cmd.")
    digest = bench.digest(apk)
    team.check_build(apk, digest)
    with ZipFile(apk) as package:
        manifest = package.read("AndroidManifest.xml")
        # aapt emits the diagnostic package as a distinct string pool entry.
        # Reject the standard build before contacting Android's Package Manager.
        target = team.PACKAGE + "\0"
        if (target.encode("utf-16-le") not in manifest and target.encode("utf-8") not in manifest
                or "lib/armeabi-v7a/libvosk.so" not in package.namelist()):
            raise ValueError("The verified APK must be the diagnostic build for 32-bit ARM.")
        if b"demo_windows_speech" not in package.read("classes.dex"):
            raise ValueError("This APK predates Windows speech. Extract the matching Desktop Voice release.")
    return apk, digest


def prepare_vosk(apk):
    bench.WORK.mkdir(parents=True, exist_ok=True)
    # A full offline release may carry the official wheel. A developer may
    # already have the same wheel in the previous project's local cache.
    candidates = [ROOT / "runtime-assets" / bench.WHEEL, ROOT.parent / ".runtime/asr-eval" / bench.WHEEL]
    wheel = next((candidate for candidate in candidates if candidate.is_file()), None)
    if wheel is None:
        wheel = bench.artifact(bench.WHEEL, bench.WHEEL_URL, True, bench.WHEEL_HASH)
    elif bench.digest(wheel) != bench.WHEEL_HASH:
        raise ValueError("The local Vosk Windows archive failed SHA-256 verification.")
    archive = bench.baseline_model(apk)
    model = bench.unpack(archive, bench.SMALL) / bench.SMALL
    library = bench.unpack(wheel, "vosk-win64") / "vosk/libvosk.dll"
    return model, library


def speech_environment(apk):
    env = os.environ.copy()
    interpreter = sys.executable
    whisper = ROOT / ".runtime/whisper"
    marker = whisper / "ready.json"
    prepared_python = whisper / "venv/Scripts/python.exe"
    whisper_model = whisper / "small.en"
    if (marker.is_file() and prepared_python.is_file() and
            (whisper_model / "model.bin").is_file() and env.get("NEXUS_ASR_BACKEND", "auto") != "vosk"):
        interpreter = str(prepared_python)
        env.setdefault("NEXUS_WHISPER_MODEL", str(whisper_model))
        device = json.loads(marker.read_text(encoding="utf-8")).get("device", "cpu")
        env.setdefault("NEXUS_WHISPER_DEVICE", device)
        if env["NEXUS_WHISPER_DEVICE"] == "cuda":
            from setup_whisper import cuda_environment
            env = cuda_environment(env, whisper / "venv")
    backend = env.get("NEXUS_ASR_BACKEND", "auto")
    if backend == "vosk" or (backend == "auto" and not env.get("NEXUS_WHISPER_MODEL")):
        if not (env.get("NEXUS_VOSK_MODEL") and env.get("NEXUS_VOSK_LIBRARY")):
            model, library = prepare_vosk(apk)
            env.setdefault("NEXUS_VOSK_MODEL", str(model))
            env.setdefault("NEXUS_VOSK_LIBRARY", str(library))
    return interpreter, env


def find_adb():
    adb = shutil.which("adb")
    if adb:
        return adb
    sdk = [Path(os.environ[key]) for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT") if key in os.environ]
    sdk.append(Path.home() / "AppData/Local/Android/Sdk")
    for root in sdk:
        path = root / "platform-tools/adb.exe"
        if path.is_file():
            return str(path)
    raise FileNotFoundError("Install Android SDK Platform-Tools, add its platform-tools folder to PATH "
                            "and reopen this launcher. https://developer.android.com/tools/releases/platform-tools")


def ensure_phone(apk, expected):
    phone.transport[:] = ["-d"]
    serial = phone.adb("get-serialno").stdout.decode("ascii").strip()
    team.device_id(serial)
    phone.transport[:] = ["-s", serial]
    if (phone.shell("getprop", "ro.product.device"), phone.shell("getprop", "ro.product.model")) != ("shamu", "Nexus 6"):
        raise ValueError("Connect one authorized Nexus 6 using a USB data cable.")
    before = phone.installed_hash()
    if before == expected:
        return
    if before is not None:
        phone.wait_idle(sys.stdin.isatty())
    print("Installing the verified desktop-speech diagnostic app.", flush=True)
    flags = ["-r"] if before is not None else []
    try:
        phone.adb("install", *flags, str(apk), timeout=120)
    except subprocess.CalledProcessError as exc:
        detail = b" ".join((exc.stdout or b"", exc.stderr or b"")).decode("utf-8", "replace").strip()
        if "UPDATE_INCOMPATIBLE" in detail or "VERSION_DOWNGRADE" in detail:
            raise RuntimeError("Android rejected the in-place update. Rebuild using the installed app's "
                               "signing key and an equal or higher version code. The installed app and "
                               "its data are still on the phone. " + detail) from exc
        raise RuntimeError("Android could not install the diagnostic APK. " + detail) from exc
    if phone.installed_hash() != expected:
        raise ValueError("The installed diagnostic APK did not match the verified build.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-only", action="store_true",
                        help="verify the kit, prepare offline speech and test model loading without a phone")
    args = parser.parse_args()
    if os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 8 or platform.machine().upper() not in ("AMD64", "X86_64"):
        parser.error("Use 64-bit Python on x64 Windows for the included Vosk runtime.")
    apk, expected = usb_apk()
    print("Preparing local speech recognition on Windows.", flush=True)
    interpreter, env = speech_environment(apk)
    if args.prepare_only:
        probe = ("from desktop_asr import DesktopASR; a=DesktopASR(); "
                 "print(f'Desktop recognizer ready: {a.backend} (load {a.load_ms} ms).'); a.close()")
        return subprocess.call([interpreter, "-B", "-c", probe], cwd=DEMO, env=env)
    adb = find_adb()
    # Shared phone helpers resolve adb on PATH. Use the same binary as the dashboard.
    os.environ["PATH"] = str(Path(adb).parent) + os.pathsep + os.environ.get("PATH", "")
    print("Checking the USB phone. Unlock it and allow USB debugging if prompted.", flush=True)
    ensure_phone(apk, expected)
    phone.adb("shell", "am", "start", "-n", team.PACKAGE + "/" + phone.DEMO + ".ProbeActivity")
    print("Wait for the dashboard to be ready. On the phone tap USB demo (Windows speech).\n"
          "Speak after one pulse. Two pulses accept the recording. Turn the screen face down "
          "before the two pulses to discard it.\nPress Ctrl+C in this window to stop the dashboard.", flush=True)
    return subprocess.call([interpreter, "-B", "-u", str(DEMO / "host.py"), "--diagnostic", "--open",
                            "--port", "0", "--adb", adb], env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b"").decode("utf-8", "replace").strip()
        sys.exit("USB command failed. " + (detail or str(exc)))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        pass
