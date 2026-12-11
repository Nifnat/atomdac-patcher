# SPDX-License-Identifier: GPL-3.0-only
"""Tests against user-supplied firmware in ../firmware (or $ATOMDAC_FIRMWARE). Skips if absent.

    python -m unittest discover -s tests
"""
import hashlib
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from atomdac_patcher import image, patches  # noqa: E402
from atomdac_patcher.cli import KNOWN, SEEN, VERIFIED  # noqa: E402
from atomdac_patcher.lzenc import encode  # noqa: E402

FW_DIR = Path(os.environ.get('ATOMDAC_FIRMWARE', ROOT / 'firmware'))


def firmware():
    """{sha1: path} for every recognised image in the firmware dir."""
    found = {}
    if FW_DIR.is_dir():
        for p in sorted(FW_DIR.glob('*.bin')):
            h = hashlib.sha1(p.read_bytes()).hexdigest()
            if h in KNOWN or h in SEEN:
                found[h] = p
    return found


class FirmwareTests(unittest.TestCase):
    def setUp(self):
        self.fw = firmware()
        if not self.fw:
            self.skipTest(f'no recognised firmware in {FW_DIR}')

    def test_reencode_roundtrip(self):
        """The encoder reproduces each stock program exactly, at the original stream length."""
        for h, p in self.fw.items():
            with self.subTest(p.name):
                raw, mem, lay, ram = image.load(p)
                stream = encode(ram, lay.esc, lay.end - lay.start)
                self.assertEqual(len(stream), lay.end - lay.start)
                new = mem[:lay.start] + stream + mem[lay.end:]
                self.assertEqual(image.decompress(new, image.locate(new)), ram)

    def test_resign_identity(self):
        """Re-signing an unchanged image leaves its CRC alone."""
        for h, p in self.fw.items():
            with self.subTest(p.name):
                _, mem, _, _ = image.load(p)
                self.assertEqual(image.resign(mem, mem), mem)

    def test_stock_state(self):
        for h, p in self.fw.items():
            with self.subTest(p.name):
                _, _, _, ram = image.load(p)
                if h in KNOWN:
                    self.assertEqual(patches.get_dpll(ram), 7)
                    self.assertEqual(patches.usbfix_state(ram), 'stock')

    def test_verified_outputs(self):
        """Patching reproduces the builds that were flashed and verified on hardware."""
        for (h, dpll, usbfix), want in VERIFIED.items():
            if h not in self.fw:
                continue
            with self.subTest(self.fw[h].name):
                raw, mem, lay, ram = image.load(self.fw[h])
                new = bytearray(ram)
                patches.set_dpll(new, dpll)
                if usbfix:
                    patches.apply_usbfix(new)
                out = image.swap(image.rebuild(mem, lay, bytes(new)))
                self.assertEqual(hashlib.sha1(out).hexdigest(), want)


class CodecTests(unittest.TestCase):
    """Firmware-free checks of the LZ encoder against the decoder."""

    def test_synthetic_roundtrip(self):
        import random
        rnd = random.Random(1)
        esc = (0xb5, 0xdb, 0xe6)
        words = [rnd.randrange(65536).to_bytes(2, 'little') for _ in range(40)] + [b'\xff\x17', b'\x00\x00']
        data = b''.join(rnd.choice(words) for _ in range(6000)) + bytes([0xb5, 0xdb, 0xe6, 0, 0, 0])
        stream = encode(data, esc)
        start = 16
        mem = bytes(start) + stream
        lay = image.Layout(esc, start, len(mem))
        self.assertEqual(image.decompress(mem, lay), data)
        padded = encode(data, esc, len(stream) + 50)
        self.assertEqual(len(padded), len(stream) + 50)
        mem = bytes(start) + padded
        self.assertEqual(image.decompress(mem, image.Layout(esc, start, len(mem))), data)


if __name__ == '__main__':
    unittest.main()
