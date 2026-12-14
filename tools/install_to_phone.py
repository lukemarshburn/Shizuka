# SPDX-License-Identifier: GPL-2.0-only
"""Plug in the phone, run this, get the module: detect, pull, build, install.

    Windows:  install.bat          macOS / Linux:  ./install.sh  (macOS: install.command)
    (both run: python tools/install_to_phone.py [options])

1. Finds the phone over adb, checks root (KernelSU) and which supported firmware it runs
   by hashing the stock Bluetooth files every profile expects.
2. If Shizuka is active (patched files mounted over stock), offers to restore stock.
3. Pulls the exact stock files into inputs/<profile>/ (never published; git-ignored).
4. Builds and verifies the module on Linux. On Windows this runs inside WSL, on macOS
   inside a Linux container (Docker Desktop, OrbStack, or Colima set up via Homebrew).
   The toolchain is downloaded into a user cache on first use (several GB, once).
5. Installs the ZIP with KernelSU (`ksud module install`) and offers a reboot.

After the reboot: KernelSU -> Shizuka -> Action -> Activate aptX Adaptive, then
"It works - keep it active".
"""

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
MODULE_ID = "s25_aptx_adaptive"
MODULE_DIR = f"/data/adb/modules/{MODULE_ID}"
KSUD = "/data/adb/ksud"
SETTINGS_PACKAGE = "dev.shizuka.settings"
TMP = "/data/local/tmp/shizuka-install"
BUILD_STEPS = ("build_android.py", "build_settings_app.py", "verify_offline.py", "package.py")


class Abort(SystemExit):
    pass


def say(message=""):
    print(message, flush=True)


def step(message):
    say(f"\n==> {message}")


def ask(question, assume_yes):
    if assume_yes:
        say(f"{question} [y/N] y (--yes)")
        return True
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def sha256(path):
    hasher = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


# --------------------------------------------------------------------------- phone side

class Adb:
    def __init__(self, executable, serial=None):
        self.base = [str(executable)] + (["-s", serial] if serial else [])

    def run(self, *args, check=False, timeout=600):
        result = subprocess.run(self.base + list(args), capture_output=True, text=True, timeout=timeout)
        if check and result.returncode:
            raise Abort(f"adb {' '.join(args[:2])} failed: {(result.stderr or result.stdout).strip()}")
        return result

    def devices(self):
        out = subprocess.run(self.base[:1] + ["devices"], capture_output=True, text=True).stdout
        return [line.split("\t") for line in out.splitlines()[1:] if "\t" in line]

    def sh(self, command, root=False, timeout=600):
        """Run on the phone; returns (exit code, stdout). Root commands go through su -c."""
        remote = f"su -c {shlex.quote(command)}" if root else command
        result = self.run("shell", "(" + remote + "); echo \"__rc=$?\"", timeout=timeout)
        lines = result.stdout.replace("\r\n", "\n").rstrip("\n").split("\n")
        code = 255
        if lines and lines[-1].startswith("__rc="):
            code = int(lines.pop()[5:] or 255)
        return code, "\n".join(lines).strip()

    def pull(self, remote, local):
        self.run("pull", remote, str(local), check=True)

    def push(self, local, remote):
        self.run("push", str(local), remote, check=True)


def find_adb(assume_yes):
    for candidate in (os.environ.get("ADB"), shutil.which("adb")):
        if candidate and Path(candidate).is_file():
            return candidate
    if os.name == "nt":
        for folder in (
            Path(os.environ.get("LOCALAPPDATA", "")) / "Android/Sdk/platform-tools",
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Microsoft/WinGet/Packages/Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe/platform-tools",
        ):
            if (folder / "adb.exe").is_file():
                return str(folder / "adb.exe")
    say("adb was not found; downloading Android platform-tools into the Shizuka toolchain folder.")
    import toolchain

    return toolchain.prepare(accept=assume_yes, adb_only=True)["ADB"]


def connect(adb):
    step("Looking for your phone")
    for attempt in range(30):
        devices = adb.devices()
        ready = [d for d in devices if d[1] == "device"]
        if len(ready) == 1 or (adb.base[1:2] == ["-s"] and ready):
            break
        if len(ready) > 1:
            raise Abort("More than one phone is connected; unplug the others or pass --serial.")
        if attempt == 0:
            states = ", ".join(f"{d[0]}: {d[1]}" for d in devices) or "none"
            say(f"  Waiting for an authorized phone (seen: {states}).")
            say("  Enable Developer options -> USB debugging, plug in, and accept the prompt on the phone.")
        time.sleep(2)
    else:
        raise Abort("No authorized phone found.")
    props = {}
    for name in ("ro.product.model", "ro.build.PDA", "ro.build.version.incremental", "ro.build.version.release"):
        props[name] = adb.sh(f"getprop {name}")[1]
    say(f"  {props['ro.product.model']}  firmware {props['ro.build.PDA'] or props['ro.build.version.incremental']}"
        f"  Android {props['ro.build.version.release']}")
    say("  Checking root access - approve the Superuser request on the phone if it appears.")
    code, out = adb.sh("id", root=True, timeout=60)
    if code != 0 or "uid=0" not in out:
        raise Abort("Root is not available to adb. In KernelSU -> Superuser, allow 'Shell' (com.android.shell).")
    if adb.sh(f"test -x {KSUD}", root=True)[0] != 0:
        raise Abort("KernelSU (ksud) was not found. This module installs only through KernelSU.")
    return props


def module_active(adb):
    return adb.sh(f"test -f {MODULE_DIR}/state/active", root=True)[0] == 0


def restore_stock(adb, assume_yes):
    say("  Shizuka is active, so the phone currently shows the patched files instead of stock.")
    if not ask("  Restore the stock Bluetooth session now (Bluetooth restarts)?", assume_yes):
        raise Abort("Stock files are needed to build. Restore stock in the app, then run this again.")
    code, out = adb.sh(f"sh {MODULE_DIR}/control.sh rollback", root=True, timeout=300)
    say("  " + (out.splitlines()[-1] if out else f"rollback exit {code}"))
    if module_active(adb):
        raise Abort("Shizuka is still active after rollback; reboot the phone and run this again.")


def load_profiles():
    profiles = []
    for path in sorted((ROOT / "profiles").glob("*/profile.json")):
        data = json.loads(path.read_text())
        if isinstance(data.get("targets"), list) and data.get("payloads"):
            profiles.append((path.parent.name, data))
    return profiles


def device_hashes(adb, paths):
    quoted = " ".join(shlex.quote(p) for p in paths)
    _, out = adb.sh(f"sha256sum {quoted} 2>/dev/null", root=True)
    found = {}
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            found[parts[1].strip()] = parts[0]
    return found


def match_profile(adb, wanted=None):
    step("Matching the phone's firmware to a supported profile")
    profiles = load_profiles()
    if wanted:
        profiles = [p for p in profiles if p[0] == wanted]
        if not profiles:
            raise Abort(f"No profile named {wanted}")
    report = []
    for name, data in profiles:
        paths = [t["path"] for t in data["targets"]]
        hashes = device_hashes(adb, paths)
        bad = [t["path"] for t in data["targets"] if hashes.get(t["path"]) != t["sha256"]]
        if not bad:
            say(f"  Supported: {name}")
            return name, data
        report.append((name, len(paths) - len(bad), len(paths), bad))
    say("  This firmware does not match any supported profile:")
    for name, good, total, bad in report:
        say(f"    {name}: {good}/{total} stock files match; differs: {', '.join(Path(b).name for b in bad)}")
    raise Abort("Unsupported firmware. Each firmware needs its own reviewed profile (see docs/PORTING.md).")


def cached_inputs(props, wanted=None):
    """A profile whose every stock file is already in inputs/<profile>/ with the exact hash."""
    model = props.get("ro.product.model", "").replace("-", "").lower()
    for name, data in load_profiles():
        if wanted and name != wanted:
            continue
        if not wanted and model and model not in name.replace("-", "").lower():
            continue
        folder = ROOT / "inputs" / name
        if all((folder / t["local_file"]).is_file() and sha256(folder / t["local_file"]) == t["sha256"]
               for t in data["targets"]):
            return name, data
    return None


def pull_inputs(adb, name, data):
    step("Copying the stock Bluetooth files from the phone")
    destination = ROOT / "inputs" / name
    destination.mkdir(parents=True, exist_ok=True)
    adb.sh(f"rm -rf {TMP} && mkdir -p {TMP}", root=True)
    try:
        for target in data["targets"]:
            local = destination / target["local_file"]
            if local.is_file() and sha256(local) == target["sha256"]:
                say(f"  {target['local_file']}: already here")
                continue
            temp = f"{TMP}/{target['local_file']}"
            code, out = adb.sh(f"cp {shlex.quote(target['path'])} {temp} && chmod 0644 {temp}", root=True)
            if code:
                raise Abort(f"Could not read {target['path']}: {out}")
            adb.pull(temp, local)
            if sha256(local) != target["sha256"]:
                local.unlink()
                raise Abort(f"{target['local_file']} changed while copying; run again.")
            say(f"  {target['local_file']}: ok")
    finally:
        adb.sh(f"rm -rf {TMP}", root=True)
    return destination


def install(adb, module_zip, new_signing_key, assume_yes):
    step("Installing the module with KernelSU")
    if module_active(adb):
        # Replacing the module while its payloads are mounted strands those mounts
        # (the new module has no record of them). Restore stock first.
        restore_stock(adb, assume_yes)
    remote = f"{TMP}/{module_zip.name}"
    adb.sh(f"rm -rf {TMP}; mkdir -p {TMP}; chmod 0777 {TMP}", root=True)
    adb.push(module_zip, remote)
    try:
        code, out = adb.sh(f"{KSUD} module install {shlex.quote(remote)}", root=True, timeout=900)
        for line in out.splitlines()[-12:]:
            say("  | " + line)
        if code:
            raise Abort("KernelSU refused the module (see the log above). Nothing was changed.")
    finally:
        adb.sh(f"rm -rf {TMP}", root=True)
    if new_signing_key:
        code, out = adb.sh(f"pm list packages {SETTINGS_PACKAGE}")
        if f"package:{SETTINGS_PACKAGE}" in out.split():
            say("  The settings app on the phone was signed by a different build; removing it.")
            say("  Action reinstalls it from the new module. Module settings in /data/adb/shizuka are kept.")
            adb.sh(f"pm uninstall {SETTINGS_PACKAGE}", root=True)
    say("  Installed. KernelSU applies it after a reboot.")
    if ask("Reboot the phone now?", assume_yes):
        adb.run("reboot")
        say("  Rebooting.")


# --------------------------------------------------------------------------- build side

def migrate_signing_key(keystore):
    """Keep the settings app signature of an earlier local build, if there is one."""
    old = ROOT / "build/settings-signing/shizuka-settings.jks"
    if not keystore.is_file() and old.is_file():
        keystore.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(old, keystore)
        say(f"  Reusing the settings signing key from {old}")


def build_here(profile, inputs, assume_yes):
    """Linux build: toolchain, then the full build/verify/package pipeline."""
    import toolchain

    step("Preparing the build toolchain (first run downloads several GB)")
    env = dict(os.environ)
    env.update(toolchain.prepare(accept=assume_yes))
    keystore = Path(env["SHIZUKA_SETTINGS_KEYSTORE"])
    migrate_signing_key(keystore)
    new_key = not keystore.is_file()
    env.update(SHIZUKA_PROFILE=profile, SHIZUKA_INPUTS=str(inputs))
    started = time.time()
    for script in BUILD_STEPS:
        step(f"Build: {script}")
        result = subprocess.run([env["SHIZUKA_PYTHON"], str(ROOT / "tools" / script)], cwd=ROOT, env=env)
        if result.returncode:
            raise Abort(f"{script} failed (exit {result.returncode}). The phone was not changed.")
    built = [p for p in (ROOT / "dist").glob("Shizuka-*.zip")
             if not p.name.endswith("-release.zip") and p.stat().st_mtime >= started]
    if len(built) != 1:
        raise Abort("The build did not produce exactly one module ZIP in dist/.")
    say(f"  Built {built[0].name}")
    return built[0], new_key


def wsl(*args, user=None, check=True, capture=False):
    command = ["wsl.exe"] + (["-u", user] if user else []) + ["-e"] + list(args)
    result = subprocess.run(command, capture_output=capture, text=True)
    if check and result.returncode:
        raise Abort(f"WSL command failed: {' '.join(args)[:120]}")
    return result


def build_in_wsl(profile, inputs, assume_yes):
    """Windows: copy the project into the WSL home (fast, case-sensitive) and build there."""
    step("Building inside WSL (Linux)")
    if not shutil.which("wsl.exe"):
        raise Abort("WSL is required to build on Windows. In an admin terminal run: wsl --install -d Ubuntu\n"
                    "then reboot, open Ubuntu once to create a user, and run install.bat again.")
    probe = wsl("sh", "-c", "uname -s", check=False, capture=True)
    if probe.returncode or "Linux" not in probe.stdout:
        raise Abort("WSL has no Linux distribution yet. Run: wsl --install -d Ubuntu (admin), reboot, open Ubuntu "
                    "once, then run install.bat again.")
    deps = wsl("sh", "-c", "python3 -c 'import venv, ensurepip' && (command -v clang++ || command -v g++) "
               "&& (command -v clang || command -v gcc)", check=False, capture=True)
    if deps.returncode:
        say("  Installing python3-venv and clang in WSL (one time).")
        wsl("sh", "-c", "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "
            "python3 python3-venv build-essential clang", user="root")
    source = wsl("wslpath", "-a", str(ROOT), capture=True).stdout.strip()
    work = "$HOME/.cache/shizuka/src"
    say("  Copying the project into WSL")
    wsl("sh", "-c", f"mkdir -p {work} && cd {shlex.quote(source)} && "
        f"tar --exclude=./.git --exclude=./build --exclude=./dist --exclude=./.venv -cf - . | tar -C {work} -xf - && "
        f"find {work} \\( -name '*.sh' -o -name gradlew \\) -print0 | xargs -0 sed -i 's/\\r$//'")
    old_key = ROOT / "build/settings-signing/shizuka-settings.jks"
    if old_key.is_file():
        key = wsl("wslpath", "-a", str(old_key), capture=True).stdout.strip()
        wsl("sh", "-c", f"mkdir -p {work}/build/settings-signing && cp -n {shlex.quote(key)} {work}/build/settings-signing/")
    flags = " --yes" if assume_yes else ""
    inputs_rel = inputs.relative_to(ROOT).as_posix()
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist/last-build.json").unlink(missing_ok=True)
    dist = wsl("wslpath", "-a", str(ROOT / "dist"), capture=True).stdout.strip()
    result = subprocess.run(["wsl.exe", "-e", "bash", "-lc",
                             f"cd {work} && python3 tools/install_to_phone.py --build-only --profile {profile} "
                             f"--inputs {shlex.quote(inputs_rel)} --copy-to {shlex.quote(dist)}{flags}"])
    if result.returncode:
        raise Abort("The WSL build failed (see above). The phone was not changed.")
    info = json.loads((ROOT / "dist/last-build.json").read_text())
    return ROOT / "dist" / info["zip"], info["new_signing_key"]


def docker_ready():
    docker = shutil.which("docker")
    return bool(docker) and subprocess.run([docker, "info"], capture_output=True).returncode == 0


def ensure_docker(assume_yes):
    """macOS: use a running Docker (Desktop, OrbStack, Colima); otherwise set up Colima via Homebrew."""
    if docker_ready():
        return
    brew = shutil.which("brew") or next((p for p in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew") if Path(p).is_file()), None)
    if not shutil.which("colima"):
        if not brew:
            raise Abort("Building on macOS needs a Linux container. Install Docker Desktop or OrbStack, or install "
                        "Homebrew (https://brew.sh) and run this again to set up Colima automatically.")
        say("  No container runtime found. Colima (a small Linux VM) and the docker CLI can be installed with Homebrew.")
        if not ask("  Install colima and docker with Homebrew now?", assume_yes):
            raise Abort("A Linux container is required to build on macOS.")
        subprocess.run([brew, "install", "colima", "docker"], check=True)
    colima = shutil.which("colima") or str(Path(brew or "/opt/homebrew/bin/brew").parent / "colima")
    say("  Starting Colima (first start downloads a small Linux VM image).")
    command = [colima, "start", "--cpu", str(max(2, min(8, os.cpu_count() or 4))), "--memory", "6", "--disk", "60"]
    if os.uname().machine == "arm64":
        command += ["--vm-type", "vz", "--vz-rosetta"]  # x86_64 Android host tools run through Rosetta
    if subprocess.run(command).returncode or not docker_ready():
        raise Abort("Colima did not start. Try `colima delete` and run this again, or install OrbStack.")


def build_in_container(profile, inputs, assume_yes):
    """macOS (or --container): run the Linux build in a container with the project bind-mounted."""
    step("Building inside a Linux container")
    ensure_docker(assume_yes)
    dockerfile = ROOT / "tools/docker/Dockerfile"
    tag = "shizuka-build:" + sha256(dockerfile)[:12]
    if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode:
        say(f"  Creating the build image {tag} (one time)")
        subprocess.run(["docker", "build", "-t", tag, "-f", str(dockerfile), str(dockerfile.parent)], check=True)
    if sys.platform == "darwin":
        cache = Path.home() / "Library/Caches/shizuka-toolchain-linux"
    else:
        cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "shizuka-toolchain-container"
    cache.mkdir(parents=True, exist_ok=True)
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist/last-build.json").unlink(missing_ok=True)
    command = ["docker", "run", "--rm", "-v", f"{ROOT}:/src", "-v", f"{cache}:/cache", "-w", "/src", tag,
               "python3", "tools/install_to_phone.py", "--build-only", "--profile", profile,
               "--inputs", inputs.relative_to(ROOT).as_posix()] + (["--yes"] if assume_yes else [])
    if sys.stdin.isatty():
        command[2:2] = ["-it"]
    if subprocess.run(command).returncode:
        raise Abort("The container build failed (see above). The phone was not changed.")
    info = json.loads((ROOT / "dist/last-build.json").read_text())
    return ROOT / "dist" / info["zip"], info["new_signing_key"]


# --------------------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--serial", help="adb serial when several phones are connected")
    parser.add_argument("--yes", action="store_true", help="answer yes to every question (licenses, rollback, reboot)")
    parser.add_argument("--profile", help="force a profile instead of detecting it")
    parser.add_argument("--no-install", action="store_true", help="build only; leave the ZIP in dist/")
    parser.add_argument("--zip", help="skip building and install this module ZIP")
    parser.add_argument("--container", action="store_true", help="build in a Docker container (default on macOS)")
    parser.add_argument("--build-only", action="store_true", help=argparse.SUPPRESS)  # used inside WSL
    parser.add_argument("--inputs", help=argparse.SUPPRESS)
    parser.add_argument("--copy-to", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.build_only:
        module_zip, new_key = build_here(args.profile, ROOT / args.inputs, args.yes)
        out = Path(args.copy_to) if args.copy_to else ROOT / "dist"
        out.mkdir(exist_ok=True)
        if args.copy_to:
            shutil.copy2(module_zip, out / module_zip.name)
        (out / "last-build.json").write_text(json.dumps({"zip": module_zip.name, "new_signing_key": new_key}))
        return

    adb = Adb(find_adb(args.yes), args.serial)
    props = connect(adb)
    cached = None
    if module_active(adb):
        # Stock copies verified on an earlier run make a rollback unnecessary.
        cached = cached_inputs(props, args.profile)
        if cached:
            say(f"  Shizuka is active; using the verified stock copies in inputs/{cached[0]}.")
        else:
            restore_stock(adb, args.yes)
    profile, data = cached or match_profile(adb, args.profile)
    if args.zip:
        module_zip, new_key = Path(args.zip).resolve(), False
    else:
        inputs = ROOT / "inputs" / profile if cached else pull_inputs(adb, profile, data)
        if args.container or sys.platform == "darwin":
            module_zip, new_key = build_in_container(profile, inputs, args.yes)
        elif sys.platform == "linux":
            module_zip, new_key = build_here(profile, inputs, args.yes)
        elif os.name == "nt":
            module_zip, new_key = build_in_wsl(profile, inputs, args.yes)
        else:
            raise Abort("Unsupported host. Use --container with Docker, or --zip with a module built elsewhere.")
    if args.no_install:
        say(f"\nModule ready: {module_zip}")
        return
    connect(adb)  # the phone may have been unplugged during a long first build
    install(adb, module_zip, new_key, args.yes)
    say("\nDone. After the reboot: KernelSU -> Modules -> Shizuka -> Action -> Activate aptX Adaptive,")
    say("play something on your headset, then tap 'It works - keep it active'.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
