"""Compare two Vosk models on the same WAVs on 64-bit Windows (Python 3.9+).

Run without arguments after downloading the official Windows wheel and lgraph
ZIP to Downloads, or pass --fetch to download them into .runtime/asr-eval.
--prepare creates only the two controlled WAVs and prints their provenance.
--wav FILE --reference TEXT [--name Alex --time-phrase "ten minutes"] adds
a labelled WAV. All WAVs must be mono, 16 kHz, signed 16-bit PCM.
--saved-trial --reference TEXT compares only the take manually saved by the
diagnostic app on the USB Nexus 6. Without a reference, prompt interactively.
"""

import team_files as team
import argparse
import ctypes as c
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
import wave
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".runtime" / "asr-eval"
DOWNLOADS = Path.home() / "Downloads"
SMALL = "vosk-model-small-en-us-0.15"
LGRAPH = "vosk-model-en-us-0.22-lgraph"
LGRAPH_HASH = "d9838b4aaa82a75c4a17f5aca300eaca129aaab2a7cbf951bafbb500eb9c4334"
WHEEL = "vosk-0.3.45-py3-none-win_amd64.whl"
WHEEL_URL = "https://files.pythonhosted.org/packages/c0/4c/deb0861f7da9696f8a255f1731bb73e9412cca29c4b3888a3fcb2a930a59/" + WHEEL
CANDIDATE_URL = "https://alphacephei.com/vosk/models/" + LGRAPH + ".zip"
WHEEL_HASH = "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac"
BASE_HASH = "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"
FIXTURE_HASH = "b2d77119deef0e1311cfa16ee4f2acd94433b9894978c59ae3913828773f98aa"
COMMAND = "Email Alex that I will be ten minutes late."


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def tokens(text):
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", text.lower())


def score(reference, transcript, slots):
    ref, hyp = tokens(reference), tokens(transcript)
    if not ref:
        raise ValueError("Expected a nonempty English reference")
    prev = list(range(len(hyp) + 1))
    for i, word in enumerate(ref, 1):
        row = [i]
        for j, other in enumerate(hyp, 1):
            row.append(min(prev[j] + 1, row[-1] + 1, prev[j - 1] + (word != other)))
        prev = row
    hits = {}
    for key, phrase in slots.items():
        expected = tokens(phrase)
        if not expected or not any(ref[j:j + len(expected)] == expected for j in range(len(ref))):
            raise ValueError(f"{key} phrase must occur in the reference: {phrase!r}")
        hits[key] = any(hyp[j:j + len(expected)] == expected for j in range(len(hyp)))
    return dict(word_errors=prev[-1], reference_words=len(ref), wer=prev[-1] / len(ref), slot_hits=hits)


def audio(path):
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth(), wav.getcomptype()) != (1, 16000, 2, "NONE"):
            raise ValueError(f"Expected a 16 kHz mono PCM16 WAV: {path}")
        frames = wav.getnframes()
        pcm = wav.readframes(frames)
        if not frames or len(pcm) != frames * 2:
            raise ValueError(f"Empty or incomplete PCM data: {path}")
        return pcm


def baseline_model(apk):
    base = WORK / (SMALL + ".zip")
    if not base.exists() or digest(base) != BASE_HASH:
        with ZipFile(apk) as archive:
            model_bytes = archive.read("assets/model.zip")
        if hashlib.sha256(model_bytes).hexdigest() != BASE_HASH:
            raise ValueError("Unexpected APK baseline model")
        base.write_bytes(model_bytes)
    return base


def prepare(apk, args):
    WORK.mkdir(parents=True, exist_ok=True)
    with ZipFile(apk) as archive:
        pcm = archive.read("assets/fixture.pcm")
        if hashlib.sha256(pcm).hexdigest() != FIXTURE_HASH:
            raise ValueError("Unexpected APK test fixture")
    base_zip = baseline_model(apk)
    digits = WORK / "upstream-digits.wav"
    with wave.open(str(digits), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    command = WORK / "synthetic-zira-command.wav"
    if not command.exists():
        # Always use the same named voice; fail visibly rather than mislabel another voice.
        script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)
try {
    $s.SelectVoice('Microsoft Zira Desktop')
    $s.SetOutputToWaveFile($env:ASR_COMMAND_WAV, $fmt)
    $s.Speak($env:ASR_COMMAND_REFERENCE)
} finally { $s.Dispose() }
"""
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            staged = Path(tmp) / "speech.wav"
            env = dict(os.environ, ASR_COMMAND_WAV=str(staged), ASR_COMMAND_REFERENCE=COMMAND)
            bundled_shell = Path(sys.executable).resolve().parents[1] / "native/powershell/pwsh.exe"
            shell = shutil.which("pwsh.exe") or (str(bundled_shell) if bundled_shell.is_file() else "powershell.exe")
            subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script], env=env, check=True)
            audio(staged)
            staged.replace(command)
    clips = [dict(label="upstream Vosk example, first 3.5 seconds", path=str(digits),
                  reference="one zero zero zero one", slots={}),
             dict(label="Microsoft Zira Desktop, synthetic English", path=str(command),
                  reference=COMMAND, slots=dict(name="Alex", time="ten minutes late"))]
    if args.wav:
        clips.append(dict(label="provided labelled WAV", path=str(args.wav.resolve()),
                          reference=args.reference, slots={k: v for k, v in
                          (("name", args.name), ("time", args.time_phrase)) if v}))
    for clip in clips:
        data = audio(Path(clip["path"]))
        score(clip["reference"], "", clip["slots"])
        clip.update(seconds=len(data) / 32000, pcm_sha256=hashlib.sha256(data).hexdigest())
    return base_zip, clips


def saved_trial_prompt(args):
    print("Windows will compare both models on the latest WAV you saved in the diagnostic app.")
    print("Windows keeps transcripts and scores and deletes the temporary audio.")
    print("Confirm the reference sentence: " + COMMAND)
    while True:
        choice = input("Press Enter for Alex, or type the name you spoke. Keep the other words unchanged. Q exits. ").strip()
        if choice.lower() == "q":
            raise SystemExit(0)
        if not choice or re.fullmatch(r"[A-Za-z]{1,24}", choice):
            args.name = choice or "Alex"
            args.reference = COMMAND.replace("Alex", args.name)
            args.time_phrase = "ten minutes late"
            return
        print("Enter one English name, up to 24 letters.")


def read_saved_trial():
    # Reuse the phone benchmark's pinned transport and diagnostic-APK check,
    # without installing, launching, recording or starting instrumentation.
    import compare_nexus_asr as phone

    phone.transport[:] = ["-d"]
    serial = phone.adb("get-serialno").stdout.decode("ascii").strip()
    team.check_observer(serial)
    phone.transport[:] = ["-s", serial]
    if (phone.shell("getprop", "ro.product.device") != "shamu"
            or phone.shell("getprop", "ro.product.model") != "Nexus 6"):
        raise ValueError("Expected the USB Nexus 6.")
    local_hash = digest(phone.DEFAULT_APK)
    team.check_build(phone.DEFAULT_APK, local_hash)
    if phone.installed_hash() != local_hash:
        raise ValueError("The installed diagnostic APK does not match this copy.")
    # Use the same bounded, binary ADB file transfer as the three-take test.
    # This entry point explicitly requests the latest already-saved sample.
    import quick_voice_trials as quick
    data = quick.capture(quick.stamp(), full_wav=True)
    if data is None:
        raise ValueError("No complete WAV found. In Diagnostic voice trial, tap Save WAV and retry.")
    return data


def artifact(filename, url, fetch, expected_hash=None):
    for path in (WORK / filename, DOWNLOADS / filename):
        if path.is_file():
            if expected_hash and digest(path) != expected_hash:
                raise ValueError(f"SHA-256 mismatch: {path}")
            return path
    if not fetch:
        raise FileNotFoundError(f"Missing {filename}. Supply it in Downloads or rerun with --fetch.")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        staged = Path(tmp) / filename
        with urlopen(url, timeout=30) as src, staged.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        if expected_hash and digest(staged) != expected_hash:
            raise ValueError(f"SHA-256 mismatch: {filename}")
        with ZipFile(staged) as archive:
            if not archive.namelist():
                raise ValueError(f"Empty archive: {filename}")
        return staged.replace(WORK / filename)


def unpack(path, name):
    """Keep a complete cache per archive, publishing only after extraction."""
    out = WORK / (name + "-" + digest(path)[:16])
    if not out.is_dir():
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            staged = Path(tmp) / "data"
            staged.mkdir()
            with ZipFile(path) as archive:
                archive.extractall(staged)
            try:
                staged.rename(out)
            except FileExistsError:
                if not out.is_dir():
                    raise
    return out


def bind_vosk(dll):
    api = c.CDLL(str(dll))
    ptr, string = c.c_void_p, c.c_char_p
    signatures = {
        "set_log_level": (None, [c.c_int]),
        "model_new": (ptr, [string]), "model_free": (None, [ptr]),
        "recognizer_new": (ptr, [ptr, c.c_float]), "recognizer_free": (None, [ptr]),
        "recognizer_accept_waveform": (c.c_int, [ptr, string, c.c_int]),
        "recognizer_result": (string, [ptr]), "recognizer_final_result": (string, [ptr]),
    }
    for name, (result, args) in signatures.items():
        fn = getattr(api, "vosk_" + name)
        fn.argtypes, fn.restype = args, result
    api.vosk_set_log_level(-1)
    return api


def peak_working_set_mib():
    class Counters(c.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD),
                    ("peak_working_set", c.c_size_t), ("other", c.c_size_t * 7)]
    info = Counters()
    info.cb = c.sizeof(info)
    get_process = c.windll.kernel32.GetCurrentProcess
    get_process.restype = wintypes.HANDLE
    query = c.windll.psapi.GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, c.POINTER(Counters), wintypes.DWORD]
    if not query(get_process(), c.byref(info), info.cb):
        raise OSError("GetProcessMemoryInfo failed")
    return round(info.peak_working_set / 1048576, 1)


def decode(api, model, pcm, recognizer=None):
    """Decode one clip, taking ownership of an optional fresh, prepared recognizer."""
    start = time.perf_counter()
    cpu_start = time.process_time()
    if recognizer is None:
        recognizer = api.vosk_recognizer_new(model, 16000.0)
    if not recognizer:
        raise RuntimeError("Vosk could not initialize a recognizer")
    ready = time.perf_counter()
    pieces = []
    try:
        for offset in range(0, len(pcm), 640):
            frame = pcm[offset:offset + 640]
            state = api.vosk_recognizer_accept_waveform(recognizer, frame, len(frame))
            if state < 0:
                raise RuntimeError("Vosk decode failed")
            if state:
                pieces.append(json.loads(api.vosk_recognizer_result(recognizer))["text"])
        pieces.append(json.loads(api.vosk_recognizer_final_result(recognizer))["text"])
    finally:
        api.vosk_recognizer_free(recognizer)
    elapsed = time.perf_counter() - start
    return dict(text=" ".join(p for p in pieces if p),
                recognizer_init_ms=round(1000 * (ready - start), 1),
                decode_ms=round(1000 * elapsed, 1),
                process_cpu_ms=round(1000 * (time.process_time() - cpu_start), 1),
                rtf=round(elapsed / (len(pcm) / 32000), 4))


def run_worker(spec):
    dll, model_path = Path(spec["dll"]), Path(spec["model"])
    with os.add_dll_directory(str(dll.parent)):
        api = bind_vosk(dll)
        before = peak_working_set_mib()
        start = time.perf_counter()
        model = api.vosk_model_new(str(model_path).encode("utf-8"))
        if not model:
            raise RuntimeError(f"Vosk could not load {model_path}")
        try:
            report = dict(model=model_path.name, load_ms=round(1000 * (time.perf_counter()-start), 1),
                          peak_before_model_mib=before, clips=[])
            for clip in spec["clips"]:
                pcm = audio(Path(clip["path"]))
                if hashlib.sha256(pcm).hexdigest() != clip["pcm_sha256"]:
                    raise ValueError("WAV changed between setup and evaluation")
                trials = [decode(api, model, pcm) for _ in range(spec["repeats"])]
                for trial in trials:
                    trial.update(score(clip["reference"], trial["text"], clip["slots"]))
                report["clips"].append(dict(clip=clip["label"], trials=trials,
                    median_decode_ms=statistics.median(t["decode_ms"] for t in trials)))
            report["process_peak_working_set_mib"] = peak_working_set_mib()
            return report
        finally:
            api.vosk_model_free(model)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apk", type=Path, default=team.default_apk())
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--repeats", type=int)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--wav", type=Path)
    source.add_argument("--saved-trial", action="store_true")
    parser.add_argument("--reference")
    parser.add_argument("--name")
    parser.add_argument("--time-phrase")
    args = parser.parse_args()
    if args.repeats is None:
        args.repeats = 1 if args.saved_trial else 3
    if not 1 <= args.repeats <= 100:
        parser.error("Use 1-100 repeats.")
    if args.saved_trial:
        if args.prepare:
            parser.error("--prepare cannot read a saved trial.")
        if args.reference is None and not args.name and not args.time_phrase and sys.stdin.isatty():
            saved_trial_prompt(args)
        if not args.reference:
            parser.error("--saved-trial needs an English --reference.")
        slots = {k: v for k, v in (("name", args.name), ("time", args.time_phrase)) if v}
        score(args.reference, "", slots)
        WORK.mkdir(parents=True, exist_ok=True)
        base = baseline_model(args.apk)
        with tempfile.TemporaryDirectory(prefix="nexus6-saved-trial-") as directory:
            staged = Path(directory) / "trial.wav"
            staged.write_bytes(read_saved_trial())
            pcm = audio(staged)
            if staged.stat().st_size != 44 + len(pcm):
                raise ValueError("Unexpected diagnostic WAV length")
            clip = dict(label="manually saved Nexus 6 diagnostic trial", path=str(staged),
                        reference=args.reference, slots=slots, seconds=len(pcm) / 32000,
                        pcm_sha256=hashlib.sha256(pcm).hexdigest())
            compare(args, base, [clip])
        return
    if bool(args.wav) != bool(args.reference) or ((args.name or args.time_phrase) and not args.wav):
        parser.error("A custom WAV and reference go together; optional slots describe that WAV.")
    base, clips = prepare(args.apk, args)
    if args.prepare:
        print(json.dumps(clips, indent=2))
        return
    compare(args, base, clips)


def compare(args, base, clips):
    if os.name != "nt" or c.sizeof(c.c_void_p) != 8 or platform.machine().upper() not in ("AMD64", "X86_64"):
        raise RuntimeError("The selected official Vosk wheel requires Windows x86-64 Python")
    wheel = artifact(WHEEL, WHEEL_URL, args.fetch, WHEEL_HASH)
    candidate = artifact(LGRAPH + ".zip", CANDIDATE_URL, args.fetch, LGRAPH_HASH)
    dll = unpack(wheel, "vosk-win64") / "vosk" / "libvosk.dll"
    report = dict(platform=platform.platform(), architecture=platform.machine(), runtime="vosk-win64 0.3.45",
                  measurement="Windows host; independent process per model; 20 ms frames fed at maximum speed. Decode includes recognizer initialization and finalization; model load excludes archive extraction. File cache uncontrolled. Peak working set covers the whole worker; no VAD, USB, notification, phone energy or phone memory measured.",
                  clips=clips, models=[])
    for archive, name in ((base, SMALL), (candidate, LGRAPH)):
        model = unpack(archive, name) / name
        spec = dict(model=str(model), dll=str(dll), clips=clips, repeats=args.repeats)
        child = subprocess.run([sys.executable, "-B", __file__, "--worker"], input=json.dumps(spec),
                               text=True, stdout=subprocess.PIPE, check=True)
        result = json.loads(child.stdout)
        result["model_zip_sha256"] = digest(archive)
        result["model_zip_bytes"] = archive.stat().st_size
        report["models"].append(result)
    report["clips"] = [{k: v for k, v in clip.items() if k != "path"} for clip in clips]
    prefix = "windows-vosk-"
    if args.saved_trial:
        prefix = "windows-saved-trial-"
        for model in report["models"]:
            trial = model["clips"][0]["trials"][0]
            print(f"{model['model']}  {trial['text']}  WER {trial['wer']:.1%}  {trial['slot_hits']}")
    with tempfile.NamedTemporaryFile("w", dir=WORK, prefix=prefix, suffix=".tmp",
                                     encoding="utf-8", delete=False) as out:
        json.dump(report, out, indent=2)
    destination = Path(out.name).with_suffix(".json")
    Path(out.name).replace(destination)
    print(destination)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--worker"]:
            print(json.dumps(run_worker(json.load(sys.stdin))))
        else:
            main()
    except (OSError, ValueError, RuntimeError, EOFError, wave.Error, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
