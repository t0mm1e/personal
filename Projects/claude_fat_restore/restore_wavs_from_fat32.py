#!/usr/bin/env python3
"""restore_wavs_from_fat32: get deleted WAV recordings back from an image of a FAT32 volume.

https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce

usage:  restore_wavs_from_fat32.py mic.img                     list what can still be found
        restore_wavs_from_fat32.py mic.img --out restored      write the recordings to a new directory
        restore_wavs_from_fat32.py mic.img --compare backup    compare them with files of the same name there
        restore_wavs_from_fat32.py mic.img --match 261225      only names with this text in them

The image is only read, and nothing that exists is overwritten. Needs nothing but Python 3.
"""
import argparse
import hashlib
import os
import struct
import sys
import time
from array import array
from typing import NamedTuple

# The top byte of a 32-bit float is its sign and most of its exponent. These stand for sizes from 3e-11 up
# to 128. Sound from a microphone stays within that; text, tables and padding do not.
SOUND = bytes(sign | top for sign in (0x00, 0x80) for top in range(0x2E, 0x43))


class Entry(NamedTuple):
    name: str
    start: int  # first cluster
    size: int
    modified: float


class Wav(NamedTuple):
    kind: int  # 1 = whole numbers, 3 = floats
    channels: int
    rate: int
    bits: int
    start: int  # of the samples, in the file
    end: int


class Fat32:
    """Read-only view of a FAT32 volume, in an image or on a raw device."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_RDONLY)
        self.base = 0
        boot = self.read(0, 512)
        if boot[82:87] != b"FAT32" and boot[510:512] == b"\x55\xaa":
            for i in range(446, 510, 16):  # a whole disk: use its first FAT32 partition
                if boot[i + 4] in (0x0B, 0x0C):
                    self.base = struct.unpack_from("<I", boot, i + 8)[0] * 512
                    boot = self.read(0, 512)
                    break
        if boot[82:87] != b"FAT32":
            sys.exit(f"{path}: no FAT32 volume in here")
        sector, per_cluster, reserved, copies = struct.unpack_from("<HBHB", boot, 11)
        sectors, table = struct.unpack_from("<II", boot, 32)
        self.root, = struct.unpack_from("<I", boot, 44)
        self.cluster = sector * per_cluster
        self.data = (reserved + copies * table) * sector
        self.last = (sectors * sector - self.data) // self.cluster + 1
        self.table = array("I", self.read(reserved * sector, table * sector))

    def read(self, offset, size):
        """Reads whole 4 KB blocks underneath, because a raw device takes nothing less."""
        offset += self.base
        first, end = offset // 4096 * 4096, -(-(offset + size) // 4096) * 4096
        buf = bytearray()
        while first + len(buf) < end:
            part = os.pread(self.fd, min(end - first - len(buf), 4 << 20), first + len(buf))
            if not part:
                break
            buf += part
        return bytes(buf[offset - first:offset - first + size])

    def place(self, cluster):
        return self.data + (cluster - 2) * self.cluster

    def free(self, cluster):
        return self.table[cluster] & 0x0FFFFFFF == 0

    def chain(self, cluster):
        seen = set()
        while 2 <= cluster <= self.last and cluster not in seen:
            seen.add(cluster)
            yield cluster
            cluster = self.table[cluster] & 0x0FFFFFFF

    def deleted_wavs(self, directory=None):
        """Deleting clears the first byte of a directory entry and the chain. The rest is still there."""
        parts = []
        for cluster in self.chain(directory or self.root):
            block = self.read(self.place(cluster), self.cluster)
            for i in range(0, len(block), 32):
                e = block[i:i + 32]
                if e[0] == 0:
                    parts = []
                elif e[11] & 0x3F == 0x0F:
                    parts.append(e)
                else:
                    name, parts = long_name(parts) or short_name(e), []
                    high, clock, date, low, size = struct.unpack_from("<HHHHI", e, 20)
                    start = high << 16 | low
                    if e[0] == 0xE5:
                        if name.lower().endswith(".wav") and not name.startswith("._") \
                                and not e[11] & 0x18 and 2 <= start <= self.last and size:
                            yield Entry(name, start, size, fat_time(date, clock))
                    elif e[11] & 0x10 and e[0] != ord("."):
                        yield from self.deleted_wavs(start)


def long_name(parts):
    parts = [p for p in parts if p[13] == parts[-1][13]]
    text = b"".join(p[1:11] + p[14:26] + p[28:32] for p in reversed(parts))
    return text.decode("utf-16-le", "replace").split("\0")[0]


def short_name(e):
    return "_" + e[1:8].decode("latin-1").rstrip() + "." + e[8:11].decode("latin-1").rstrip()


def fat_time(date, clock):
    try:
        return time.mktime((1980 + (date >> 9), date >> 5 & 15, date & 31,
                            clock >> 11, clock >> 5 & 63, (clock & 31) * 2, 0, 0, -1))
    except (OverflowError, ValueError):
        return 0.0


def read_header(block, size):
    """What a WAV header says, or None if this is not the start of a WAV file."""
    if block[:4] != b"RIFF" or block[8:12] != b"WAVE":
        return None
    at, form = 12, None
    while at + 26 <= len(block):
        tag, length = struct.unpack_from("<4sI", block, at)
        at += 8
        if tag == b"fmt ":
            kind, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", block, at)
            if kind == 0xFFFE:
                kind, = struct.unpack_from("<H", block, at + 24)
            form = kind, channels, rate, bits
        elif tag == b"data" and form:
            # a recorder that lost its power leaves the length at 0
            return Wav(*form, at, min(at + length, size) if length else size)
        at += length + length % 2
    return None


def find(volume, entry):
    """Follow a recording from its first cluster, the way it was written: in one go, around what was there.

    Skipped are the clusters that are in use now, and those of small files that were in the way at the time
    and have been deleted since. The last kind only shows in 32-bit float recordings, where other bytes make
    no possible sound. Returns the header, the clusters, how many were skipped of each kind, and where it ends.
    """
    wav = read_header(volume.read(volume.place(entry.start), 1 << 17), entry.size)
    clusters, in_use, foreign, cluster = [], 0, 0, entry.start
    while wav and len(clusters) * volume.cluster < entry.size and cluster <= volume.last:
        at = len(clusters) * volume.cluster
        if not volume.free(cluster):
            in_use += 1
        elif (wav.kind, wav.bits) == (3, 32) and wav.start <= at <= wav.end - volume.cluster \
                and not is_sound(volume.read(volume.place(cluster), volume.cluster)[(wav.start + 3) % 4::4]):
            foreign += 1
        else:
            clusters.append(cluster)
        cluster += 1
    return wav, clusters, in_use, foreign, cluster


def is_sound(tops):
    return len(tops.translate(None, SOUND)) <= len(tops) // 512


def jumps(volume, clusters, wav):
    """Count the cluster borders where the sound makes a step far larger than the steps around it."""
    n, count = wav.channels, 0
    for i in range(1, len(clusters)):
        at = i * volume.cluster
        if at - 256 < wav.start or at + 256 > wav.end:
            continue
        x = array("f", volume.read(volume.place(clusters[i - 1]) + volume.cluster - 256, 256)
                  + volume.read(volume.place(clusters[i]), 256))
        step = [abs(x[j + n] - x[j]) for j in range(128 - n)]
        if max(step[64 - n:64]) > 6 * max(step[:64 - n] + step[64:]):
            count += 1
    return count


def contents(volume, clusters, size):
    for cluster in clusters:
        part = volume.read(volume.place(cluster), min(volume.cluster, size))
        size -= len(part)
        yield part


def digest(parts):
    h = hashlib.sha256()
    for part in parts:
        h.update(part)
    return h.hexdigest()


def compare(volume, clusters, entry, path):
    if not os.path.exists(path):
        return "no copy to compare with"
    with open(path, "rb") as f:
        same = digest(iter(lambda: f.read(1 << 20), b"")) == digest(contents(volume, clusters, entry.size))
    return "same as the copy" if same else "NOT the same as the copy"


def main():
    p = argparse.ArgumentParser(description="Get deleted WAV recordings back from an image of a FAT32 volume.")
    p.add_argument("image", help="image of the volume or of the whole disk; it is only read")
    p.add_argument("--match", default="", metavar="TEXT", help="only names with this text in them")
    p.add_argument("--out", metavar="DIR", help="write the recordings to this new directory")
    p.add_argument("--compare", metavar="DIR", help="compare them with files of the same name in this directory")
    a = p.parse_args()
    if a.out and os.path.exists(a.out):
        sys.exit(f"{a.out} exists already, give a new directory")
    volume = Fat32(a.image)
    entries = sorted(volume.deleted_wavs(), key=lambda e: (e.start, e.modified))
    if not any(a.match in e.name for e in entries):
        sys.exit("no deleted WAV files found")
    if a.out:
        os.makedirs(a.out)
    trouble = 0
    for e in entries:
        if a.match not in e.name:
            continue
        wav, clusters, in_use, foreign, end = find(volume, e)
        newer = min((n for n in entries if n.start >= e.start and n.modified > e.modified),
                    key=lambda n: n.start, default=None)
        print(e.name)
        if not wav or newer and newer.start < end:
            print("    overwritten" + (f" by {newer.name}" if wav else ", the start is gone"))
            trouble += 1
            continue
        frame = wav.rate * wav.channels * wav.bits // 8
        seconds = (wav.end - wav.start) / frame if frame else 0
        notes = [f"{e.size} bytes, {int(seconds // 60)}:{seconds % 60:04.1f}"]
        if in_use + foreign:
            notes.append(f"{in_use + foreign} cluster{'s' * (in_use + foreign > 1)} of other files left out")
        if newer and newer.start == end:
            notes.append("ends where the next one starts")
        if len(clusters) * volume.cluster < e.size:
            notes.append("INCOMPLETE")
            trouble += 1
        if (wav.kind, wav.bits, wav.start % 4) == (3, 32, 0):
            count = jumps(volume, clusters, wav)
            notes.append(f"{count} jumps in the sound")
            trouble += count > 0
        if a.compare:
            notes.append(compare(volume, clusters, e, os.path.join(a.compare, e.name)))
            trouble += notes[-1].startswith("NOT")
        print("    " + ", ".join(notes))
        if a.out:
            path = os.path.join(a.out, os.path.basename(e.name))
            if os.path.exists(path):  # the same name in two directories
                path = f"{path[:-4]} {e.start}.wav"
            with open(path, "xb") as f:
                f.writelines(contents(volume, clusters, e.size))
            os.utime(path, (e.modified, e.modified))
    sys.exit(1 if trouble else 0)


if __name__ == "__main__":
    main()
