#!/usr/bin/env python3
"""Put bare Plaud Opus audio in an Ogg container, and prove that nothing got lost.

Since 12 December 2026 Plaud hands out NotePin S recordings as bare Opus packets, without a
container, and no player opens those. This adds the container and leaves the packets alone:
nothing is decoded or encoded again. The SHA-256 of the bare original goes into the file as a
tag (RAW_SHA256), so `check` can prove that it is all in there, also when the original is gone.

  plaud_opus.py wrap BARE OUT [PLAUD_ID]   write OUT and check it against BARE
  plaud_opus.py check FILE...              take the container off and compare the hash
  plaud_opus.py unwrap FILE BARE           write the bare original back, byte for byte
  plaud_opus.py folder AUDIO [SECONDS]     wrap every bare .opus under AUDIO in place; the
                                           originals move to AUDIO/_to_delete/ruwe-opus/

Nothing is ever overwritten or deleted.
"""
import datetime as dt
import hashlib
import os
import struct
import sys
import time
import unicodedata
import zlib

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Europe/Amsterdam")
except Exception:
    TZ = None  # the clock of this machine

FRAME = 80             # bytes per packet: 20 ms, mono, 32 kbit/s
TOC = 0xB8             # first byte of every packet: CELT, 20 ms, mono, one frame
SAMPLES = 960          # 20 ms on Opus' fixed 48 kHz clock
PER_PAGE = 50          # packets per Ogg page: one second
STREAM = 0x504C4155    # stream number, any fixed value will do
VENDOR = b"plaud_opus.py: container added, audio not re-encoded"
WRAP_LOG = "ingepakt.tsv"
ORIGINALS = os.path.join("_to_delete", "ruwe-opus")
_REV = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def _crc(data):
    """Ogg's CRC-32 is the one from zlib with all bits mirrored and without the inversions."""
    c = zlib.crc32(data.translate(_REV), 0xFFFFFFFF) ^ 0xFFFFFFFF
    return int(f"{c:032b}"[::-1], 2)


def _page(packets, granule, seq, flags):
    lacing = b"".join(b"\xff" * (len(p) // 255) + bytes([len(p) % 255]) for p in packets)
    body = b"".join(packets)
    head = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, STREAM, seq, 0, len(lacing)) + lacing
    return head[:22] + struct.pack("<I", _crc(head + body)) + head[26:] + body


def is_ogg(data):
    return data[:4] == b"OggS"


def is_bare(data):
    """True when the data is nothing but 80-byte Opus packets of the kind the NotePin S makes."""
    n = len(data) // FRAME
    return n > 0 and len(data) == n * FRAME and data[::FRAME] == bytes([TOC]) * n


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wrap(bare, plaud_id=""):
    """The bare packets in an Ogg container. The same input always gives the same bytes."""
    if not is_bare(bare):
        raise ValueError("not the bare Opus that the NotePin S makes")
    tags = [b"RAW_SHA256=" + sha(bare).encode()]
    if plaud_id:
        tags.append(b"PLAUD_ID=" + plaud_id.encode())
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, 1, 0, 16000, 0, 0)
    comment = (b"OpusTags" + struct.pack("<I", len(VENDOR)) + VENDOR + struct.pack("<I", len(tags))
               + b"".join(struct.pack("<I", len(t)) + t for t in tags))
    out = [_page([head], 0, 0, 2), _page([comment], 0, 1, 0)]
    step = FRAME * PER_PAGE
    for seq, pos in enumerate(range(0, len(bare), step), start=2):
        body = bare[pos:pos + step]
        end = pos + len(body)
        packets = [body[i:i + FRAME] for i in range(0, len(body), FRAME)]
        out.append(_page(packets, end // FRAME * SAMPLES, seq, 4 if end == len(bare) else 0))
    return b"".join(out)


def unwrap(data):
    """(bare packets, tags) out of an Ogg file. Raises when a page is damaged or missing."""
    packets, begun, pos, expect = [], b"", 0, 0
    while pos < len(data):
        if data[pos:pos + 4] != b"OggS":
            raise ValueError(f"no Ogg page at byte {pos}")
        _, _, _, _, seq, crc, n = struct.unpack("<BBqIIIB", data[pos + 4:pos + 27])
        start = pos + 27 + n
        lacing = data[pos + 27:start]
        end = start + sum(lacing)
        page = data[pos:end]
        if len(page) != 27 + n + sum(lacing) or _crc(page[:22] + bytes(4) + page[26:]) != crc:
            raise ValueError(f"damaged Ogg page at byte {pos}")
        if seq != expect:
            raise ValueError(f"page {expect} is missing")
        for size in lacing:
            begun += data[start:start + size]
            start += size
            if size < 255:
                packets.append(begun)
                begun = b""
        pos, expect = end, expect + 1
    if len(packets) < 2 or packets[0][:8] != b"OpusHead" or packets[1][:8] != b"OpusTags":
        raise ValueError("no Opus stream in here")
    c, tags = packets[1], {}
    p = 12 + struct.unpack("<I", c[8:12])[0]
    count, p = struct.unpack("<I", c[p:p + 4])[0], p + 4
    for _ in range(count):
        size = struct.unpack("<I", c[p:p + 4])[0]
        key, _, value = c[p + 4:p + 4 + size].partition(b"=")
        tags[key.decode()] = value.decode()
        p += 4 + size
    return b"".join(packets[2:]), tags


def read(path, fresh=False):
    with open(path, "rb") as f:
        if fresh and hasattr(os, "posix_fadvise"):  # what is on the disk, not what is in memory
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        return f.read()


def nfc(name):
    """One way of writing accents: macOS may hand out an e and a loose accent for a single letter."""
    return unicodedata.normalize("NFC", name)


def log_wrap(root, file_id, name, bare, size, original=""):
    """One line per wrapped file in ingepakt.tsv, next to audio.tsv."""
    path = os.path.join(root, WRAP_LOG)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write("file_id\tbestand\tbytes_kaal\tsha256_kaal\tbytes_ingepakt\torigineel\tingepakt_op\n")
        f.write("\t".join([file_id, name, str(len(bare)), sha(bare), str(size), original,
                           dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")]) + "\n")


def wrap_folder(root, seconds=None):
    """Wrap every bare .opus under root. Stops after `seconds`; run it again to go on."""
    t0, ids = time.time(), {}
    log = os.path.join(root, "audio.tsv")
    if os.path.exists(log):
        with open(log, encoding="utf-8") as f:
            for line in f:
                c = line.rstrip("\n").split("\t")
                if len(c) > 6:
                    ids[nfc(c[6])] = c[0]
    done, left, odd = 0, 0, []
    for folder, dirs, names in os.walk(root):  # do not sort the walk itself: that undoes the skipping
        dirs[:] = sorted(d for d in dirs if not d.startswith(("_", ".", "#", "@")))
        for name in sorted(names):
            if not name.endswith(".opus") or name.startswith("."):
                continue
            path = os.path.join(folder, name)
            here = os.path.relpath(path, root)
            rel = nfc(here)
            with open(path, "rb") as f:
                if is_ogg(f.read(4)):
                    continue
            if seconds and time.time() - t0 > seconds:
                left += 1
                continue
            bare = read(path)
            if not is_bare(bare):
                odd.append(rel)
                continue
            part = os.path.join(folder, f".{name}.part")
            with open(part, "wb") as f:
                f.write(wrap(bare, ids.get(rel, "")))
                f.flush()
                os.fsync(f.fileno())
            if unwrap(read(part, fresh=True))[0] != bare:
                raise RuntimeError(f"check failed, original left alone: {rel}")
            keep = os.path.join(root, ORIGINALS, here)
            if os.path.exists(keep):
                raise RuntimeError(f"already there, original left alone: {keep}")
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            stat = os.stat(path)
            os.rename(path, keep)
            os.rename(part, path)
            os.utime(path, (stat.st_atime, stat.st_mtime))
            log_wrap(root, ids.get(rel, ""), rel, bare, os.path.getsize(path),
                     nfc(os.path.relpath(keep, root)))
            done += 1
    print(f"wrapped {done}, left {left}, unknown format {len(odd)}, {time.time() - t0:.0f} s")
    for rel in odd:
        print("  unknown format:", rel)


def main():
    a = sys.argv[1:]
    if len(a) in (3, 4) and a[0] == "wrap":
        bare = read(a[1])
        with open(a[2], "xb") as f:
            f.write(wrap(bare, a[3] if len(a) == 4 else ""))
        print("ok, all of it is in there" if unwrap(read(a[2]))[0] == bare else "FAILED")
    elif len(a) >= 2 and a[0] == "check":
        for path in a[1:]:
            bare, tags = unwrap(read(path))
            good = tags.get("RAW_SHA256") == sha(bare)
            print("ok    " if good else "FAILED", sha(bare), path)
    elif len(a) == 3 and a[0] == "unwrap":
        with open(a[2], "xb") as f:
            f.write(unwrap(read(a[1]))[0])
    elif len(a) in (2, 3) and a[0] == "folder":
        wrap_folder(a[1], float(a[2]) if len(a) == 3 else None)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
