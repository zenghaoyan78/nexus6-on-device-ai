"""Offline tests. Run with python -B windows-tests/test_quick_voice_trials.py"""
import io
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

import quick_voice_trials as trial


def wav(pcm, *, rate=16000, channels=1, width=2):
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setparams((channels, width, rate, 0, "NONE", ""))
        stream.writeframes(pcm)
    return out.getvalue()


class QuickVoiceTest(unittest.TestCase):
    def test_parse_wav_preserves_all_bytes_up_to_eight_seconds(self):
        pcm = bytes(range(256)) * 1000
        self.assertEqual(trial.parse_wav(wav(pcm)), pcm)

    def test_invalid_wav(self):
        pcm = b"\x1a\x00\x0a\xff"
        valid = wav(pcm)
        cases = {
            "oversize": wav(bytes(256002)), "empty": wav(b""),
            "not-wave": bytes(44) + pcm, "short-header": valid[:14],
            "truncated": valid[:-2], "trailing": valid + b"AB",
            "odd-byte": wav(pcm[:-1]),
            "low-rate": wav(pcm, rate=8000), "stereo": wav(pcm, channels=2),
            "eight-bit": wav(pcm, width=1),
        }
        for case, data in cases.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                trial.parse_wav(data)

    def test_only_three_distinct_new_saves(self):
        a, b, c = (v.to_bytes(2, "little") for v in (10, 26, 255))
        # No audio may be read for the preexisting stamp or a missing file.
        # Ignore a replacement racing the read and a second save of take A.
        events = ["old", None, "race", "a", "a", "duplicate", "b", "c", "never"]
        clips = {"race": None, "a": a, "duplicate": a, "b": b, "c": c}
        compare = Mock(side_effect=lambda pcm: {"value": pcm.hex()})
        publish = Mock()
        with patch.object(trial, "stamp", side_effect=events) as stamp, \
                patch.object(trial, "capture", side_effect=clips.__getitem__) as capture, \
                patch.object(trial.time, "sleep"), redirect_stdout(io.StringIO()):
            results = trial.collect("old", compare, publish)
        self.assertEqual(stamp.call_count, len(events) - 1)
        self.assertEqual(capture.call_args_list, [call(mark) for mark in clips])
        self.assertEqual(compare.call_args_list, [call(a), call(b), call(c)])
        self.assertEqual(len(results), 3)
        self.assertTrue(publish.called)

    def test_capture_changed_during_android_copy(self):
        with patch.object(trial, "stamp", side_effect=["1", "2"]), \
                patch.object(trial, "shell"), patch.object(trial.phone, "adb") as adb, \
                patch.object(trial.phone, "shell") as cleanup:
            self.assertIsNone(trial.capture("1"))
        adb.assert_not_called()
        self.assertIn("rm -f", cleanup.call_args.args[0])

    def test_private_staging_and_binary_pull(self):
        pcm = bytes(range(256)) * 5
        local = []
        def pull(command, remote, dest, **kwargs):
            self.assertEqual(command, "pull")
            self.assertTrue(remote.startswith("/data/local/tmp/asr-"))
            local.append(Path(dest))
            Path(dest).write_bytes(wav(pcm))

        with patch.object(trial, "stamp", return_value="123"), \
                patch.object(trial, "shell") as stage, \
                patch.object(trial.phone, "adb", side_effect=pull), \
                patch.object(trial.phone, "shell") as cleanup:
            self.assertEqual(trial.capture("123"), pcm)
            self.assertEqual(trial.capture("123", full_wav=True), wav(pcm))
        self.assertEqual(stage.call_args_list[0].args[:3], ("mkdir", "-m", "700"))
        self.assertIn("rm -f", cleanup.call_args.args[0])
        self.assertFalse(local[0].exists())


if __name__ == "__main__":
    unittest.main()
