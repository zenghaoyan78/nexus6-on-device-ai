import math
import struct
import unittest
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

import desktop_asr


def tone(frequency):
    return b"".join(struct.pack("<h", round(4000 * math.sin(2 * math.pi * frequency * i / 16000)))
                    for i in range(8000))


class FiltersTest(unittest.TestCase):
    def test_rumble_filtered_only_when_present(self):
        rumble = tone(50)
        result, mode = desktop_asr._highpass(rumble, True)
        self.assertEqual("highpass", mode)
        self.assertEqual(len(rumble), len(result))
        samples = struct.unpack("<8000h", result)
        self.assertLess(max(samples[200:]), 2000)
        speech_band = tone(800)
        self.assertEqual((speech_band, "raw"), desktop_asr._highpass(speech_band, True))

    def test_silence_is_unchanged(self):
        silence = bytes(3200)
        self.assertEqual((silence, "raw"), desktop_asr._highpass(silence, True))


class ContextLifecycleTest(unittest.TestCase):
    def test_unavailable_explicit_whisper_fails_and_auto_uses_vosk(self):
        with patch.dict(sys.modules, {"faster_whisper": None}), \
             patch.object(desktop_asr.DesktopASR, "_open_vosk") as open_vosk:
            asr = desktop_asr.DesktopASR(backend="auto", model_path="local-model")
            self.assertEqual("vosk", asr.backend)
            open_vosk.assert_called_once()
            self.assertTrue(asr.fallback_reason)
            with self.assertRaisesRegex(RuntimeError, "initialize local"):
                desktop_asr.DesktopASR(backend="whisper", model_path="local-model")
            open_vosk.assert_called_once()

    def test_first_inference_failure_retries_same_buffer_with_vosk(self):
        module = MagicMock()
        with patch.dict(sys.modules, {"faster_whisper": module}):
            asr = desktop_asr.DesktopASR(backend="auto", denoise="raw", model_path="local-model")
        asr._allocator = MagicMock()
        asr._next = MagicMock()
        asr._api = MagicMock()
        asr._decode_vosk = MagicMock(return_value={"text": "same turn"})
        with patch.object(asr, "_whisper_text", side_effect=RuntimeError("missing CUDA")), \
             patch.object(asr, "_open_vosk"):
            pcm = bytes(640)
            result = asr.transcribe(pcm)
            self.assertEqual(("vosk", "same turn"), (result["backend"], result["text"]))
            self.assertIs(pcm, asr._decode_vosk.call_args.args[2])
            self.assertTrue(asr.fallback_reason)

    def test_each_turn_owns_one_fresh_context_and_close_releases_next(self):
        tests_dir = str(desktop_asr.TEAM / "windows-tests")
        if tests_dir not in sys.path:
            sys.path.insert(0, tests_dir)
        import compare_asr_models

        active, released, decoded = [], [], []
        class Native:
            def vosk_model_new(self, path):
                return 1
            def vosk_model_free(self, model):
                self.freed_model = model
            def vosk_recognizer_new(self, model, rate):
                context = len(active) + 1
                active.append(context)
                return context
            def vosk_recognizer_free(self, context):
                released.append(context)
        api = Native()

        def decode(api, model, pcm, context):
            decoded.append(context)
            api.vosk_recognizer_free(context)
            return {"text": "independent turn"}

        with patch.object(desktop_asr, "_vosk_assets", return_value=(Path.cwd(), Path.cwd() / "libvosk")), \
             patch.object(compare_asr_models, "bind_vosk", return_value=api), \
             patch.object(compare_asr_models, "decode", side_effect=decode):
            asr = desktop_asr.DesktopASR(backend="vosk", denoise="raw")
            for _ in range(2):
                self.assertEqual("independent turn", asr.transcribe(bytes(320))["text"])
            with self.assertRaises(ValueError):
                asr.transcribe(b"\x00")
            asr.close()
            asr.close()
            with self.assertRaises(RuntimeError):
                asr.transcribe(bytes(320))
        self.assertEqual(decoded, [1, 2])
        self.assertEqual(released, [1, 2, 3])
        self.assertEqual(api.freed_model, 1)


if __name__ == "__main__":
    unittest.main()
