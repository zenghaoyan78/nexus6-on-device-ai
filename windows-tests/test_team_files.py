"""Offline checks for portable APK selection and USB install protections."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import compare_nexus_asr as phone
import team_files as team


class TeamFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="team files ")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        patches = patch.multiple(team, ROOT=root, LOCAL=root / "local.apk",
                                 RELEASE=root / "Nexus6Lab-Diagnostic.apk",
                                 BUILD=root / "build.json", OBSERVER=root / "observer.json")
        patches.start()
        self.addCleanup(patches.stop)
        team.RELEASE.write_bytes(b"release fixture")
        self.digest = phone.bench.digest(team.RELEASE)
        team.RELEASE.with_suffix(".apk.sha256").write_text(self.digest + "  " + team.RELEASE.name + "\n")

    def test_team_checksum(self):
        self.assertEqual(team.default_apk(), team.RELEASE)
        team.check_build(team.RELEASE, self.digest)
        with self.assertRaisesRegex(ValueError, "checksum"):
            team.check_build(team.RELEASE, "a" * 64)

    def test_local_build_needs_receipt(self):
        team.LOCAL.write_bytes(b"local fixture")
        digest = phone.bench.digest(team.LOCAL)
        self.assertEqual(team.default_apk(), team.LOCAL)
        with self.assertRaisesRegex(ValueError, "receipt"):
            team.check_build(team.LOCAL, digest)
        stage = dict(apk=team.LOCAL.name, apk_sha256=digest, package=team.PACKAGE, status="passed")
        team.BUILD.write_text(json.dumps(dict(stages=dict(diagnostic_apk=stage))))
        team.check_build(team.LOCAL, digest)
        with self.assertRaisesRegex(ValueError, "receipt"):
            team.check_build(team.LOCAL, self.digest)

    def test_optional_observer(self):
        team.check_observer("sample")
        team.OBSERVER.write_text(json.dumps(dict(usb_serial_sha256=team.device_id("sample"))))
        team.check_observer("sample")
        with self.assertRaises(ValueError):
            team.check_observer("different")

    def test_other_installation_is_left_untouched(self):
        adb = Mock(return_value=SimpleNamespace(stdout=b"sample"))
        shell = Mock(side_effect=["Nexus 6", "shamu", "25", "armeabi-v7a", "N6F27M"])
        with patch.multiple(phone, transport=[], adb=adb, shell=shell, wait_idle=Mock(),
                            publish=Mock(), installed_hash=Mock(return_value="0"*64)), \
                patch.object(phone.shutil, "which", return_value="adb"):
            with self.assertRaisesRegex(ValueError, "Another diagnostic build"):
                phone.verify_device(team.RELEASE, "nexus6", install=True)
        adb.assert_called_once_with("get-serialno")


if __name__ == "__main__":
    unittest.main()
