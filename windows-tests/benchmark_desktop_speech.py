"""Paired offline speech and draft benchmark with reproducible synthetic interference.

Run --help for model paths. --prepare-only generates the synthetic fixtures.
The optional --name-panel accepts the previous project's synthetic voice panel.
The script reads synthetic fixtures and the public digits fixture only.
"""
import argparse
from array import array
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import statistics
import subprocess
import sys
import time
from zipfile import ZipFile

from compare_asr_models import FIXTURE_HASH, audio, score


TEAM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TEAM / "windows-dev/final-project/demo"))
from drafts import generate_draft

RATE = 16_000
SYNTH = (
    ("email-alex", "Email Alex that I will be ten minutes late.", "Alex", "ten minutes", "email"),
    ("call-morgan", "Remind me to call Morgan tomorrow at five.", "Morgan", "tomorrow at five", "calendar"),
    ("meeting-jordan", "Schedule a meeting with Jordan at three thirty.", "Jordan", "three thirty", "calendar"),
    ("note", "Take a note about the blue folder.", "", "", "note"),
    ("email-taylor", "Email Taylor that we can meet on Thursday morning.", "Taylor", "Thursday morning", "email"),
    ("minutes", "Remind me to check the oven in fifteen minutes.", "", "fifteen minutes", "calendar"),
    ("note-sam", "Write down that Sam borrowed the red cable.", "Sam", "", "note"),
    ("calendar", "Add a meeting with Maya next Tuesday at nine.", "Maya", "next Tuesday at nine", "calendar"),
)
PANEL = (("David", "Jordan"), ("Mark", "Sam"), ("Zira", "Morgan"))
PROFILES = ("clean", "fan-10dB", "fan-5dB", "speech-10dB", "speech-5dB")
DIGIT_WORDS = "zero one two three four five six seven eight nine".split()
NUMBERS = dict(enumerate(DIGIT_WORDS + "ten eleven twelve thirteen fourteen fifteen".split()))
NUMBERS[30] = "thirty"


def normalize(text, digits=False):
    """Treat case, punctuation and common spoken vs written quantities identically."""
    text = re.sub(r"\be-mail\b", "email", text, flags=re.I)
    def words(match):
        number = match[0]
        if digits:
            return " ".join(DIGIT_WORDS[int(d)] for d in number)
        return NUMBERS.get(int(number), number)
    return re.sub(r"\d+", words, text).replace(":", " ")


def make_synthetic(directory):
    directory.mkdir(parents=True, exist_ok=True)
    missing = [{"path": str(directory / (key + ".wav")), "text": sentence}
               for key, sentence, *_ in SYNTH if not (directory / (key + ".wav")).is_file()]
    if missing:
        script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)
try {
    $s.SelectVoice('Microsoft Zira Desktop')
    foreach ($clip in (ConvertFrom-Json $env:DEMO_TEST_SYNTH)) {
        $part = $clip.path + '.part'
        $s.SetOutputToWaveFile($part, $fmt)
        $s.Speak($clip.text)
        $s.SetOutputToNull()
        Move-Item -LiteralPath $part -Destination $clip.path -Force
    }
} finally { $s.Dispose() }
"""
        shell = shutil.which("pwsh.exe") or shutil.which("powershell.exe")
        if not shell:
            raise RuntimeError("Generate the Zira fixtures on Windows, then supply their folder with --fixtures.")
        subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                       env=dict(os.environ, DEMO_TEST_SYNTH=json.dumps(missing)), check=True)
    return {key: audio(directory / (key + ".wav")) for key, *_ in SYNTH}


def corpus(args):
    files = make_synthetic(args.fixtures)
    entries = [(key, files[key], ref, name, slot, intent) for key, ref, name, slot, intent in SYNTH]
    if args.digits:
        data = audio(args.digits)
    else:
        with ZipFile(args.apk) as package:
            data = package.read("assets/fixture.pcm")
    if hashlib.sha256(data).hexdigest() != FIXTURE_HASH:
        raise ValueError("Unexpected public digits fixture")
    entries.append(("public-digits", data, "one zero zero zero one", "", "", ""))
    if args.name_panel:
        for voice, name in PANEL:
            key = voice + "-" + name
            clip = audio(args.name_panel / (key + ".wav"))
            entries.append((key, clip, f"Email {name} that I will be ten minutes late.",
                            name, "ten minutes", "email"))
    return entries


def samples(pcm):
    data = array("h", pcm)
    if sys.byteorder != "little":
        data.byteswap()
    return data


def add_noise(pcm, noise, snr_db):
    signal = samples(pcm)
    # RMS over the complete clip, including naturally occurring silence.
    gain = (sum(x*x for x in signal) / sum(x*x for x in noise)) ** 0.5 * 10 ** (-snr_db / 20)
    values = [s + gain*n for s, n in zip(signal, noise)]
    # Scale both components together to preserve the specified SNR and avoid clipping.
    scale = min(1.0, 32760 / max(1, max(map(abs, values))))
    out = array("h", (round(x * scale) for x in values))
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def make_profiles(entries):
    out = []
    for idx, (key, pcm, *_) in enumerate(entries):
        n = len(pcm) // 2
        rng = random.Random(4501 + idx)
        phase = rng.random() * 2 * math.pi
        fan, drift = [], 0
        for j in range(n):
            white = rng.uniform(-1, 1)
            drift = .95 * drift + .05 * white
            angle = 2 * math.pi * 60 * j / RATE + phase
            fan.append(.62 * math.sin(angle) + .19 * math.sin(2*angle) + drift + .24 * white)
        # Equal-power competing synthetic voices, with offsets and different words
        # from the target. Each profile uses the identical mixture at both levels.
        candidates = [e for e in entries[:len(SYNTH)] if e[2] != entries[idx][2]]
        rivals = [samples(e[1]) for e in rng.sample(candidates, 2)]
        starts = [rng.randrange(len(r)) for r in rivals]
        powers = [(sum(x*x for x in r) / len(r))**0.5 for r in rivals]
        speech = [sum(r[(start+j) % len(r)]/power for r, start, power in zip(rivals, starts, powers))
                  for j in range(n)]
        variants = [pcm] + [add_noise(pcm, interferer, snr) for interferer in (fan, speech) for snr in (10, 5)]
        out.extend((idx, profile, mixed) for profile, mixed in zip(PROFILES, variants))
    random.Random(319).shuffle(out)
    return out


def summarize(rows):
    groups = {}
    for profile in PROFILES:
        subset = [r for r in rows if r["profile"] == profile]
        if not subset:
            continue
        times = sorted(r["process_ms"] for r in subset)
        errors = sum(r["word_errors"] for r in subset)
        words = sum(r["reference_words"] for r in subset)
        def rate(field):
            flags = [r[field] for r in subset if r[field] is not None]
            return [sum(flags), len(flags)]
        groups[profile] = dict(clips=len(subset), word_errors=errors, reference_words=words,
                               wer_pct=round(100*errors/words, 2), name_hits=rate("name_hit"),
                               time_hits=rate("time_hit"), draft_type_hits=rate("type_hit"),
                               exact=sum(r["word_errors"] == 0 for r in subset),
                               median_ms=round(statistics.median(times), 1),
                               p95_ms=times[math.ceil(.95*len(times))-1])
    return groups


def measure(args, entries, profiles, mode):
    from desktop_asr import DesktopASR
    start = time.perf_counter()
    engine = DesktopASR(backend=args.backend, denoise=mode, model_path=args.model_path,
                        vosk_model=args.vosk_model, vosk_library=args.vosk_library, device=args.device)
    init_ms = round(1000*(time.perf_counter()-start), 1)
    rows = []
    try:
        # Measure the first transcription separately. Do not score it as another utterance.
        first = time.perf_counter()
        engine.transcribe(entries[0][1])
        first_ms = round(1000*(time.perf_counter()-first), 1)
        for idx, profile, mixed in profiles:
            key, _, ref, name, slot, intent = entries[idx]
            if args.idle_ms:
                time.sleep(args.idle_ms / 1000)
            started = time.perf_counter()
            output = engine.transcribe(mixed)
            transcript = output["text"]
            draft = generate_draft(key, transcript) if transcript.strip() else {}
            elapsed_ms = round(1000*(time.perf_counter()-started), 1)
            slots = {k: s for k, s in (("name", name), ("time", slot)) if s}
            scored = score(normalize(ref), normalize(transcript, key == "public-digits"), slots)
            rows.append(dict(id=key, profile=profile, pcm_sha256=hashlib.sha256(mixed).hexdigest(),
                             text=transcript, backend=output["backend"], filter_applied=output["denoise"],
                             preprocess_ms=output.get("preprocess_ms"), decode_ms=output["decode_ms"],
                             process_ms=elapsed_ms, word_errors=scored["word_errors"],
                             reference_words=scored["reference_words"], name_hit=scored["slot_hits"].get("name"),
                             time_hit=scored["slot_hits"].get("time"), type_hit=(draft.get("type") == intent) if intent else None))
            if len(rows) % 12 == 0:
                print(f"{mode}: {len(rows)}/{len(profiles)} samples", flush=True)
    finally:
        engine.close()
    return dict(load_ms=init_ms, first_transcription_ms=first_ms, groups=summarize(rows), rows=rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fixtures", type=Path, default=TEAM / ".runtime/speech-benchmark")
    ap.add_argument("--prepare-only", action="store_true")
    ap.add_argument("--name-panel", type=Path)
    ap.add_argument("--digits", type=Path)
    ap.add_argument("--apk", type=Path, default=TEAM / "Nexus6Lab-Diagnostic.apk")
    ap.add_argument("--backend", choices=["vosk", "whisper", "auto"], default="vosk")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--model-path")
    ap.add_argument("--vosk-model")
    ap.add_argument("--vosk-library")
    ap.add_argument("--modes", nargs="+", choices=["raw", "highpass", "spectral", "auto"],
                    default=["raw", "highpass", "spectral", "auto"])
    ap.add_argument("--idle-ms", type=int, default=250,
                    help="Unmeasured idle time before each accepted turn, for recognizer preallocation.")
    ap.add_argument("--profiles", choices=PROFILES, nargs="+", default=list(PROFILES))
    ap.add_argument("--output", type=Path, default=TEAM / ".runtime/desktop-speech.json")
    args = ap.parse_args()
    entries = corpus(args)
    if args.prepare_only:
        print(f"{len(entries)} distinct labelled clips ready.")
        return
    profiles = [p for p in make_profiles(entries) if p[1] in args.profiles]
    if args.idle_ms < 0:
        ap.error("--idle-ms must be nonnegative")
    report = dict(schema=1, backend_requested=args.backend, device=args.device, idle_ms=args.idle_ms,
                  model=Path(args.vosk_model or args.model_path or "auto").name,
                  corpus=[dict(id=k, reference=ref, name=name, time=slot, draft_type=intent,
                               pcm_sha256=hashlib.sha256(pcm).hexdigest(), duration_s=len(pcm)/32000)
                          for k, pcm, ref, name, slot, intent in entries], modes={})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for mode in args.modes:
        report["modes"][mode] = measure(args, entries, profiles, mode)
        part = args.output.with_suffix(".json.part")
        part.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        part.replace(args.output)
        print(json.dumps(report["modes"][mode]["groups"]), flush=True)


if __name__ == "__main__":
    main()
