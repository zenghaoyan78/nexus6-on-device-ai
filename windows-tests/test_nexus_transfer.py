"""Offline regression tests. Run: python -B windows-tests/test_nexus_transfer.py"""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave
from zipfile import ZipFile

import compare_nexus_asr as phone


RUN = "1234abcd" * 4
REMOTE = "files/asr-benchmark/" + RUN
SCRATCH = "/data/local/tmp/asr-" + RUN
PAYLOAD = SCRATCH + "/payload"
MODEL = phone.bench.SMALL
MEMBER = MODEL + "/am/final.mdl"
PCM = bytes(464) + b"\x1a\xff\r\n" + bytes(range(256))
WEIGHTS = bytes(range(256)) * 4097  # Cross the 1 MiB copy boundary.


def digest(data):
    return hashlib.sha256(data).hexdigest()


class TransferTest(unittest.TestCase):
    def exercise(self, fallback=False, corrupt=None):
        files, readback = {}, set()
        private = ("run-as", phone.PACKAGE)
        pipeline = f"cat {PAYLOAD} | run-as {phone.PACKAGE} sh -c 'cat > "
        read_prefix = f"run-as {phone.PACKAGE} cat "
        read_suffix = " | cat > " + PAYLOAD

        def shell(*args, **kwargs):
            if args == ("mkdir", "-m", "700", SCRATCH):
                files[SCRATCH] = None
            elif args[:4] == (*private, "mkdir", "-p"):
                self.assertTrue(args[4].startswith(REMOTE))
            elif len(args) == 1 and args[0].startswith(pipeline) and args[0].endswith("'"):
                dest = args[0][len(pipeline):-1]
                data = files[PAYLOAD]
                if corrupt and dest == REMOTE + "/" + corrupt:
                    data = bytes([data[0] ^ 1]) + data[1:]  # Same size, wrong SHA.
                files[dest] = data
            elif len(args) == 1 and args[0].startswith(read_prefix) and args[0].endswith(read_suffix):
                source = args[0][len(read_prefix):-len(read_suffix)]
                self.assertIn(SCRATCH, files)
                readback.add(source)
                files[PAYLOAD] = files[source]
            elif args == ("rm", "-f", PAYLOAD):
                files.pop(PAYLOAD, None)
            elif args == ("rmdir", SCRATCH):
                self.assertNotIn(PAYLOAD, files)
                del files[SCRATCH]
            elif args[:3] == (*private, "sha256sum"):
                if fallback:
                    raise subprocess.CalledProcessError(127, args, stderr=b"sha256sum: not found")
                return "\n".join(f"{digest(files[p])}  {p}" for p in args[3:])
            elif args[:4] == (*private, "wc", "-c"):
                return f"{len(files[args[4]])} {args[4]}"
            else:
                self.fail(f"Unexpected shell command: {args}")
            return ""

        def adb(*args, **kwargs):
            if args[0] == "push":
                self.assertIn(SCRATCH, files)
                self.assertEqual(args[2], PAYLOAD)
                files[PAYLOAD] = Path(args[1]).read_bytes()
            elif args[:2] == ("pull", PAYLOAD):
                Path(args[2]).write_bytes(files[PAYLOAD])
            else:
                self.fail(f"Unexpected adb command: {args}")
            return subprocess.CompletedProcess(args, 0, b"", b"")

        with tempfile.TemporaryDirectory(prefix="asr test ") as tmp:
            wav, model = Path(tmp) / "test.wav", Path(tmp) / "model.zip"
            with wave.open(str(wav), "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", ""))
                out.writeframes(PCM)
            with ZipFile(model, "w") as archive:
                archive.writestr(MEMBER, WEIGHTS)
            clips = {"digits": {"path": str(wav), "pcm_sha256": digest(PCM)}}
            with patch.multiple(phone, adb=adb, shell=shell, publish=lambda *a, **k: None), \
                    patch.object(phone.bench, "WORK", Path(tmp)):
                if corrupt:
                    with self.assertRaisesRegex(ValueError, "(?i)hash|sha-?256|mismatch"):
                        phone.transfer(REMOTE, clips, {MODEL: model})
                else:
                    phone.transfer(REMOTE, clips, {MODEL: model})
            self.assertEqual(set(Path(tmp).iterdir()), {wav, model})
        self.assertNotIn(SCRATCH, files)
        self.assertNotIn(PAYLOAD, files)
        if corrupt == "digits.pcm":
            self.assertNotIn(REMOTE + "/" + MEMBER, files)
        if not corrupt:
            self.assertEqual(files, {REMOTE + "/digits.pcm": PCM, REMOTE + "/" + MEMBER: WEIGHTS})
            self.assertEqual(readback, set(files) if fallback else set())

    def test_binary_roundtrip(self):
        self.exercise()

    def test_without_android_sha256sum(self):
        self.exercise(fallback=True)

    def test_corrupt_pcm_stops_before_model_upload(self):
        self.exercise(fallback=True, corrupt="digits.pcm")

    def test_corrupt_model_rejected(self):
        self.exercise(corrupt=MEMBER)


if __name__ == "__main__":
    unittest.main()
