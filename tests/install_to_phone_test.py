# SPDX-License-Identifier: GPL-2.0-only
"""install_to_phone.py phone-side flow against a fake adb backed by a local directory."""

import hashlib
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import install_to_phone as installer  # noqa: E402

PREFIXES = ("/apex/", "/vendor/", "/data/", "/system/")


class FakeAdb(installer.Adb):
    """Runs phone commands with sh on the host, with absolute phone paths moved under a sandbox."""

    def __init__(self, sandbox, root=True):
        self.sandbox = pathlib.Path(sandbox)
        self.base = ["adb"]
        self.root = root
        self.log = []

    def devices(self):
        return [["FAKE", "device"]]

    def sh(self, command, root=False, timeout=600):
        self.log.append((root, command))
        if command.startswith("getprop"):
            return 0, {"ro.product.model": "SM-S948U1", "ro.build.PDA": "S948U1UEU5BZJA"}.get(command.split()[1], "")
        if root and not self.root:
            return 1, "Permission denied"
        if command == "id":
            return 0, "uid=0(root) gid=0(root)"
        local = " " + command
        for prefix in PREFIXES:
            local = local.replace(" " + prefix, " " + str(self.sandbox) + prefix)
            local = local.replace("'" + prefix, "'" + str(self.sandbox) + prefix)
        result = subprocess.run(["sh", "-c", local.strip()], capture_output=True, text=True)
        out = result.stdout.replace(str(self.sandbox), "")
        return result.returncode, out.strip()

    def pull(self, remote, local):
        shutil.copy2(str(self.sandbox) + remote, local)

    def push(self, local, remote):
        shutil.copy2(local, str(self.sandbox) + remote)

    def run(self, *args, **kwargs):
        self.log.append((False, " ".join(args)))
        return subprocess.CompletedProcess(args, 0, "", "")


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Installer(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.phone = self.tmp / "phone"
        self.repo = self.tmp / "repo"
        profile_dir = self.repo / "profiles/test-phone"
        profile_dir.mkdir(parents=True)
        self.files = {"/apex/com.android.bt/lib64/libbluetooth_jni.so": b"stock jni",
                      "/vendor/lib64/libbluetooth_audio_session_aidl.so": b"stock hal"}
        targets = []
        for path, data in self.files.items():
            local = pathlib.Path(str(self.phone) + path)
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(data)
            targets.append({"path": path, "sha256": sha(data), "local_file": pathlib.Path(path).name, "role": "patch"})
        (profile_dir / "profile.json").write_text(json.dumps({"targets": targets, "payloads": {"native": "x"}}))
        ksud = self.phone / "data/adb/ksud"
        ksud.parent.mkdir(parents=True)
        ksud.write_text('#!/bin/sh\n[ "$1 $2" = "module install" ] && [ -f "$3" ] && cp "$3" "$(dirname "$0")/installed.zip" && echo "- Module installed"\n')
        ksud.chmod(0o755)
        (self.phone / "data/local/tmp").mkdir(parents=True)
        patcher = mock.patch.object(installer, "ROOT", self.repo)
        patcher.start()
        self.addCleanup(patcher.stop)

    def quiet(self, fn, *args):
        with redirect_stdout(io.StringIO()) as out:
            value = fn(*args)
        return value, out.getvalue()

    def test_connect_requires_root_and_kernelsu(self):
        self.quiet(installer.connect, FakeAdb(self.phone))
        with self.assertRaises(installer.Abort):
            self.quiet(installer.connect, FakeAdb(self.phone, root=False))
        (self.phone / "data/adb/ksud").unlink()
        with self.assertRaisesRegex(installer.Abort, "KernelSU"):
            self.quiet(installer.connect, FakeAdb(self.phone))

    def test_profile_match_pull_and_install(self):
        adb = FakeAdb(self.phone)
        (name, data), _ = self.quiet(installer.match_profile, adb)
        self.assertEqual(name, "test-phone")
        inputs, _ = self.quiet(installer.pull_inputs, adb, name, data)
        for path, content in self.files.items():
            self.assertEqual((inputs / pathlib.Path(path).name).read_bytes(), content)
        self.assertFalse((self.phone / "data/local/tmp/shizuka-install").exists())
        module = self.tmp / "Shizuka-test.zip"
        module.write_bytes(b"zip")
        _, out = self.quiet(installer.install, adb, module, False, False)
        self.assertEqual((self.phone / "data/adb/installed.zip").read_bytes(), b"zip")
        self.assertIn("Module installed", out)
        self.assertNotIn((False, "reboot"), adb.log)  # declined without --yes (stdin is not a tty)

    def test_unsupported_firmware_reports_which_files_differ(self):
        pathlib.Path(str(self.phone) + "/vendor/lib64/libbluetooth_audio_session_aidl.so").write_bytes(b"other")
        with self.assertRaisesRegex(installer.Abort, "Unsupported firmware"):
            _, out = self.quiet(installer.match_profile, FakeAdb(self.phone))

    def test_active_module_is_detected_and_rollback_is_required(self):
        state = self.phone / "data/adb/modules/s25_aptx_adaptive/state"
        state.mkdir(parents=True)
        (state / "active").touch()
        (state.parent / "control.sh").write_text('rm -f "$(dirname "$0")/state/active"; echo restored stock\n')
        adb = FakeAdb(self.phone)
        self.assertTrue(installer.module_active(adb))
        with self.assertRaises(installer.Abort):
            self.quiet(installer.restore_stock, adb, False)
        self.assertTrue(installer.module_active(adb))
        self.quiet(installer.restore_stock, adb, True)
        self.assertFalse(installer.module_active(adb))

    def test_real_adb_wrapper_parses_exit_codes(self):
        fake = self.tmp / "adb"
        fake.write_text('#!/bin/sh\nshift\nexec sh -c "$*"\n')
        fake.chmod(0o755)
        adb = installer.Adb(fake)
        self.assertEqual(adb.sh("echo hi"), (0, "hi"))
        self.assertEqual(adb.sh("exit 3")[0], 3)


if __name__ == "__main__":
    unittest.main()
