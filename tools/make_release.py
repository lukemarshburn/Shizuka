# SPDX-License-Identifier: GPL-2.0-only
"""Turn a locally built module ZIP into a redistributable KernelSU release ZIP.

The built ZIP contains patched copies of the phone's proprietary Bluetooth files. The
release ZIP replaces each of them with a SHZDIFF1 delta against the exact stock file;
customize.sh rebuilds the patched file from the phone's own firmware during install and
checks it against the same payloads.sha256 the build produced. Nothing else changes.

    python tools/make_release.py [dist/Shizuka-....zip] [--inputs inputs/<device>]
"""

import argparse
import hashlib
import io
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shizuka import delta  # noqa: E402
from shizuka.project import inputs_dir  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
# Patched files at most this share new bytes; above it a delta is mostly stock code.
MAX_NEW_SHARE = 0.25


def sha(data):
    return hashlib.sha256(data).hexdigest()


def manifest(text):
    rows = {}
    for line in text.splitlines():
        if line.strip():
            digest, name = line.split(None, 1)
            rows[name.strip()] = digest
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("module_zip", nargs="?", help="built ZIP (default: newest dist/Shizuka-*.zip)")
    parser.add_argument("--inputs", help="stock inputs directory (default: SHIZUKA_INPUTS / inputs/)")
    parser.add_argument("--allow-large", action="store_true", help="publish deltas above the new-content limit")
    args = parser.parse_args()

    if args.module_zip:
        source = Path(args.module_zip)
    else:
        built = sorted((p for p in DIST.glob("Shizuka-*.zip") if not p.name.endswith("-release.zip")),
                       key=lambda p: p.stat().st_mtime)
        if not built:
            raise SystemExit("No built module in dist/. Run tools/build_all.py first.")
        source = built[-1]
    stock_dir = Path(args.inputs) if args.inputs else inputs_dir()
    stock_by_hash = {}
    for path in stock_dir.rglob("*"):
        if path.is_file():
            stock_by_hash.setdefault(sha(path.read_bytes()), path)

    with zipfile.ZipFile(source) as built:
        names = built.namelist()
        payloads = manifest(built.read("payloads.sha256").decode())
        stock = manifest(built.read("inputs.sha256").decode())  # device path -> digest
        if "proofs/verified-payloads.sha256" in names:
            raise SystemExit("The built ZIP carries an audio proof; rebuild it with tools/package.py.")
        stock_by_basename = {Path(path).name: (path, digest) for path, digest in stock.items()}
        replaced, rows = {}, []
        for name, expected in sorted(payloads.items()):
            if not name.startswith("patched-"):
                continue  # runtime.prop and other repository-made files ship as-is.
            base = name[len("patched-"):]
            if base not in stock_by_basename:
                raise SystemExit(f"No stock input for {name}")
            device_path, stock_digest = stock_by_basename[base]
            local = stock_by_hash.get(stock_digest)
            if local is None:
                raise SystemExit(f"Stock {base} ({stock_digest}) not found under {stock_dir}")
            old, new = local.read_bytes(), built.read("payload/" + name)
            if sha(new) != expected:
                raise SystemExit(f"{name} differs from payloads.sha256")
            patch = delta.encode(old, new)
            if delta.decode(old, patch) != new:
                raise SystemExit(f"Delta round trip failed for {name}")
            added = delta.new_content(patch)
            share = added / max(len(new), 1)
            print(f"{name}: {len(new):,} bytes -> delta {len(patch):,} bytes, {added:,} new bytes ({share:.1%})")
            if share > MAX_NEW_SHARE and not args.allow_large:
                raise SystemExit(
                    f"{name}: the delta would carry {share:.0%} new bytes, i.e. mostly rebuilt stock code. "
                    "Use --allow-large only if you accept publishing that.")
            replaced["payload/" + name] = (name + ".shzd", patch)
            rows.append(f"{name} {stock_digest} {device_path}\n")

        output = source.with_name(source.stem + "-release.zip")
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as release:
            for info in built.infolist():
                if info.filename in replaced:
                    delta_name, patch = replaced[info.filename]
                    release.writestr("payload/" + delta_name, patch)
                else:
                    release.writestr(info, built.read(info.filename))
            release.writestr("payload/deltas.txt", "".join(rows))

    with zipfile.ZipFile(output) as check:
        if check.testzip() is not None:
            raise SystemExit("Release archive verification failed.")
        leaked = [n for n in check.namelist() if n.startswith("payload/patched-") and not n.endswith((".shzd", ".prop"))]
        if leaked:
            raise SystemExit(f"Release still contains patched binaries: {leaked}")
    print(output)


if __name__ == "__main__":
    main()
