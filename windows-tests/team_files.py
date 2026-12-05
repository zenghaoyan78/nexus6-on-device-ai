"""Find and verify local diagnostic builds and the optional team release."""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "edu.rutgers.ondevice.probe.diagnostic"
RELEASE = ROOT / "Nexus6Lab-Diagnostic.apk"
LOCAL = ROOT / "windows-dev/.runtime/nexus6" / RELEASE.name
BUILD = ROOT / ".runtime/windows-development-status.json"
OBSERVER = ROOT / ".runtime/Nexus6-USB-status.json"


def default_apk():
    return LOCAL if LOCAL.is_file() else RELEASE


def check_build(apk, digest):
    if apk.resolve() == RELEASE.resolve():
        checksum = RELEASE.with_suffix(".apk.sha256")
        if not checksum.is_file():
            raise ValueError("Place the team APK and its .apk.sha256 file next to the team README.")
        match = re.fullmatch(r"([\da-fA-F]{64})(?:\s+\*?Nexus6Lab-Diagnostic\.apk)?",
                             checksum.read_text(encoding="utf-8-sig").strip())
        if not match or match[1].lower() != digest:
            raise ValueError("The APK does not match the team release checksum.")
        return
    if not BUILD.is_file():
        raise ValueError("Missing local build receipt. Run Run-Windows-Development.cmd.")
    stage = json.loads(BUILD.read_bytes()).get("stages", {}).get("diagnostic_apk", {})
    if (stage.get("status") != "passed" or stage.get("package") != PACKAGE or
            (ROOT / stage.get("apk", "")).resolve() != LOCAL.resolve() or
            apk.resolve() != LOCAL.resolve() or stage.get("apk_sha256") != digest):
        raise ValueError("The local diagnostic APK does not match its verified build receipt.")


def device_id(serial):
    if not serial or serial == "unknown":
        raise ValueError("Connect one authorized USB Nexus 6.")
    return hashlib.sha256(serial.encode("ascii")).hexdigest()


def check_observer(serial):
    key = device_id(serial)
    if OBSERVER.is_file():
        prior = json.loads(OBSERVER.read_bytes()).get("usb_serial_sha256")
        if prior is not None and key != prior:
            raise ValueError("USB phone differs from the last verified session. Run Start-Nexus6-USB.cmd again.")
