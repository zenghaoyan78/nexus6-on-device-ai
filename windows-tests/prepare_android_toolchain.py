"""Prepare a portable JDK and the Android API 25 toolchain for this Nexus 6 project."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
import zipfile


ROOT = Path(__file__).resolve().parents[1] / ".runtime" / "android-toolchain"
JAVA_API = ("https://api.adoptium.net/v3/assets/latest/17/hotspot"
            "?architecture=x64&image_type=jdk&os=windows&vendor=eclipse")
GOOGLE = "https://dl.google.com/android/repository/"
TOOLS = "build-tools/33.0.2"
PLATFORM = "platforms/android-25"
MICROSOFT_ZIP = "https://aka.ms/download-jdk/microsoft-jdk-17.0.21.1-1-windows-x64.zip"
CORRETTO_URL = "https://corretto.aws/downloads/"
CORRETTO_ZIP = "amazon-corretto-17-x64-windows-jdk.zip"


class DownloadUnavailable(RuntimeError):
    pass


def fetch(url):
    print("Requesting", url, flush=True)
    try:
        return urlopen(Request(url, headers={"User-Agent": "Nexus6-Toolchain/1.0 (Windows)"}), timeout=30)
    except OSError as exc:
        raise DownloadUnavailable(f"Could not reach {url}: {exc}") from exc


def java_release():
    try:
        with fetch(JAVA_API) as data:
            assets = json.load(data)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise DownloadUnavailable("Adoptium returned an unreadable release index.") from exc
    if not isinstance(assets, list):
        raise DownloadUnavailable("Adoptium returned an unexpected release index.")
    for asset in assets:
        binary = asset.get("binary") if isinstance(asset, dict) else None
        package = binary.get("package") if isinstance(binary, dict) else None
        if isinstance(package, dict):
            url, digest = package.get("link"), package.get("checksum")
            if (isinstance(url, str) and url.startswith("https://github.com/adoptium/temurin17-binaries/releases/download/")
                    and url.endswith(".zip") and isinstance(digest, str) and re.fullmatch(r"[a-fA-F0-9]{64}", digest)):
                return url, "sha256", digest.lower()
    raise DownloadUnavailable("Adoptium did not list a Windows x64 Temurin 17 JDK ZIP.")


def published_zip(url, checksum_url):
    with fetch(checksum_url) as data:
        checksum = re.search(rb"(?i)\b[0-9a-f]{64}\b", data.read(4096))
    if checksum is None:
        raise DownloadUnavailable("Publisher did not provide the archive SHA-256.")
    return url, "sha256", checksum[0].decode("ascii").lower()


def android_release():
    with fetch(GOOGLE + "repository2-1.xml") as data:
        root = ET.parse(data).getroot()
    for package in root.findall(".//{*}remotePackage"):
        if package.get("path") != "cmdline-tools;12.0":
            continue
        for archive in package.findall(".//{*}archive"):
            if archive.findtext("{*}host-os") != "windows":
                continue
            name = archive.findtext("{*}complete/{*}url", "")
            check = archive.find("{*}complete/{*}checksum")
            if check is None or not re.fullmatch(r"commandlinetools-win-[0-9]+_latest\.zip", name):
                continue
            digest = (check.text or "").strip().lower()
            algorithm = {40: "sha1", 64: "sha256"}.get(len(digest))
            if algorithm and re.fullmatch(r"[0-9a-f]+", digest):
                return GOOGLE + name, algorithm, digest
    raise RuntimeError("Google did not list Windows command-line tools 12.0 in its SDK repository.")


def archive_file(local, digest, release, work):
    if local is not None:
        if not local.is_file() or not digest or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise ValueError("A supplied ZIP needs its publisher's 64-hex SHA-256 via the matching --*-sha256 option.")
        path, algorithm, expected = local, "sha256", digest.lower()
    else:
        url, algorithm, expected = release()
        name = Path(urlsplit(url).path).name
        existing = Path.home() / "Downloads" / name
        path = existing if existing.is_file() else work / name
        if not path.exists():
            with fetch(url) as source, path.open("xb") as destination:
                shutil.copyfileobj(source, destination)
    verifier = hashlib.new(algorithm)
    with path.open("rb") as data:
        for chunk in iter(lambda: data.read(1024 * 1024), b""):
            verifier.update(chunk)
    if verifier.hexdigest() != expected:
        raise RuntimeError(f"{path.name}: {algorithm} does not match the published checksum.")
    return path, expected


def extended(path):
    """Use long-path Win32 I/O for extraction, without passing this prefix to Java or batch files."""
    path = os.path.abspath(path)
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def install_zip(local, digest, release, marker, kind, *, staging=None, target=None):
    staging = ROOT if staging is None else staging
    staging.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="t", dir=extended(staging)) as work:
        work = Path(work)
        archive, expected = archive_file(local, digest, release, work)
        destination = target if target is not None else ROOT / (kind + "-" + expected[:16])
        if (destination / marker).is_file():
            return destination
        unpack = work / "u"
        with zipfile.ZipFile(archive) as data:
            for member in data.namelist():
                relative = PureWindowsPath(member)
                if relative.anchor or ".." in relative.parts or ":" in member:
                    raise RuntimeError("The ZIP contains an invalid path.")
            data.extractall(unpack)
        homes = [p for p in [unpack, *unpack.iterdir()] if (p / marker).is_file()]
        if len(homes) != 1:
            raise RuntimeError(f"The ZIP does not contain one complete {kind} directory.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        homes[0].rename(extended(destination))
        return destination


def java_files(path):
    return all((path / "bin" / name).is_file() for name in ("java.exe", "javac.exe", "jar.exe"))


def find_java(args):
    if args.jdk:
        path = args.jdk.resolve()
        if not java_files(path):
            raise ValueError(f"Provided JDK lacks java.exe, javac.exe or jar.exe: {path}")
        return path
    if not args.jdk_zip:
        candidates = list(ROOT.glob("jdk-*"))
        if os.getenv("JAVA_HOME"):
            candidates.append(Path(os.environ["JAVA_HOME"]))
        if shutil.which("javac.exe"):
            candidates.append(Path(shutil.which("javac.exe")).resolve().parents[1])
        candidates.append(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Android/Android Studio/jbr")
        for vendor in ("Microsoft", "Eclipse Adoptium", "Java"):
            candidates.extend((Path(os.environ.get("ProgramFiles", "C:/Program Files")) / vendor).glob("jdk-*"))
        for path in candidates:
            if java_files(path) and java_major(path) >= 17:
                return path.resolve()
    if args.jdk_zip:
        return install_zip(args.jdk_zip, args.jdk_sha256, java_release, "bin/javac.exe", "jdk")
    # Independent JDK publishers. A received archive failing integrity checks stops installation.
    releases = (java_release,
                lambda: published_zip(MICROSOFT_ZIP, MICROSOFT_ZIP + ".sha256sum.txt"),
                lambda: published_zip(CORRETTO_URL + "latest/" + CORRETTO_ZIP,
                                      CORRETTO_URL + "latest_sha256/" + CORRETTO_ZIP))
    for index, release in enumerate(releases):
        try:
            return install_zip(None, None, release, "bin/javac.exe", "jdk")
        except (DownloadUnavailable, TimeoutError, ConnectionError) as exc:
            if index == len(releases) - 1:
                raise
            print("Trying the next official JDK publisher:", exc, flush=True)


def java_major(jdk):
    version = subprocess.run([jdk / "bin/javac.exe", "-version"], capture_output=True, text=True, timeout=20)
    match = re.search(r"\bjavac\s+(\d+)", version.stdout + version.stderr)
    return int(match[1]) if match and version.returncode == 0 else 0


def validate_java(jdk):
    if not java_files(jdk) or java_major(jdk) < 17:
        raise RuntimeError("Supply a complete JDK 17 or later.")
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        source = work / "Probe.java"
        source.write_text('class Probe { public static void main(String[] a) { System.out.print("ok"); } }',
                          encoding="ascii")
        subprocess.run([jdk / "bin/javac.exe", "--release", "8", "-d", work, source], check=True)
        result = subprocess.check_output([jdk / "bin/java.exe", "-cp", work, "Probe"], timeout=30)
        if result != b"ok":
            raise RuntimeError("Java compile-and-run check failed.")
    print("Verified java.exe and javac.exe (--release 8):", jdk, flush=True)


def packages_ok(sdk):
    platform, tools = sdk / PLATFORM, sdk / TOOLS
    try:
        required = ("aapt.exe", "zipalign.exe", "apksigner.bat", "d8.bat", "lib/apksigner.jar", "lib/d8.jar")
        if not all((tools / name).is_file() and (tools / name).stat().st_size for name in required):
            return False
        props = (tools / "source.properties").read_text(encoding="utf-8")
        api = (platform / "source.properties").read_text(encoding="utf-8")
        with zipfile.ZipFile(platform / "android.jar") as archive:
            archive.getinfo("android/app/Activity.class")
    except (KeyError, OSError, zipfile.BadZipFile):
        return False
    return (re.search(r"(?m)^Pkg\.Revision\s*=\s*33\.0\.2\s*$", props) is not None and
            re.search(r"(?m)^AndroidVersion\.ApiLevel\s*=\s*25\s*$", api) is not None)


def android_sdk(args, jdk):
    # sdkmanager loads deeply nested dependency jars via Java/batch files. The normal desktop
    # SDK path must also stay short after extracting the archive, not just during unzip.
    short = Path(os.environ["LOCALAPPDATA"]) / "N6"
    local = short / "sdk"
    candidates = [local, ROOT / "sdk", Path.home() / "AppData/Local/N6/sdk"]
    if args.android_sdk:
        path = args.android_sdk.resolve()
        if not path.is_dir():
            raise ValueError(f"Provided Android SDK directory does not exist: {path}")
        candidates.insert(0, path)
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.getenv(key):
            candidates.append(Path(os.environ[key]))
    candidates.append(Path.home() / "AppData/Local/Android/Sdk")
    for sdk in candidates:
        if packages_ok(sdk):
            print("Verified Android API 25 and build tools 33.0.2:", sdk)
            return sdk.resolve()
    managers = []
    if not args.cmdline_zip:
        for sdk in candidates:
            managers.extend(sorted(sdk.glob("cmdline-tools/*/bin/sdkmanager.bat"), reverse=True))
        managers.extend(ROOT.glob("cmdline-tools-*/bin/sdkmanager.bat"))
    if managers:
        manager = managers[0]
    else:
        home = install_zip(args.cmdline_zip, args.cmdline_sha256, android_release,
                           "bin/sdkmanager.bat", "cmdline-tools", staging=short,
                           target=local / "cmdline-tools/12.0")
        manager = home / "bin/sdkmanager.bat"
    env = dict(os.environ, JAVA_HOME=str(jdk), ANDROID_HOME=str(local), ANDROID_SDK_ROOT=str(local),
               ANDROID_USER_HOME=str(short / "user"),
               PATH=str(jdk / "bin") + os.pathsep + os.environ["PATH"])
    local.mkdir(parents=True, exist_ok=True)
    print("Installing into", local, "\nReview any Android SDK license prompt in this console.", flush=True)
    subprocess.run([str(manager), "--sdk_root=" + str(local), "platforms;android-25", "build-tools;33.0.2"],
                   env=env, check=True)
    if not packages_ok(local):
        raise RuntimeError("sdkmanager returned without both requested Android SDK packages.")
    print("Verified Android API 25 and build tools 33.0.2:", local)
    return local


def activate(jdk, sdk=None):
    ROOT.mkdir(parents=True, exist_ok=True)
    path = ROOT / ("activate.cmd" if sdk else "activate-java.cmd")
    lines = ["@echo off", f'set "JAVA_HOME={str(jdk).replace("%", "%%")}"', 'set "PATH=%JAVA_HOME%\\bin;%PATH%"']
    if sdk:
        lines.extend([f'set "ANDROID_HOME={str(sdk).replace("%", "%%")}"', 'set "ANDROID_SDK_ROOT=%ANDROID_HOME%"',
                      'set "PATH=%ANDROID_HOME%\\build-tools\\33.0.2;%PATH%"'])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f'In cmd.exe, run: call "{path}"')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    jdk = parser.add_mutually_exclusive_group()
    jdk.add_argument("--jdk", type=Path, help="existing JDK 17+ home")
    jdk.add_argument("--jdk-zip", type=Path, help="existing Windows x64 JDK ZIP")
    parser.add_argument("--jdk-sha256", help="publisher's SHA-256 for --jdk-zip")
    parser.add_argument("--android-sdk", type=Path, help="existing SDK; additions go under %%LOCALAPPDATA%%\\N6\\sdk")
    parser.add_argument("--cmdline-zip", type=Path, help="existing official Android Windows command-line tools ZIP")
    parser.add_argument("--cmdline-sha256", help="publisher's SHA-256 for --cmdline-zip")
    parser.add_argument("--jdk-only", action="store_true", help="prepare and verify Java without Android SDK packages")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Run on the Windows development host.")
    java = find_java(args)
    validate_java(java)
    activate(java)
    if not args.jdk_only:
        activate(java, android_sdk(args, java))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, subprocess.SubprocessError, ET.ParseError) as exc:
        print("Preparation stopped:", exc, file=sys.stderr)
        print("See --help to reuse an installed directory or an already-downloaded official ZIP.", file=sys.stderr)
        sys.exit(1)
