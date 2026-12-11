# SPDX-License-Identifier: GPL-3.0-only
"""XMOS xflash QSPI boot image container used by the JDS Labs Atom DAC+ v2.x firmware.

File bytes are nibble-swapped (QSPI order). After swapping ("memory order") the image is:

  0x000..0x048   header (magic 0x00ff15ed)
  raw prefix     boot stub: relocates the rest to high RAM and calls the decompressor
  stream         byte-LZ compressed application (decompresses to RAM 0x40000)
  decompressor   loads its three escape bytes with ldc r0/r1/r2, then jumps to 0x40000
  CRC word       reflected CRC-32 (poly 0xEDB88320) in the last non-zero word

Stream tokens: plain byte = literal; ESC 00 = the literal escape byte;
  E0 x   : copy (x>>4)+3 bytes from distance (x&15)*2
  E1 x   : copy (x>>6)+3 bytes from distance ((x&63)+15)*2
  E2 x y : copy (x>>4)+3 bytes from distance ((((x&15)<<8)|y)+15)*2

The CRC's start offset and init value are unknown, but CRC is linear: for two images of
equal length, crc(A) ^ crc(B) == rawcrc(A ^ B). So any same-length edit can be re-signed
exactly from the original's CRC (see resign()).
"""
import struct
import zlib
from dataclasses import dataclass

MAGIC = 0x00ff15ed
# memory-order signature of the decoder loop: ld8u r7,r11[r6]; add r11,r11,1; eq r10,r7,r0
DECODER_SIG = bytes.fromhex('3e8c3d926c31')


def swap(b: bytes) -> bytes:
    """Nibble-swap every byte (file order <-> memory order; it is its own inverse)."""
    return bytes(((x & 15) << 4) | (x >> 4) for x in b)


@dataclass
class Layout:
    esc: tuple        # (E0, E1, E2) escape bytes
    start: int        # first byte of the compressed stream (memory order)
    end: int          # one past the last byte (= decoder start)


def _ldc_pfix(mem, off):
    pf, ins = struct.unpack_from('<HH', mem, off)
    if pf & 0xfc00 != 0xf000 or ins & 0xfc00 != 0x6800:
        raise ValueError(f'expected pfix+ldc at {off:#x}')
    return ((pf & 0x3ff) << 6) | (ins & 0x3f), (ins >> 6) & 0xf


def locate(mem: bytes) -> Layout:
    i = mem.find(DECODER_SIG)
    if i < 0 or mem.find(DECODER_SIG, i + 1) >= 0:
        raise ValueError('decompressor not found exactly once: not a supported image')
    dec = i - 0x22                      # 'ldc r0, E0' (pfix form)
    esc = []
    for k in range(3):
        v, r = _ldc_pfix(mem, dec + 4 * k)
        if r != k:
            raise ValueError('unexpected decompressor prologue')
        esc.append(v)
    pf, ins = struct.unpack_from('<HH', mem, dec + 0x18)   # ldap r11, -N  (stream start)
    if pf & 0xfc00 != 0xf000 or ins & 0xfc00 != 0xdc00:
        raise ValueError('unexpected decompressor prologue')
    n = ((pf & 0x3ff) << 10) | (ins & 0x3ff)
    return Layout(tuple(esc), dec + 0x1c - 2 * n, dec)


def decompress(mem: bytes, lay: Layout) -> bytes:
    """Mirror of the on-device decompressor."""
    e0, e1, e2 = lay.esc
    out = bytearray()
    i, end = lay.start, lay.end
    while i < end:
        c = mem[i]; i += 1
        if c not in lay.esc:
            out.append(c); continue
        x = mem[i]; i += 1
        if x == 0:
            out.append(c); continue
        if c == e0:
            ln, dist = (x >> 4) + 3, (x & 15) * 2
        elif c == e1:
            ln, dist = (x >> 6) + 3, ((x & 63) + 15) * 2
        else:
            y = mem[i]; i += 1
            ln, dist = (x >> 4) + 3, ((((x & 15) << 8) | y) + 15) * 2
        if dist == 0 or dist > len(out):
            raise ValueError(f'invalid back-reference at stream offset {i:#x}')
        for _ in range(ln):
            out.append(out[-dist])
    return bytes(out)


def rawcrc(data: bytes, init: int = 0) -> int:
    """Reflected CRC-32 (0xEDB88320), raw init, no final xor."""
    return zlib.crc32(data, init ^ 0xffffffff) ^ 0xffffffff


def crc_offset(mem: bytes) -> int:
    return len(mem.rstrip(b'\0')) - 4


def resign(old_mem: bytes, new_mem: bytes) -> bytes:
    """Return new_mem with its CRC word fixed up, given the correctly signed old_mem."""
    if len(old_mem) != len(new_mem):
        raise ValueError('re-signing needs equal-length images')
    co = crc_offset(old_mem)
    delta = bytes(a ^ b for a, b in zip(old_mem[:co], new_mem[:co]))
    first = next((k for k, v in enumerate(delta) if v), co)
    crc = struct.unpack_from('<I', old_mem, co)[0] ^ rawcrc(delta[first:co])
    out = bytearray(new_mem)
    struct.pack_into('<I', out, co, crc)
    return bytes(out)


def load(path) -> tuple:
    """Read a firmware .bin; return (file_bytes, mem, layout, ram)."""
    raw = open(path, 'rb').read()
    if raw[:4] != bytes.fromhex('ed15ff00'):
        raise ValueError(f'{path}: not an xflash image (bad magic)')
    mem = swap(raw)
    lay = locate(mem)
    return raw, mem, lay, decompress(mem, lay)


def rebuild(mem: bytes, lay: Layout, new_ram: bytes) -> bytes:
    """Re-encode new_ram into the original stream slot (same length), re-sign. Returns memory order."""
    from .lzenc import encode
    stream = encode(new_ram, lay.esc, lay.end - lay.start)
    new_mem = mem[:lay.start] + stream + mem[lay.end:]
    new_mem = resign(mem, new_mem)
    if decompress(new_mem, locate(new_mem)) != new_ram:
        raise AssertionError('re-encoded image does not decompress to the patched program')
    return new_mem
