#!/usr/bin/env python3
"""Build the debug-only API 25 lab APK. Keep downloads and signing key outside source."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request
import wave
import xml.etree.ElementTree as ET
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
CACHE = PROJECT.parent / ".runtime/nexus6"
DEPS = CACHE / "deps"
APP_ID = "edu.rutgers.ondevice.probe"
DEMO_SHA = "3c0c6fe6ce3a397235b1b6989f890c6918aba289ed3abce8837b16b21f941369"
MAVEN = "https://repo.maven.apache.org/maven2"
FILES = {
    "r8.jar": ("https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.3.37/r8-8.3.37.jar",
               "59753e70a74f918389cc87f1b7d66b5c0862932559167425708ded159e3de439"),
    "vosk.aar": (MAVEN + "/com/alphacephei/vosk-android/0.3.75/vosk-android-0.3.75.aar",
                 "ab2f8b91ac8051561aa325546b35fed9a68b36b8121bac5c6fb927525c4adfad"),
    "jna.aar": (MAVEN + "/net/java/dev/jna/jna/5.18.1/jna-5.18.1.aar",
                "7f053e3ec99e14dd71259c82c1c8a02738d64a13c31226b2acc170f3060951e0"),
    "model.zip": ("https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
                  "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"),
    "test.wav": ("https://raw.githubusercontent.com/alphacep/vosk-api/master/python/example/test.wav",
                 "dcfea5712c43a43ba7ae8083afb39d36993e5a69c46e88b68aaa72b65cb615bb"),
}


def dependency(name):
    url, digest = FILES[name]
    path = DEPS / name
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=DEPS, delete=False) as out:
            tmp = Path(out.name)
        try:
            urllib.request.urlretrieve(url, tmp)
            if hashlib.sha256(tmp.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Unexpected download hash: {name}")
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Unexpected cached hash: {path}")
    return path


def run(*args):
    subprocess.run([str(x) for x in args], check=True)


def native_libraries(archive, dependency_name, diagnostic):
    libraries = {}
    required = {"vosk": "libvosk.so", "jna": "libjnidispatch.so"}[dependency_name]
    targets = [("armeabi-v7a", 1, 40)]
    if diagnostic:
        targets.append(("arm64-v8a", 2, 183))
    for abi, elf_class, machine in targets:
        prefix = f"jni/{abi}/"
        members = [name for name in archive.namelist() if name.startswith(prefix) and name.endswith(".so")]
        if diagnostic and prefix + required not in members:
            raise ValueError(f"{dependency_name}.aar lacks required {abi} library {required}")
        for member in members:
            data = archive.read(member)
            if diagnostic and (data[:4] != b"\x7fELF" or data[4:6] != bytes([elf_class, 1])
                               or int.from_bytes(data[18:20], "little") != machine):
                raise ValueError(f"{dependency_name}.aar contains an invalid {abi} ELF library: {member}")
            libraries["lib/" + member[4:]] = data
    return libraries


def prepare_assets(assets, seed_apk):
    if seed_apk is None:
        with wave.open(str(dependency("test.wav")), "rb") as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
                raise ValueError("Unexpected benchmark clip format")
            (assets / "fixture.pcm").write_bytes(wav.readframes(56000))
        shutil.copyfile(dependency("model.zip"), assets / "model.zip")
        return

    seed = seed_apk.read_bytes()
    if hashlib.sha256(seed).hexdigest() != DEMO_SHA:
        raise ValueError("The seed APK does not match the verified demo SHA-256.")
    expected = {"fixture.pcm": "b2d77119deef0e1311cfa16ee4f2acd94433b9894978c59ae3913828773f98aa",
                "model.zip": FILES["model.zip"][1]}
    with zipfile.ZipFile(io.BytesIO(seed)) as archive:
        for name, digest in expected.items():
            data = archive.read("assets/" + name)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Seed APK asset SHA-256 mismatch: {name}")
            (assets / name).write_bytes(data)
    print("Reused verified fixture.pcm and model.zip from the demo APK.", flush=True)


def sdk_tool(tools, name):
    suffixes = (".exe", ".bat", ".cmd") if os.name == "nt" else ("",)
    for suffix in suffixes:
        tool = tools / (name + suffix)
        if tool.is_file():
            return tool
    raise SystemExit(f"Missing Android build tool: {tools / name}")


def manifest(stage, diagnostic):
    path = PROJECT / "android/AndroidManifest.xml"
    if not diagnostic:
        return path
    namespace = "http://schemas.android.com/apk/res/android"
    ET.register_namespace("android", namespace)
    attr = "{" + namespace + "}"
    tree = ET.parse(path)
    root = tree.getroot()
    if root.get("package") != APP_ID:
        raise ValueError("Unexpected source package")
    root.set("package", APP_ID + ".diagnostic")
    root.find("application").set(attr + "label", "Nexus 6 Lab Diagnostic")
    for node in root.iter():
        name = node.get(attr + "name", "")
        if name.startswith("."):
            node.set(attr + "name", APP_ID + name)
        if node.tag == "instrumentation":
            node.set(attr + "targetPackage", APP_ID + ".diagnostic")
    path = stage / "AndroidManifest.xml"
    tree.write(path, encoding="utf-8", xml_declaration=True)
    return path


def signer_digests(tool, apk):
    result = subprocess.run([str(tool), "verify", "--min-sdk-version", "25", "--print-certs", str(apk)],
                            check=True, capture_output=True, text=True)
    values = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})\s*$",
                        result.stdout, re.MULTILINE)
    if not values:
        raise ValueError("Unable to establish signing certificate")
    return sorted(value.lower() for value in values)


def build(args):
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if sdk:
        platform = Path(sdk) / "platforms/android-25/android.jar"
        tools = Path(sdk) / "build-tools/33.0.2"
    else:
        platform = CACHE / "tools/android-7.1.1/android.jar"
        tools = CACHE / "tools/android-13"
    if not platform.is_file() or not tools.is_dir():
        raise SystemExit("Set ANDROID_HOME to an SDK with platforms;android-25 and build-tools;33.0.2")
    aapt, align = (sdk_tool(tools, name) for name in ("aapt", "zipalign"))
    d8 = sdk_tool(tools, "d8") if args.sdk_d8 else None
    reference_signers = None
    if not args.unsigned:
        signer = sdk_tool(tools, "apksigner")
        key = args.keystore or CACHE / ("diagnostic.keystore" if args.diagnostic else "debug.keystore")
        if not key.is_file():
            raise SystemExit("Missing keystore. Provide --keystore or use --unsigned to build without signing.")
        if not args.diagnostic:
            ref = args.reference_apk
            if not ref or not ref.is_file() or hashlib.sha256(ref.read_bytes()).hexdigest() != DEMO_SHA:
                raise SystemExit("--reference-apk must point to the verified installed demo APK.")
            reference_signers = signer_digests(signer, ref)
    DEPS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        stage = Path(tmp)
        classes, dex, assets = [stage / name for name in ("classes", "dex", "assets")]
        for directory in (classes, dex, assets):
            directory.mkdir()
        prepare_assets(assets, args.seed_apk)
        notice = PROJECT / "scripts/THIRD-PARTY-APACHE-2.0.txt"
        shutil.copyfile(notice, assets / notice.name)
        libs = []
        native = {}
        for name in ("vosk", "jna"):
            with zipfile.ZipFile(dependency(name + ".aar")) as archive:
                jar = stage / (name + ".jar")
                jar.write_bytes(archive.read("classes.jar"))
                if name == "jna":
                    # D8 does not retain license notices bundled inside JARs.
                    with zipfile.ZipFile(jar) as jna:
                        (assets / "JNA-LICENSE.txt").write_bytes(jna.read("META-INF/LICENSE"))
                libs.append(jar)
                native.update(native_libraries(archive, name, args.diagnostic))
        java_files = sorted((PROJECT / "android/src").rglob("*.java"))
        run("javac", "-encoding", "UTF-8", "--release", "8", "-cp", os.pathsep.join(map(str, [platform, *libs])),
            "-d", classes, *java_files)
        app_jar = stage / "app.jar"
        run("jar", "cf", app_jar, "-C", classes, ".")
        dexer = [d8] if d8 else ["java", "-cp", dependency("r8.jar"), "com.android.tools.r8.D8"]
        run(*dexer, "--release",
            "--min-api", "25", "--lib", platform, "--output", dex, app_jar, *libs)
        package = stage / "unsigned.apk"
        run(aapt, "package", "-f", "-M", manifest(stage, args.diagnostic),
            "-I", platform, "-A", assets, "-0", "zip", "-F", package)
        with zipfile.ZipFile(package, "a", zipfile.ZIP_DEFLATED) as apk:
            for file in dex.glob("*.dex"):
                apk.write(file, file.name)
            for name, data in native.items():
                apk.writestr(name, data)
        aligned = stage / "aligned.apk"
        run(align, "-f", "4", package, aligned)
        stem = "Nexus6Lab-Diagnostic" if args.diagnostic else "Nexus6Lab"
        output = CACHE / (stem + ("-unsigned.apk" if args.unsigned else ".apk"))
        artifact = aligned
        if not args.unsigned:
            artifact = stage / "signed.apk"
            password = ["--ks-pass", "env:" + args.ks_pass_env] if args.ks_pass_env else []
            run(signer, "sign", "--ks", key, *password, "--out", artifact, aligned)
            certs = signer_digests(signer, artifact)
            if reference_signers is not None and certs != reference_signers:
                raise ValueError("Signing certificate differs from the installed demo. No replacement APK published.")
        artifact.replace(output)
        print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagnostic", action="store_true", help="build the separate .diagnostic application")
    parser.add_argument("--unsigned", action="store_true", help="output an aligned unsigned APK")
    parser.add_argument("--sdk-d8", action="store_true", help="use the SDK D8 launcher instead of the pinned R8 jar")
    parser.add_argument("--keystore", type=Path)
    parser.add_argument("--ks-pass-env", help="name of a process environment variable containing the keystore password")
    parser.add_argument("--reference-apk", type=Path, help="known-good demo APK for original-package signing")
    parser.add_argument("--seed-apk", type=Path, help="reuse the verified demo APK's audio fixture and offline model")
    build(parser.parse_args())
