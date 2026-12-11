# SPDX-License-Identifier: GPL-3.0-only
"""The patches, expressed as edits to the decompressed program (RAM image at 0x40000).

Each finder matches instruction/data patterns, not fixed offsets, and refuses unless the
pattern occurs exactly once.
"""

# --- DPLL -------------------------------------------------------------------------------
# 14 default settings bytes are memcpy'd into RAM at boot; get_setting(8) is the S/PDIF
# DPLL bandwidth and the ES9038Q2M register 12 is written as ((dpll << 4) | 0xA) & 0xFA.
# Stock default 7 (reg12 = 0x7A). JDS's test builds use 11 (0xBA) and 15 (0xFA).
_DEF_PRE = bytes.fromhex('0000000500ddec04')
_DEF_POST = bytes.fromhex('0000000005000000000100000020000003000000')
_REG12 = [bytes.fromhex('40a2'), bytes.fromhex('4242'), bytes.fromhex('03f07a68'),
          bytes.fromhex('2138'), bytes.fromhex('4c68')]   # shl 4; or 0xA; ldc 0xfa; and; ldc r1,0xc


def find_dpll_default(ram: bytes) -> int:
    hits, i = [], ram.find(_DEF_PRE)
    while i >= 0:
        if ram[i + 12:i + 12 + len(_DEF_POST)] == _DEF_POST:
            hits.append(i + 8)
        i = ram.find(_DEF_PRE, i + 1)
    if len(hits) != 1:
        raise ValueError(f'settings defaults found {len(hits)} times, expected 1')
    return hits[0]


def find_reg12_code(ram: bytes) -> int:
    """Confirm reg12 is derived from setting #8: ldc r0,8 ; bl get_setting ; shl/or/and ; ldc r1,0xc."""
    def skip_nops(p):
        while ram[p:p + 2] == b'\xff\x17':
            p += 2
        return p
    i = ram.find(b'\x08\x68')
    while i >= 0:
        j = skip_nops(i + 2)
        if ram[j + 1] == 0xf0 and ram[j + 3] & 0xf8 == 0xd0:       # pfix + bl
            j += 4
            for piece in _REG12:
                j = skip_nops(j)
                if ram[j:j + len(piece)] != piece:
                    break
                j += len(piece)
            else:
                return i
        i = ram.find(b'\x08\x68', i + 1)
    raise ValueError('reg12 <- setting[8] code not found')


def set_dpll(ram: bytearray, value: int) -> int:
    if not 0 <= value <= 15:
        raise ValueError('DPLL must be 0..15')
    find_reg12_code(ram)
    off = find_dpll_default(ram)
    old = ram[off]
    ram[off] = value
    return old


def get_dpll(ram: bytes) -> int:
    find_reg12_code(ram)
    return ram[find_dpll_default(ram)]


# --- USB reconnect fix ------------------------------------------------------------------
# JDS's SET_INTERFACE hook (audio streaming interface) marks the stream active only on a
# 0 -> nonzero change of the USB library's remembered alt setting, and inactive only on
# nonzero -> 0. A bus reset clears the stream flag but not that memory, so after the host
# vanishes without selecting alt 0 (power off, KVM switch) and comes back selecting alt 1,
# the DAC never sees the stream start: nosleep builds stay muted, normal builds stay asleep.
# Fix: the two branches that consult the stale value get offset 0 (fall through).
#
#   bf r0,3 ; bt r1,4 -> bt r1,0 ; bl set_active ; bu 2 ; bf r1,1 -> bf r1,0 ; bl set_inactive

def _hook_matches(ram, i, bt, bf):
    return (ram[i - 4:i] == bytes.fromhex('00f00378')
            and ram[i:i + 4] == bytes([0x00, 0xf0, bt, 0x70])
            and ram[i + 4:i + 6] == b'\x00\xf0' and ram[i + 7] & 0xf8 == 0xd0
            and ram[i + 8:i + 12] == bytes.fromhex('00f00273')
            and ram[i + 12:i + 16] == bytes([0x00, 0xf0, bf, 0x78])
            and ram[i + 16:i + 18] == b'\x00\xf0' and ram[i + 19] & 0xf8 == 0xd0)


def _find_hook(ram, bt, bf):
    return [i for i in range(4, len(ram) - 20, 2) if _hook_matches(ram, i, bt, bf)]


def usbfix_state(ram: bytes) -> str:
    stock, fixed = _find_hook(ram, 0x44, 0x41), _find_hook(ram, 0x40, 0x40)
    if len(stock) == 1 and not fixed:
        return 'stock'
    if len(fixed) == 1 and not stock:
        return 'fixed'
    return 'unknown'


def apply_usbfix(ram: bytearray) -> int:
    hits = _find_hook(ram, 0x44, 0x41)
    if len(hits) != 1:
        raise ValueError(f'SET_INTERFACE hook found {len(hits)} times, expected 1 '
                         f'(already fixed? state: {usbfix_state(ram)})')
    h = hits[0]
    ram[h + 2] = 0x40     # bt r1,4 -> bt r1,0
    ram[h + 14] = 0x40    # bf r1,1 -> bf r1,0
    return h
