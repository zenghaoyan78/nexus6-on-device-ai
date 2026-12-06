"""Prepare a local English Whisper installation for the Windows USB demo."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import wave
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime" / "whisper"
VENV = RUNTIME / "venv"
PYTHON = VENV / "Scripts" / "python.exe"
MODEL = RUNTIME / "small.en"
READY = RUNTIME / "ready.json"
MODEL_ID = "Systran/faster-whisper-small.en"
REVISION = "d1d751a5f8271d482d14ca55d9e2deeebbae577f"
WEIGHT_SHA = "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a"
FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
PACKAGE = "faster-whisper==1.2.1"
CUDA_PACKAGES = ("nvidia-cublas-cu12==12.4.5.8", "nvidia-cudnn-cu12==9.1.0.70",
                 "nvidia-cuda-runtime-cu12==12.4.127")


class SpeechMismatch(ValueError):
    """The engine ran, but its public test transcription did not match."""


def cuda_environment(env, venv=VENV):
    """Expose the venv's CUDA DLLs only to the launched Windows process."""
    vendor = venv / "Lib/site-packages/nvidia"
    dirs = [str(path) for path in sorted(vendor.glob("*/bin")) if path.is_dir()]
    result = dict(env)
    if dirs:
        result["PATH"] = os.pathsep.join(dirs + [result.get("PATH", "")])
    return result


def install_packages(*packages):
    subprocess.run([str(PYTHON), "-m", "pip", "install", "--only-binary=:all:",
                    "--index-url", "https://pypi.org/simple", "--disable-pip-version-check",
                    "--retries", "1", "--timeout", "20", *packages], check=True)


def fetch_model():
    from huggingface_hub import snapshot_download

    snapshot_download(repo_id=MODEL_ID, revision=REVISION, local_dir=MODEL,
                      allow_patterns=list(FILES), token=False)


def verify_model():
    for name in FILES:
        if not (MODEL / name).is_file():
            raise ValueError(f"Missing model file: {name}")
    digest = hashlib.sha256()
    with (MODEL / "model.bin").open("rb") as stream:
        for chunk in iter(lambda: stream.read(2**20), b""):
            digest.update(chunk)
    if digest.hexdigest() != WEIGHT_SHA:
        raise ValueError("Whisper weights failed their published SHA-256 check.")


def public_fixture(fetch=False):
    from compare_asr_models import FIXTURE_HASH
    from team_files import default_apk

    if default_apk().is_file():
        with zipfile.ZipFile(default_apk()) as apk:
            pcm = apk.read("assets/fixture.pcm")
    else:
        # Source checkouts can obtain the identical public sample without an APK.
        sys.path.insert(0, str(ROOT / "windows-dev/final-project/scripts"))
        import build_probe
        wav_file = build_probe.DEPS / "test.wav"
        if fetch:
            build_probe.DEPS.mkdir(parents=True, exist_ok=True)
            wav_file = build_probe.dependency("test.wav")
        with wave.open(str(wav_file), "rb") as recording:
            pcm = recording.readframes(56000)
    if hashlib.sha256(pcm).hexdigest() != FIXTURE_HASH:
        raise ValueError("The public speech fixture failed its SHA-256 check.")
    return pcm


def smoke_test(device):
    sys.path.insert(0, str(ROOT / "windows-dev/final-project/demo"))
    from desktop_asr import DesktopASR

    pcm = public_fixture()
    engine = DesktopASR(backend="whisper", model_path=str(MODEL), device=device, denoise="raw")
    try:
        text = engine.transcribe(pcm)["text"]
    finally:
        engine.close()
    print("Public digit recording:", text, flush=True)
    words = {"one": "1", "zero": "0", "oh": "0", "o": "0"}
    digits = "".join(words.get(w, w) for w in re.findall(r"[a-z]+|[0-9]+", text.lower()))
    if digits != "10001":
        raise SpeechMismatch("Speech smoke test expected one zero zero zero one.")
    record = {"model": MODEL_ID, "revision": REVISION, "package": PACKAGE,
              "device": device, "verified": "public_digits", "checked_at": int(time.time())}
    temporary = READY.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    temporary.replace(READY)


def setup(device, check_only, with_cuda=False):
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise ValueError("Use 64-bit Windows Python 3.9 or newer.")
    # The normal launcher only trusts a completed installation. An unsuccessful
    # download, corrupt replacement or failed retest must not keep an old pass.
    READY.unlink(missing_ok=True)
    public_fixture(fetch=not check_only)
    if not check_only:
        RUNTIME.mkdir(parents=True, exist_ok=True)
        if not PYTHON.is_file():
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
        install_packages(PACKAGE)
        subprocess.run([str(PYTHON), "-B", __file__, "--fetch"], check=True)
    verify_model()
    environment = dict(os.environ, HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    devices = ["cuda", "cpu"] if device == "auto" else [device]
    for selected in devices:
        command = [str(PYTHON), "-B", __file__, "--verify", "--device", selected]
        result = subprocess.run(command, env=cuda_environment(environment))
        if (result.returncode not in (0, 2) and selected == "cuda" and with_cuda and not check_only
                and shutil.which("nvidia-smi")):
            print("Preparing NVIDIA CUDA 12 and cuDNN 9 in the demo environment "
                  "(about 1 GB from PyPI).", flush=True)
            try:
                install_packages(*CUDA_PACKAGES)
            except subprocess.CalledProcessError:
                print("NVIDIA runtime download failed.", flush=True)
            else:
                result = subprocess.run(command, env=cuda_environment(environment))
        if not result.returncode:
            print(f"Whisper small.en is ready on {selected.upper()}. Start the USB desktop demo.")
            return
        if selected == "cuda" and device == "auto":
            print("CUDA did not pass the speech check. Trying CPU INT8.", flush=True)
    raise RuntimeError("Whisper did not pass the offline speech check.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto",
                        help="auto tries CUDA, then CPU in a fresh process")
    parser.add_argument("--check-only", action="store_true", help="retest installed files offline")
    parser.add_argument("--with-cuda", action="store_true",
                        help="on NVIDIA Windows PCs, fetch optional CUDA libraries if the first GPU test fails")
    parser.add_argument("--verify", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--fetch", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.fetch:
            fetch_model()
        elif args.verify:
            smoke_test(args.device)
        else:
            setup(args.device, args.check_only, args.with_cuda)
    except SpeechMismatch as exc:
        print(f"Whisper speech check failed: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RuntimeError, ImportError, KeyError,
            zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        print(f"Whisper setup failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
