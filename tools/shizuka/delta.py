# SPDX-License-Identifier: GPL-2.0-only
"""SHZDIFF1: bsdiff controls with deflate-compressed blocks, decodable by PayloadPatch.java.

Layout: b"SHZDIFF1", old size (u64 BE), new size (u64 BE), then one zlib stream with
  control count (u32 BE), count * (x, y, z) (s64 BE), diff length (u64 BE), diff bytes,
  extra length (u64 BE), extra bytes.
Each control copies x bytes of old+diff, appends y extra bytes, then seeks old by z.
"""

import struct
import zlib

MAGIC = b"SHZDIFF1"


def encode(old: bytes, new: bytes) -> bytes:
    try:
        import bsdiff4.core as core
        from bsdiff4.format import unpack_control_block
    except ImportError as error:  # pragma: no cover - depends on the host
        raise SystemExit("pip install bsdiff4 (see requirements.txt)") from error
    control, diff, extra = core.diff(old, new)
    controls = list(unpack_control_block(control))
    body = bytearray(struct.pack(">I", len(controls)))
    for x, y, z in controls:
        body += struct.pack(">qqq", x, y, z)
    body += struct.pack(">Q", len(diff)) + diff + struct.pack(">Q", len(extra)) + extra
    return MAGIC + struct.pack(">QQ", len(old), len(new)) + zlib.compress(bytes(body), 9)


def decode(old: bytes, delta: bytes) -> bytes:
    if delta[:8] != MAGIC:
        raise ValueError("not a SHZDIFF1 delta")
    old_size, new_size = struct.unpack(">QQ", delta[8:24])
    if old_size != len(old):
        raise ValueError("stock file size differs from the delta's base")
    body = zlib.decompress(delta[24:])
    (count,) = struct.unpack_from(">I", body, 0)
    pos = 4
    controls = [struct.unpack_from(">qqq", body, pos + 24 * i) for i in range(count)]
    pos += 24 * count
    (diff_len,) = struct.unpack_from(">Q", body, pos)
    diff = body[pos + 8 : pos + 8 + diff_len]
    pos += 8 + diff_len
    (extra_len,) = struct.unpack_from(">Q", body, pos)
    extra = body[pos + 8 : pos + 8 + extra_len]
    out = bytearray()
    old_pos = diff_pos = extra_pos = 0
    for x, y, z in controls:
        if x < 0 or y < 0 or old_pos < 0 or old_pos + x > len(old):
            raise ValueError("corrupt delta control")
        out += bytes((a + b) & 0xFF for a, b in zip(old[old_pos : old_pos + x], diff[diff_pos : diff_pos + x]))
        diff_pos += x
        out += extra[extra_pos : extra_pos + y]
        extra_pos += y
        old_pos += x + z
    if len(out) != new_size:
        raise ValueError("delta output size mismatch")
    return bytes(out)


def new_content(delta: bytes) -> int:
    """Bytes the delta itself contributes (non-zero diff bytes plus extra bytes)."""
    body = zlib.decompress(delta[24:])
    (count,) = struct.unpack_from(">I", body, 0)
    pos = 4 + 24 * count
    (diff_len,) = struct.unpack_from(">Q", body, pos)
    diff = body[pos + 8 : pos + 8 + diff_len]
    pos += 8 + diff_len
    (extra_len,) = struct.unpack_from(">Q", body, pos)
    return diff_len - diff.count(0) + extra_len
