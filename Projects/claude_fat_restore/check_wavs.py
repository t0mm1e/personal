#!/usr/bin/env python3
"""check_wavs: see whether WAV recordings are whole, without listening to them.

https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce

usage:  check_wavs.py recording.wav directory ...     read everything
        check_wavs.py --quick directory               only look at the sizes and the headers

Names every recording that is empty, cut short, or holds something that cannot be sound. That last check only
works for 32-bit float recordings, and a muted microphone does not pass it either. The files are only read.
"""
import argparse
import os
import struct
import sys
from array import array

from restore_wavs_from_fat32 import is_sound, jumps, read_header


class Plain:
    """A finished file, seen as a volume with one cluster of 32 KB after the other."""

    cluster = 1 << 15

    def __init__(self, file):
        self.file = file

    def place(self, cluster):
        return cluster * self.cluster

    def read(self, offset, size):
        self.file.seek(offset)
        return self.file.read(size)


def check(path, quick=False):
    """What is wrong with a recording, or an empty string."""
    size = os.path.getsize(path)
    if not size:
        return "empty"
    with open(path, "rb") as f:
        head = f.read(1 << 17)
        wav = read_header(head, size)
        if not wav:
            return "does not start like a WAV file"
        length, = struct.unpack_from("<I", head, 4)
        if length in (0, 0xFFFFFFFF):
            return "never closed, its header has no length"
        if length + 8 > size + 1:
            return f"cut short, {length + 8 - size} bytes are missing"
        if quick or (wav.kind, wav.bits) != (3, 32):
            return ""
        file = Plain(f)
        # a recorder can start with a few milliseconds of zeros, before the sound comes in
        first = file.read(wav.start, file.cluster)
        first = array("f", first[:len(first) // 4 * 4])
        lead = next((i for i, x in enumerate(first) if x), len(first))
        odd = [at for at in range(wav.start + 4 * lead, wav.end, file.cluster)
               if not is_sound(file.read(at, min(file.cluster, wav.end - at))[3::4])]
        if odd:
            seconds = (odd[0] - wav.start) / (wav.rate * wav.channels * 4)
            return f"no sound in {len(odd)} x 32 KB, the first at {int(seconds // 60)}:{seconds % 60:04.1f}"
        count = 0 if wav.start % 4 else jumps(file, range(-(-size // file.cluster)), wav)
        return f"{count} jumps in the sound" if count else ""


def recordings(paths):
    for path in paths:
        if os.path.isdir(path):
            for name in sorted(os.listdir(path)):
                if name.lower().endswith(".wav") and not name.startswith("."):
                    yield os.path.join(path, name)
        else:
            yield path


def main():
    p = argparse.ArgumentParser(description="See whether WAV recordings are whole, without listening to them.")
    p.add_argument("paths", nargs="+", metavar="FILE_OR_DIRECTORY")
    p.add_argument("--quick", action="store_true", help="only look at the sizes and the headers")
    a = p.parse_args()
    total = wrong = 0
    for path in recordings(a.paths):
        problem = check(path, a.quick)
        total += 1
        if problem:
            wrong += 1
            print(f"{path}: {problem}", flush=True)
    print(f"{total} recordings, {wrong} not whole")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
