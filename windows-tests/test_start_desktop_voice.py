"""Exercise data-preserving USB installation without an attached device."""
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import start_desktop_voice as launch


class DesktopVoiceInstallTest(unittest.TestCase):
    def setUp(self):
        self.adb = Mock(return_value=SimpleNamespace(stdout=b"test-serial\n"))
        self.installed = Mock()
        self.idle = Mock()
        patches = patch.multiple(launch.phone, transport=[], adb=self.adb, installed_hash=self.installed,
                                 wait_idle=self.idle, shell=Mock(side_effect=["shamu", "Nexus 6"]))
        patches.start()
        self.addCleanup(patches.stop)
        self.apk = Path("test.apk")
        self.digest = "a" * 64

    def test_current_version_is_reused(self):
        self.installed.return_value = self.digest
        launch.ensure_phone(self.apk, self.digest)
        self.adb.assert_called_once_with("get-serialno")
        self.idle.assert_not_called()

    def test_missing_version_installs(self):
        self.installed.side_effect = [None, self.digest]
        launch.ensure_phone(self.apk, self.digest)
        self.adb.assert_called_with("install", "test.apk", timeout=120)

    def test_older_release_upgrades_without_removing_data(self):
        self.installed.side_effect = ["b" * 64, self.digest]
        launch.ensure_phone(self.apk, self.digest)
        self.idle.assert_called_once()
        self.adb.assert_called_with("install", "-r", "test.apk", timeout=120)

    def test_signature_mismatch_stops_without_uninstall(self):
        self.installed.return_value = "b" * 64
        failure = subprocess.CalledProcessError(1, ["adb", "install"], output=b"INSTALL_FAILED_UPDATE_INCOMPATIBLE")
        self.adb.side_effect = [SimpleNamespace(stdout=b"test-serial"), failure]
        with self.assertRaisesRegex(RuntimeError, "signing key"):
            launch.ensure_phone(self.apk, self.digest)
        self.assertEqual(self.adb.call_count, 2)
        self.adb.assert_called_with("install", "-r", "test.apk", timeout=120)

    def test_post_install_mismatch_is_reported(self):
        self.installed.side_effect = [None, "b" * 64]
        with self.assertRaisesRegex(ValueError, "did not match"):
            launch.ensure_phone(self.apk, self.digest)

    def test_explicit_whisper_runs_without_downloading_vosk(self):
        settings = {"NEXUS_ASR_BACKEND": "whisper", "NEXUS_WHISPER_MODEL": "local-model"}
        with patch.dict(launch.os.environ, settings, clear=True), patch.object(launch, "prepare_vosk") as prepare:
            _, env = launch.speech_environment(self.apk)
        self.assertEqual(env["NEXUS_WHISPER_MODEL"], "local-model")
        prepare.assert_not_called()

    def test_verified_cuda_dlls_are_visible_to_host_process_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            whisper = root / ".runtime/whisper"
            venv = whisper / "venv"
            python = venv / "Scripts/python.exe"
            weights = whisper / "small.en/model.bin"
            dlls = venv / "Lib/site-packages/nvidia/cudnn/bin"
            dlls.mkdir(parents=True)
            for item in (python, weights):
                item.parent.mkdir(parents=True)
                item.touch()
            (whisper / "ready.json").write_text('{"device":"cuda"}', encoding="utf-8")
            with patch.object(launch, "ROOT", root), patch.dict(launch.os.environ, {"PATH": "original"}, clear=True):
                interpreter, env = launch.speech_environment(self.apk)
                self.assertEqual(launch.os.environ["PATH"], "original")
            self.assertEqual(interpreter, str(python))
            self.assertEqual(env["NEXUS_WHISPER_DEVICE"], "cuda")
            self.assertEqual(env["PATH"].split(launch.os.pathsep), [str(dlls), "original"])


if __name__ == "__main__":
    unittest.main()
