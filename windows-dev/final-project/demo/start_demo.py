"""Double-click launcher used by the Windows and macOS demo kits."""
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PACKAGE = "edu.rutgers.ondevice.probe"
TEAM_TOOLS = HERE.parent.parent.parent / "windows-tests"


def install_diagnostic():
    # Share the benchmark's USB, package, release hash and idle-state checks.
    sys.path.insert(0, str(TEAM_TOOLS))
    import compare_nexus_asr as phone
    phone.STATUS = phone.STATUS.with_name("diagnostic-install.json")
    phone.verify_device(phone.DEFAULT_APK, "nexus6", install=True)
    print("Diagnostic app verified. Run this menu again and choose 2.")


def main():
    choice = None
    diagnostic = sys.argv[1:] == ["--usb", "--diagnostic"]
    if sys.argv[1:] == ["--usb"] or diagnostic:
        choice = "2"
    elif not sys.argv[1:]:
        diagnostic = (TEAM_TOOLS / "team_files.py").is_file()
        label = "Diagnostic" if diagnostic else "Standard"
        print("Nexus 6 voice demo\n1. Rehearse on this computer (no phone)\n"
              f"2. Run the USB demo with Nexus 6 Lab {label}\n"
              f"3. Install Nexus 6 Lab {label} if missing")
        choice = input("Choose 1, 2 or 3: ").strip()
    if choice not in ("1", "2", "3"):
        return 1
    if choice != "1":
        adb = shutil.which("adb")
        if not adb:
            print("Android platform-tools (adb) must be available on this computer.")
            return 1
        subprocess.run([adb, "-d", "get-state"], check=True)
        if choice == "3":
            if diagnostic:
                install_diagnostic()
                return 0
            apk = HERE / "Nexus6Lab-Demo.apk"
            if not apk.is_file():
                print("Extract the whole demo kit; Nexus6Lab-Demo.apk belongs beside this launcher.")
                return 1
            subprocess.run([adb, "-d", "install", str(apk)], check=True)
            print("Installed. Start this launcher again and choose 2 when ready.")
            return 0
        activity = (PACKAGE + ".diagnostic/" + PACKAGE + ".ProbeActivity"
                    if diagnostic else PACKAGE + "/.ProbeActivity")
        subprocess.run([adb, "-d", "shell", "am", "start", "-n", activity], check=True)
        print("For computer speech recognition, wait for 'PC speech ready' in the dashboard, "
              "then tap 'USB demo (Windows speech)' on the phone. "
              "Choose 'USB demo (stop on FAR)' for the phone-only recognizer.")
    args = [sys.executable, str(HERE / "host.py"), "--open", "--port", "0"]
    if diagnostic and choice == "2":
        args.append("--diagnostic")
    if choice == "1":
        args.append("--replay")
    return subprocess.call(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print("Could not start the demo:", exc)
        sys.exit(1)
    except KeyboardInterrupt:
        pass
