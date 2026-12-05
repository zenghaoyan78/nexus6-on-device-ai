"""Bundle the verified Android build, host and self-contained rehearsal for either desktop."""
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

FINAL = Path(__file__).resolve().parents[1]
DEMO = FINAL / "demo"
BUILD = FINAL.parent / ".runtime/nexus6"
sys.path.insert(0, str(DEMO))
from build_rehearsal import build


def package():
    apk = BUILD / "Nexus6Lab.apk"
    if not apk.is_file():
        raise SystemExit("Run final-project/scripts/build_probe.py before packaging.")
    rehearsal = BUILD / "Demo-Rehearsal.html"
    build(rehearsal)
    output = BUILD / "Nexus6-Demo.zip"
    staging = output.with_suffix(".zip.partial")
    with ZipFile(staging, "w", compression=ZIP_DEFLATED) as archive:
        for item in ("README.md", "Start-Mac.command", "Start-Windows.cmd", "start_demo.py",
                     "index.html", "host.py", "drafts.py", "model_draft.py"):
            archive.write(DEMO / item, item)
        archive.write(rehearsal, rehearsal.name)
        archive.write(apk, "Nexus6Lab-Demo.apk", compress_type=ZIP_STORED)
    with ZipFile(staging) as archive:
        bad = archive.testzip()
        if bad:
            raise SystemExit(f"Corrupted archive entry: {bad}")
    staging.replace(output)
    print(output)


if __name__ == "__main__":
    package()
