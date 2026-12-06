"""Offline checks for the Whisper setup and fallback paths."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import setup_whisper as setup


class WhisperSetupTest(unittest.TestCase):
    def test_failed_offline_verification_invalidates_previous_pass(self):
        with tempfile.TemporaryDirectory() as work:
            marker = Path(work) / "ready.json"
            marker.write_text("{}")
            with patch.object(setup, "READY", marker), patch.object(setup.sys, "platform", "win32"), \
                    patch.object(setup, "public_fixture") as fixture, \
                    patch.object(setup, "verify_model", side_effect=ValueError("bad model")), \
                    patch.object(setup.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, "bad model"):
                    setup.setup("auto", check_only=True, with_cuda=True)
                fixture.assert_called_once_with(fetch=False)
                run.assert_not_called()
                self.assertFalse(marker.exists())

    def test_offline_gpu_failure_retries_cpu_without_installing(self):
        with tempfile.TemporaryDirectory() as work:
            responses = [subprocess.CompletedProcess([], 1), subprocess.CompletedProcess([], 0)]
            with patch.object(setup, "READY", Path(work) / "ready.json"), \
                    patch.object(setup.sys, "platform", "win32"), patch.object(setup, "public_fixture"), \
                    patch.object(setup, "verify_model"), patch.object(setup, "install_packages") as install, \
                    patch.object(setup.subprocess, "run", side_effect=responses) as run:
                setup.setup("auto", check_only=True, with_cuda=True)
                self.assertEqual([c.args[0][-1] for c in run.call_args_list], ["cuda", "cpu"])
                self.assertTrue(all(c.kwargs["env"]["HF_HUB_OFFLINE"] == "1" for c in run.call_args_list))
                install.assert_not_called()

    def test_cuda_wheel_dlls_are_in_child_path(self):
        with tempfile.TemporaryDirectory() as work:
            venv = Path(work)
            bindir = venv / "Lib/site-packages/nvidia/cudnn/bin"
            bindir.mkdir(parents=True)
            original = {"PATH": "base"}
            child = setup.cuda_environment(original, venv)
            self.assertIn(str(bindir), child["PATH"])
            self.assertEqual(original, {"PATH": "base"})
