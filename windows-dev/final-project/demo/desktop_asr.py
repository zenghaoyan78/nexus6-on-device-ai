"""Warm offline recognition of confirmed 16 kHz mono PCM16 turns."""

from array import array
from concurrent.futures import ThreadPoolExecutor
import math
import os
from pathlib import Path
import sys
import threading
import time


RATE = 16000
TEAM = Path(__file__).resolve().parents[3]
SMALL = "vosk-model-small-en-us-0.15"


def _setting(explicit, name, default=None):
    return explicit if explicit is not None else os.environ.get(name, default)


def _vosk_assets(model_path, library_path):
    # The English kit and its parent development workspace can share the
    # hash-verified assets prepared by the Windows benchmark or demo launcher.
    for root in (TEAM, TEAM.parent):
        cache = root / ".runtime" / "asr-eval"
        candidate = cache / (SMALL + "-30f26242c4eb449f") / SMALL
        if not model_path and (candidate / "am" / "final.mdl").is_file():
            model_path = candidate
        candidate = cache / "vosk-win64-6994ddc68556c7e5" / "vosk" / "libvosk.dll"
        if not library_path and candidate.is_file():
            library_path = candidate
    if not model_path or not (Path(model_path) / "am" / "final.mdl").is_file():
        raise RuntimeError("Vosk model is missing. Prepare the USB speech demo or set NEXUS_VOSK_MODEL.")
    if not library_path or not Path(library_path).is_file():
        raise RuntimeError("Vosk runtime is missing. Prepare the USB speech demo or set NEXUS_VOSK_LIBRARY.")
    return Path(model_path).resolve(), Path(library_path).resolve()


def _highpass(pcm, automatic):
    # One-pole 100 Hz DC/rumble rejection. Only alter the automatic path
    # when the filter removes substantial energy from this particular turn.
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    coefficient = math.exp(-2 * math.pi * 100 / RATE)
    step = 1 - coefficient
    if automatic:
        # Most turns bypass. Avoid rounding/writing an entire filtered buffer
        # before deciding that the original signal should be retained.
        low = total_energy = filtered_energy = 0.0
        for sample in samples:
            low += step * (sample - low)
            high = sample - low
            total_energy += sample * sample
            filtered_energy += high * high
        if filtered_energy >= 0.65 * total_energy:
            return pcm, "raw"
    low = 0.0
    for i, sample in enumerate(samples):
        low += step * (sample - low)
        value = sample - low
        samples[i] = max(-32768, min(32767, round(value)))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes(), "highpass"


def _spectral(pcm):
    """Mild stationary-noise reduction with 25 ms frames and a gain floor."""
    try:
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("Spectral denoising requires NumPy.") from exc
    signal = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    size, hop = 400, 160
    window = np.sqrt(np.hanning(size)).astype(np.float32)
    padded = np.pad(signal, (size, size))
    frames = np.lib.stride_tricks.sliding_window_view(padded, size)[::hop]
    spectrum = np.fft.rfft(frames * window, axis=1)
    power = np.square(np.abs(spectrum))
    interior = power[3:-3]
    if len(interior) < 10:
        return pcm
    quiet_frames = interior.mean(axis=1)
    background = interior[quiet_frames <= np.quantile(quiet_frames, 0.20)]
    noise = np.median(background, axis=0)
    gain = np.maximum(0.30, np.sqrt(np.maximum(0.0, 1.0 - noise / np.maximum(power, 1e-8))))
    restored = np.fft.irfft(spectrum * gain, n=size, axis=1) * window
    result = np.zeros(len(padded))
    weight = np.zeros(len(padded))
    for i, frame in enumerate(restored):
        start = i * hop
        result[start:start + size] += frame
        weight[start:start + size] += window * window
    result = (result / np.maximum(weight, 1e-8))[size:size + len(signal)]
    return np.clip(np.rint(result), -32768, 32767).astype("<i2").tobytes()


class DesktopASR:
    """A process-local model, with a fresh recognition context for each turn."""

    def __init__(self, backend=None, denoise=None, model_path=None, vosk_model=None,
                 vosk_library=None, device=None):
        start = time.perf_counter()
        backend = _setting(backend, "NEXUS_ASR_BACKEND", "auto")
        self.denoise = _setting(denoise, "NEXUS_ASR_DENOISE", "auto")
        model_path = _setting(model_path, "NEXUS_WHISPER_MODEL")
        if backend not in ("auto", "vosk", "whisper"):
            raise ValueError("Choose auto, vosk or whisper for the speech backend.")
        if self.denoise not in ("auto", "raw", "highpass", "spectral"):
            raise ValueError("Choose auto, raw, highpass or spectral for denoising.")
        self.backend = ("whisper" if model_path else "vosk") if backend == "auto" else backend
        self._lock = threading.RLock()
        self._model = None
        self._dll_search = None
        self._allocator = None
        self._next = None
        self.fallback_reason = ""
        self._allow_fallback = backend == "auto"
        self._vosk_model = _setting(vosk_model, "NEXUS_VOSK_MODEL")
        self._vosk_library = _setting(vosk_library, "NEXUS_VOSK_LIBRARY")
        if self.denoise == "spectral":
            # Import NumPy and initialise its FFT implementation before the first turn.
            _spectral(bytes(RATE * 2 // 4))
        if self.backend == "whisper":
            device = _setting(device, "NEXUS_WHISPER_DEVICE", "cpu")
            if device not in ("cpu", "cuda"):
                raise ValueError("Choose cpu or cuda for the Whisper device.")
            try:
                from faster_whisper import WhisperModel
                self._model = WhisperModel(str(model_path or "small.en"), device=device,
                                           compute_type="float16" if device == "cuda" else "int8",
                                           local_files_only=True)
            except (ImportError, RuntimeError, OSError, ValueError) as exc:
                if not self._allow_fallback:
                    raise RuntimeError("Cannot initialize local faster-whisper. Install faster-whisper and "
                                       "prepare a local English model, or select the Vosk backend.") from exc
                self._fallback()
        else:
            self._open_vosk()
        self.load_ms = round(1000 * (time.perf_counter() - start), 1)

    def _open_vosk(self):
        model, library = _vosk_assets(self._vosk_model, self._vosk_library)
        tests_dir = str(TEAM / "windows-tests")
        if tests_dir not in sys.path:
            sys.path.insert(0, tests_dir)
        # Reuse typed native bindings and full-utterance decode from the Windows A/B harness.
        from compare_asr_models import bind_vosk, decode
        self._decode_vosk = decode
        if os.name == "nt":
            self._dll_search = os.add_dll_directory(str(library.parent))
        try:
            self._api = bind_vosk(library)
            self._model = self._api.vosk_model_new(str(model).encode("utf-8"))
            if not self._model:
                raise RuntimeError("Vosk could not load " + str(model))
            self._allocator = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vosk-prepare")
            self._next = self._allocator.submit(self._new_recognizer)
            self._next.result()
        except (OSError, RuntimeError):
            self.close()
            raise

    def _fallback(self):
        self._model = None
        self.backend = "vosk"
        self.fallback_reason = "Local Whisper was unavailable. Using Vosk."
        self._open_vosk()

    def _whisper_text(self, pcm):
        import numpy as np
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        segments, _ = self._model.transcribe(samples, language="en", beam_size=1,
                                              temperature=0.0, condition_on_previous_text=False,
                                              without_timestamps=True)
        return " ".join(segment.text.strip() for segment in segments).strip()

    def _new_recognizer(self):
        recognizer = self._api.vosk_recognizer_new(self._model, float(RATE))
        if not recognizer:
            raise RuntimeError("Vosk could not prepare a new recognition context.")
        return recognizer

    def transcribe(self, pcm):
        if not isinstance(pcm, bytes) or not 0 < len(pcm) <= RATE * 2 * 10 or len(pcm) % 2:
            raise ValueError("Expected up to ten seconds of 16 kHz signed little-endian mono PCM16.")
        with self._lock:
            if self._model is None:
                raise RuntimeError("Speech backend is closed.")
            started = time.perf_counter()
            applied = self.denoise
            if applied in ("highpass", "auto"):
                pcm, applied = _highpass(pcm, applied == "auto")
            elif applied == "spectral":
                pcm = _spectral(pcm)
            prepared = time.perf_counter()
            if self.backend == "whisper":
                try:
                    transcript = self._whisper_text(pcm)
                except (ImportError, RuntimeError, OSError) as exc:
                    if not self._allow_fallback:
                        raise RuntimeError("Local Whisper inference failed.") from exc
                    # CUDA dependencies can fail on first real inference. Retry
                    # the same accepted turn locally and report the actual engine.
                    self._fallback()
            if self.backend == "vosk":
                # The previous turn prepared this context in idle time. Always
                # start fresh so speaker adaptation and words cannot cross turns.
                try:
                    context = self._next.result()
                    transcript = self._decode_vosk(self._api, self._model, pcm, context)["text"]
                finally:
                    self._next = self._allocator.submit(self._new_recognizer)
            return dict(text=transcript, backend=self.backend, denoise=applied,
                        preprocess_ms=round(1000 * (prepared - started), 1),
                        decode_ms=round(1000 * (time.perf_counter() - prepared), 1))

    def close(self):
        with self._lock:
            if self._allocator is not None:
                self._allocator.shutdown(wait=True)
                self._allocator = None
                if self._next is not None and self._next.exception() is None:
                    self._api.vosk_recognizer_free(self._next.result())
                self._next = None
            if self._model is not None and self.backend == "vosk":
                self._api.vosk_model_free(self._model)
            self._model = None
            if self._dll_search is not None:
                self._dll_search.close()
                self._dll_search = None
