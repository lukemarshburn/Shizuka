# SPDX-License-Identifier: GPL-2.0-only
"""Download the pinned build toolchain into one user cache directory.

Everything lands in SHIZUKA_TOOLCHAIN (default ~/.cache/shizuka-toolchain) and is
verified against published checksums: JDK 17 (Adoptium), Android platform 35,
build-tools 35.0.0, NDK 26.1.10909125 and platform-tools (Google's SDK repository
index), apktool 3.0.3, and a Python virtualenv with requirements.txt. Nothing is
installed system-wide. Re-running only fetches what is missing.

    python tools/toolchain.py            # prepare and print the build environment
    python tools/toolchain.py --adb-only # just platform-tools (for the phone side)
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://dl.google.com/android/repository/"
# build-tools 34.0.0 is the Android Gradle Plugin 8.7 default used by the settings app.
SDK_PACKAGES = ("platforms;android-35", "build-tools;35.0.0", "build-tools;34.0.0", "ndk;26.1.10909125", "platform-tools")
# Published hashes of the Android SDK license text, as written by sdkmanager --licenses.
KNOWN_LICENSE_HASHES = ("24333f8a63b6825ea9c5514f83c2829b004d1fee", "8933bad161af4178b1185d1a37fbf41ea5269c55",
                        "d56f5187479451eabf01fb78af6dfcb131a6481e")
APKTOOL = (
    "https://github.com/iBotPeaches/Apktool/releases/download/v3.0.3/apktool_3.0.3.jar",
    "dbf930b076c6b9be08d57c449cacefc3bdd6b71ebd59b3066fc0e1f5b14f9423",
)
NDK_VERSION = "26.1.10909125"


def log(message):
    # stderr, so `python tools/toolchain.py > env.sh` captures only the environment.
    print("[toolchain] " + message, file=sys.stderr, flush=True)


def home():
    configured = os.environ.get("SHIZUKA_TOOLCHAIN")
    if configured:
        return Path(configured).expanduser()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "shizuka-toolchain"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "shizuka-toolchain"


def host_os():
    return {"win32": "windows", "darwin": "macosx"}.get(sys.platform, "linux")


def download(url, destination, digest=None, algorithm="sha256"):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(destination.name + ".part")
    log(f"downloading {url}")
    hasher = hashlib.new(algorithm)
    request = urllib.request.Request(url, headers={"User-Agent": "shizuka-toolchain"})
    with urllib.request.urlopen(request, timeout=60) as response, temp.open("wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done, shown = 0, -1
        while chunk := response.read(1 << 20):
            out.write(chunk)
            hasher.update(chunk)
            done += len(chunk)
            if total and sys.stderr.isatty():
                percent = done * 100 // total
                if percent != shown:
                    print(f"\r  {percent:3d}% of {total >> 20} MB", end="", file=sys.stderr, flush=True)
                    shown = percent
    if total and sys.stderr.isatty():
        print(file=sys.stderr)
    if digest and hasher.hexdigest() != digest.lower():
        temp.unlink(missing_ok=True)
        raise SystemExit(f"Checksum mismatch for {url}")
    temp.replace(destination)
    return destination


def extract(archive, destination, strip_top=False):
    """Extract, keeping executable bits from zip metadata, optionally dropping the top folder."""
    staging = Path(tempfile.mkdtemp(dir=destination.parent))
    try:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as z:
                for info in z.infolist():
                    path = Path(z.extract(info, staging))
                    mode = info.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        target = z.read(info).decode()
                        path.unlink()
                        path.symlink_to(target)
                    elif mode & 0o111 and not info.is_dir():
                        path.chmod(path.stat().st_mode | 0o755)
        else:
            with tarfile.open(archive) as t:
                t.extractall(staging, filter="tar") if sys.version_info >= (3, 12) else t.extractall(staging)
        source = staging
        if strip_top:
            entries = [p for p in staging.iterdir()]
            if len(entries) == 1 and entries[0].is_dir():
                source = entries[0]
        shutil.rmtree(destination, ignore_errors=True)
        shutil.move(str(source), str(destination))
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def ensure_jdk(base):
    target = base / "jdk17"
    java = target / "bin" / ("javac.exe" if os.name == "nt" else "javac")
    if host_os() == "macosx":
        java = target / "Contents/Home/bin/javac"
    if java.is_file():
        return java.parents[1]
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "aarch64", "arm64": "aarch64"}[platform.machine().lower()]
    os_name = {"windows": "windows", "macosx": "mac", "linux": "linux"}[host_os()]
    api = f"https://api.adoptium.net/v3/assets/latest/17/hotspot?architecture={arch}&image_type=jdk&os={os_name}&vendor=eclipse"
    with urllib.request.urlopen(urllib.request.Request(api, headers={"User-Agent": "shizuka-toolchain"}), timeout=60) as r:
        package = json.load(r)[0]["binary"]["package"]
    archive = download(package["link"], base / "downloads" / package["name"], package["checksum"])
    extract(archive, target, strip_top=True)
    archive.unlink()
    if not java.is_file():
        raise SystemExit(f"JDK layout unexpected under {target}")
    return java.parents[1]


def sdk_index(base):
    index = base / "downloads/repository2-3.xml"
    download(REPOSITORY + "repository2-3.xml", index)
    return ET.parse(index).getroot()


def license_hashes(root):
    return {lic.get("id"): hashlib.sha1((lic.text or "").strip().encode()).hexdigest() for lic in root.findall("license")}


def ensure_sdk(base, packages, accept):
    sdk = base / "android-sdk"
    layout = {
        "platforms;android-35": sdk / "platforms/android-35/android.jar",
        "build-tools;35.0.0": sdk / "build-tools/35.0.0/source.properties",
        "build-tools;34.0.0": sdk / "build-tools/34.0.0/source.properties",
        f"ndk;{NDK_VERSION}": sdk / f"ndk/{NDK_VERSION}/source.properties",
        "platform-tools": sdk / "platform-tools/source.properties",
    }
    missing = [p for p in packages if not layout[p].is_file()]
    if not missing and (sdk / "licenses/android-sdk-license").is_file():
        return sdk
    root = sdk_index(base)
    hashes = license_hashes(root)
    if not (sdk / "licenses/android-sdk-license").is_file():
        if not accept:
            license_text = next(lic.text for lic in root.findall("license") if lic.get("id") == "android-sdk-license")
            print(license_text.strip()[:1500] + "\n...\n(full text: https://developer.android.com/studio/terms)", file=sys.stderr)
            if input("Accept the Android SDK License Agreement? [y/N] ").strip().lower() != "y":
                raise SystemExit("The Android SDK license is required to build.")
        (sdk / "licenses").mkdir(parents=True, exist_ok=True)
        lines = dict.fromkeys((hashes["android-sdk-license"], *KNOWN_LICENSE_HASHES))
        (sdk / "licenses/android-sdk-license").write_text("".join("\n" + h for h in lines))
    for name in missing:
        element = next(
            p for p in root.findall("remotePackage")
            if p.get("path") == name and p.find("uses-license").get("ref") == "android-sdk-license"
        )
        archive = None
        for candidate in element.find("archives"):
            if candidate.findtext("host-os") in (None, host_os()):
                archive = candidate.find("complete")
                break
        if archive is None:
            raise SystemExit(f"No {name} archive for {host_os()}")
        local = download(REPOSITORY + archive.findtext("url"), base / "downloads" / archive.findtext("url"),
                         archive.findtext("checksum"), "sha1")
        destination = sdk.joinpath(*name.split(";"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        log(f"installing {name}")
        extract(local, destination, strip_top=True)
        local.unlink()
        if not layout[name].is_file():
            raise SystemExit(f"{name} layout unexpected under {destination}")
    return sdk


def ensure_apktool(base, java_home):
    folder = base / "apktool"
    jar = folder / "apktool_3.0.3.jar"
    if not jar.is_file():
        download(APKTOOL[0], jar, APKTOOL[1])
    java = java_home / "bin" / ("java.exe" if os.name == "nt" else "java")
    if os.name == "nt":
        wrapper = folder / "apktool.bat"
        wrapper.write_text(f'@echo off\r\n"{java}" -jar "{jar}" %*\r\n')
    else:
        wrapper = folder / "apktool"
        wrapper.write_text(f'#!/bin/sh\nexec "{java}" -jar "{jar}" "$@"\n')
        wrapper.chmod(0o755)
    return wrapper


def ensure_venv(base):
    venv = base / "venv"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    stamp = venv / "requirements.sha256"
    wanted = hashlib.sha256((ROOT / "requirements.txt").read_bytes()).hexdigest()
    if python.is_file() and stamp.is_file() and stamp.read_text().strip() == wanted:
        return python
    if not python.is_file():
        log("creating Python virtualenv")
        try:
            subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        except subprocess.CalledProcessError:
            raise SystemExit("python3 -m venv failed. On Debian/Ubuntu/WSL: sudo apt install python3-venv") from None
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--upgrade", "pip"], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", "-r", str(ROOT / "requirements.txt")], check=True)
    stamp.write_text(wanted + "\n")
    return python


def host_compiler():
    for cxx, cc in (("clang++", "clang"), ("g++", "gcc")):
        if shutil.which(cxx) and shutil.which(cc):
            return shutil.which(cxx), shutil.which(cc)
    return None, None


def prepare(accept=False, adb_only=False):
    base = home()
    base.mkdir(parents=True, exist_ok=True)
    if adb_only:
        sdk = ensure_sdk(base, ("platform-tools",), accept)
        return {"ADB": str(sdk / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb"))}
    if host_os() != "linux":
        raise SystemExit("The full build and its offline checks need Linux (the installer uses WSL on Windows and a container on macOS).")
    cxx, cc = host_compiler()
    if not cxx:
        raise SystemExit("A host C/C++ compiler is required. On Debian/Ubuntu/WSL: sudo apt install clang")
    java_home = ensure_jdk(base)
    sdk = ensure_sdk(base, SDK_PACKAGES, accept)
    apktool = ensure_apktool(base, java_home)
    python = ensure_venv(base)
    prebuilt = next((sdk / f"ndk/{NDK_VERSION}/toolchains/llvm/prebuilt").iterdir())
    keystore = base / "settings-signing/shizuka-settings.jks"
    keystore.parent.mkdir(parents=True, exist_ok=True)
    return {
        "JAVA_HOME": str(java_home),
        "ANDROID_SDK_ROOT": str(sdk),
        "ANDROID_HOME": str(sdk),
        "SHIZUKA_NDK_BIN": str(prebuilt / "bin"),
        "APKTOOL": str(apktool),
        "SHIZUKA_PYTHON": str(python),
        "SHIZUKA_SETTINGS_KEYSTORE": str(keystore),
        "GRADLE_USER_HOME": str(base / "gradle"),
        "CXX": cxx,
        "CC": cc,
        "PATH": os.pathsep.join([str(java_home / "bin"), str(sdk / "platform-tools"), os.environ.get("PATH", "")]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--accept-licenses", action="store_true", help="accept the Android SDK license without asking")
    parser.add_argument("--adb-only", action="store_true")
    parser.add_argument("--json", action="store_true", help="print the environment as JSON")
    args = parser.parse_args()
    env = prepare(args.accept_licenses, args.adb_only)
    if args.json:
        print(json.dumps(env, indent=2))
    else:
        for key, value in env.items():
            print(f"export {key}='{value}'")


if __name__ == "__main__":
    main()
