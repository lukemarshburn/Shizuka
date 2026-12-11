# SPDX-License-Identifier: GPL-2.0-only
"""Release deltas: Python encoder, Java on-device patcher and the customize.sh install path."""

import hashlib
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from shizuka import delta  # noqa: E402

try:
    import bsdiff4  # noqa: F401
except ImportError:  # pragma: no cover
    bsdiff4 = None


def sha(data):
    return hashlib.sha256(data).hexdigest()


def java_home():
    for candidate in (os.environ.get("JAVA_HOME"), os.path.dirname(os.path.dirname(shutil.which("javac") or "")) or None):
        if candidate and (pathlib.Path(candidate) / "bin/javac").exists():
            return pathlib.Path(candidate)
    return None


def fixture_pair(seed, size):
    rng = random.Random(seed)
    old = bytearray(rng.randbytes(size))
    new = bytearray(old)
    for _ in range(40):  # in-place hooks
        at = rng.randrange(0, size - 8)
        new[at : at + 4] = rng.randbytes(4)
    new[size // 3 : size // 3] = b"inserted section" * 64  # shifted tail
    new += rng.randbytes(4096)  # appended payload segment
    return bytes(old), bytes(new)


@unittest.skipIf(bsdiff4 is None, "bsdiff4 is not installed")
class Delta(unittest.TestCase):
    def test_round_trip_is_exact_and_small(self):
        old, new = fixture_pair(1, 300_000)
        patch = delta.encode(old, new)
        self.assertEqual(delta.decode(old, patch), new)
        self.assertLess(delta.new_content(patch), 10_000)
        self.assertLess(len(patch), 20_000)

    def test_wrong_stock_file_is_rejected(self):
        old, new = fixture_pair(2, 50_000)
        patch = delta.encode(old, new)
        with self.assertRaises(ValueError):
            delta.decode(old[:-1], patch)

    @unittest.skipIf(java_home() is None, "JDK not available")
    def test_release_zip_installs_through_customize(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        jdk = java_home()
        classes = tmp / "classes"
        subprocess.run([str(jdk / "bin/javac"), "-d", str(classes), str(ROOT / "tools/android/PayloadPatch.java")], check=True)

        # Fake stock firmware and a built module ZIP shaped like tools/package.py output.
        inputs, device = tmp / "inputs", tmp / "device"
        inputs.mkdir(); device.mkdir()
        stock = {}
        payload = {}
        for index, base in enumerate(["libbluetooth_jni.so", "Bluetooth.apk"]):
            old, new = fixture_pair(10 + index, 200_000)
            (inputs / base).write_bytes(old)
            (device / base).write_bytes(old)
            stock[str(device / base)] = sha(old)
            payload["patched-" + base] = new
        payload["runtime.prop"] = b"persist.vendor.qcom.bluetooth.aptxadaptiver2_1_support=true\n"
        policy = b"fake dex"
        built = tmp / "dist/Shizuka-test-0.0.zip"
        built.parent.mkdir()
        with zipfile.ZipFile(built, "w") as z:
            z.writestr("customize.sh", (ROOT / "module/customize.sh").read_text())
            z.writestr("inputs.sha256", "".join(f"{d} {p}\n" for p, d in stock.items()))
            z.writestr("payloads.sha256", "".join(f"{sha(v)} {k}\n" for k, v in sorted(payload.items())))
            z.writestr("policy.dex", policy)
            z.writestr("policy.sha256", sha(policy) + "\n")
            for name, data in payload.items():
                z.writestr("payload/" + name, data)
        result = subprocess.run([sys.executable, str(ROOT / "tools/make_release.py"), str(built), "--inputs", str(inputs)],
                                capture_output=True, text=True, check=True)
        release = pathlib.Path(result.stdout.strip().splitlines()[-1])
        with zipfile.ZipFile(release) as z:
            names = z.namelist()
            self.assertNotIn("payload/patched-libbluetooth_jni.so", names)
            self.assertIn("payload/patched-libbluetooth_jni.so.shzd", names)
            self.assertIn("payload/runtime.prop", names)
            module = tmp / "modules_update/s25"
            z.extractall(module)

        # Simulated KernelSU installer: stub ui_print/abort/set_perm, app_process -> JDK.
        bin_dir = tmp / "bin"; bin_dir.mkdir()
        (bin_dir / "app_process").write_text(
            f'#!/bin/sh\nshift\nexec {jdk}/bin/java -cp {classes} "$@"\n')
        (bin_dir / "app_process").chmod(0o755)
        (bin_dir / "getprop").write_text("#!/bin/sh\necho test\n"); (bin_dir / "getprop").chmod(0o755)
        bb = tmp / "busybox"
        bb.write_text('#!/bin/sh\nexec "$@"\n'); bb.chmod(0o755)
        script = (module / "customize.sh").read_text().replace("/data/adb/ksu/bin/busybox", str(bb))
        prelude = ('ui_print() { echo "$*"; }\nabort() { echo "$*" >&2; exit 1; }\n'
                   'set_perm() { :; }\nset_perm_recursive() { :; }\n')
        env = dict(os.environ, MODPATH=str(module), PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        run = subprocess.run(["sh", "-c", prelude + script], env=env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        for name, data in payload.items():
            self.assertEqual((module / "payload" / name).read_bytes(), data, name)
        self.assertEqual(list((module / "payload").glob("*.shzd")), [])
        self.assertFalse((module / "payload/deltas.txt").exists())

        # A different firmware aborts before writing anything.
        with zipfile.ZipFile(release) as z:
            shutil.rmtree(module); z.extractall(module)
        (device / "Bluetooth.apk").write_bytes(b"other firmware")
        run = subprocess.run(["sh", "-c", prelude + script], env=env, capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("does not match the firmware", run.stdout)
        self.assertFalse((module / "payload/patched-Bluetooth.apk").exists())


if __name__ == "__main__":
    unittest.main()
