#!/usr/bin/env python3
"""Builds a small FAT32 volume with generated sound, deletes nearly everything on it and gets it back.

https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce
"""
import math
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from array import array

from check_wavs import check

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "restore_wavs_from_fat32.py")
SECTOR, CLUSTER, COUNT, RESERVED = 512, 4096, 1200, 32
TABLE = -(-(COUNT + 2) * 4 // SECTOR)


def recording(seconds, seed):
    """A mono WAV with 32-bit float samples: a hum with some noise on top."""
    noise = random.Random(seed)
    x = array("f", (0.1 * math.sin(i / 40) + noise.gauss(0, 0.001) for i in range(seconds * 48000)))
    return (b"RIFF" + struct.pack("<I", 36 + 4 * len(x)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 3, 1, 48000, 192000, 4, 32) + b"data" + struct.pack("<I", 4 * len(x))
            + x.tobytes())


class Card:
    """Just enough FAT32 to write files and to delete them the way macOS does."""

    def __init__(self):
        self.table = array("I", [0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF] + [0] * (COUNT - 1))
        self.space = bytearray(COUNT * CLUSTER)  # starts with the root directory
        self.used, self.files = 0, {}

    def write(self, name, data, start, minute):
        """Writes from this cluster on, around what is there. Returns the cluster after the last one."""
        free = (c for c in range(start, COUNT + 2) if not self.table[c])
        chain = [next(free) for _ in range(-(-len(data) // CLUSTER))]
        padded = data + bytes(-len(data) % SECTOR)  # the rest of the last cluster keeps its old contents
        for i, c in enumerate(chain):
            part, at = padded[i * CLUSTER:(i + 1) * CLUSTER], (c - 2) * CLUSTER
            self.space[at:at + len(part)] = part
            self.table[c] = chain[i + 1] if i + 1 < len(chain) else 0x0FFFFFFF
        entry = self.entry(name, chain[0], len(data), minute)
        self.space[self.used:self.used + len(entry)] = entry
        self.files[name] = range(self.used, self.used + len(entry), 32), chain
        self.used += len(entry)
        return chain[-1] + 1

    def entry(self, name, start, size, minute):
        short, check = b"R%07dWAV" % self.used, 0
        for b in short:
            check = ((check & 1) << 7 | check >> 1) + b & 0xFF
        text = name.encode("utf-16-le") + b"\0\0"
        text += b"\xff" * (-len(text) % 26)
        parts, long = len(text) // 26, b""
        for n in range(parts, 0, -1):
            t = text[26 * n - 26:26 * n]
            long += bytes([n | 0x40 * (n == parts)]) + t[:10] + bytes([0x0F, 0, check]) + t[10:22] + b"\0\0" + t[22:]
        date, clock = 46 << 9 | 12 << 5 | 25, 12 << 11 | minute << 5
        return long + struct.pack("<11s3B7HI", short, 0x20, 0, 0, 0, 0, 0, start >> 16, clock, date,
                                  start & 0xFFFF, size)

    def delete(self, name):
        entries, chain = self.files.pop(name)
        for at in entries:
            self.space[at] = 0xE5
        for c in chain:
            self.table[c] = 0

    def image(self):
        boot = bytearray(SECTOR)
        struct.pack_into("<HBHB", boot, 11, SECTOR, CLUSTER // SECTOR, RESERVED, 2)
        struct.pack_into("<II", boot, 32, RESERVED + 2 * TABLE + COUNT * CLUSTER // SECTOR, TABLE)
        struct.pack_into("<I", boot, 44, 2)
        boot[82:90], boot[510:] = b"FAT32   ", b"\x55\xaa"
        return (bytes(boot).ljust(RESERVED * SECTOR, b"\0")
                + 2 * self.table.tobytes().ljust(TABLE * SECTOR, b"\0") + bytes(self.space))


class Restore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        card, cls.sound, at = Card(), {}, 3
        card.write("old.wav", recording(20, 0), 3, 1)
        card.delete("old.wav")
        # these are in the way of the second recording, and get deleted afterwards
        litter = {"a.txt": (b'{"a": 1}', 200), "b.txt": (b"some text", 201), "c.db": (bytes(9000), 240)}
        for name, (data, start) in litter.items():
            card.write(name, data, start, 2)
        # this is in the way of the third one, and stays
        card.write("stays.txt", b"still here", 500, 2)
        for i, seconds in enumerate((3, 5, 4), 1):
            cls.sound[f"recording number {i}.wav"] = data = recording(seconds, i)
            at = card.write(f"recording number {i}.wav", data, at, 10 + i)
        for name in [*cls.sound, *litter]:
            card.delete(name)

        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.dir = temp.name
        disk = bytearray(2048 * SECTOR)  # the same volume as a partition on a disk
        disk[450], disk[510:512] = 0x0C, b"\x55\xaa"
        struct.pack_into("<I", disk, 454, 2048)
        cls.save("volume.img", card.image())
        cls.save("disk.img", bytes(disk) + card.image())

    @classmethod
    def save(cls, name, data):
        with open(os.path.join(cls.dir, name), "xb") as f:
            f.write(data)

    def script(self, image, *options):
        return subprocess.run([sys.executable, SCRIPT, os.path.join(self.dir, image), *options],
                              capture_output=True, text=True)

    def test_restores_bit_for_bit(self):
        for image in ("volume.img", "disk.img"):
            out = os.path.join(self.dir, "restored from " + image)
            run = self.script(image, "--match", "recording", "--out", out)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual(sorted(os.listdir(out)), sorted(self.sound))
            for name, data in self.sound.items():
                with open(os.path.join(out, name), "rb") as f:
                    self.assertTrue(f.read() == data, f"{name} from {image} differs")

    def test_leaves_out_what_was_in_the_way(self):
        said = self.script("volume.img").stdout
        self.assertIn("5 clusters of other files left out", said)
        self.assertIn("1 cluster of other files left out", said)

    def test_does_not_take_new_sound_for_an_old_recording(self):
        run = self.script("volume.img", "--match", "old")
        self.assertIn("overwritten by recording number 1.wav", run.stdout)
        self.assertEqual(run.returncode, 1)

    def test_compares_with_copies(self):
        os.mkdir(os.path.join(self.dir, "copies"))
        for i, (name, data) in enumerate(self.sound.items()):
            self.save(os.path.join("copies", name), data[:-1] + b"?" if i == 1 else data)
        run = self.script("volume.img", "--match", "recording", "--compare", os.path.join(self.dir, "copies"))
        self.assertEqual(run.stdout.count(", same as the copy"), 2, run.stdout)
        self.assertEqual(run.stdout.count("NOT the same as the copy"), 1, run.stdout)
        self.assertEqual(run.returncode, 1)


class Check(unittest.TestCase):
    def says(self, data, quick=False):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.wav")
            with open(path, "xb") as f:
                f.write(data)
            return check(path, quick)

    def test_whole(self):
        self.assertEqual(self.says(recording(3, 1)), "")

    def test_zeros_before_the_sound_comes_in(self):
        data = recording(3, 1)
        for zero in (0.0, -0.0):
            self.assertEqual(self.says(data[:44] + struct.pack("<f", zero) * 240 + data[1004:]), "")

    def test_empty_or_cut_short(self):
        self.assertEqual(self.says(b"", quick=True), "empty")
        self.assertIn("5000 bytes are missing", self.says(recording(3, 1)[:-5000], quick=True))

    def test_something_else_in_the_middle(self):
        data = recording(3, 1)
        self.assertIn("no sound in 1 x 32 KB, the first at 0:01.0",
                      self.says(data[:200000] + bytes(512) + data[200512:]))

    def test_two_pieces_swapped(self):
        data, k = recording(3, 1), 1 << 15
        a, b = data[5 * k:6 * k], data[9 * k:10 * k]
        self.assertIn("jumps in the sound", self.says(data[:5 * k] + b + data[6 * k:9 * k] + a + data[10 * k:]))


if __name__ == "__main__":
    unittest.main()
