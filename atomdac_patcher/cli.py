# SPDX-License-Identifier: GPL-3.0-only
"""atomdac-patcher: patch your own JDS Labs Atom DAC+ v2.x firmware image.

  python -m atomdac_patcher info  FIRMWARE.bin
  python -m atomdac_patcher patch IN.bin OUT.bin [--dpll N] [--usbfix]
"""
import argparse
import hashlib
import sys

from . import image, patches

# SHA-1 of the official JDS images this was developed and tested against (not redistributed).
KNOWN = {
    '17345bf43258f1c8a3b3f2e1964dac7859385b4d': 'atom_dac_plus_v2.1.2-upgrade.bin',
    '15cfb897c729e5bbc0aab0a5aa4be845a715d463': 'atom_dac_plus_nosleep_v2.1.2-upgrade.bin',
}
# Others that parse fine but haven't been flashed with these patches.
SEEN = {
    '604820d23c3631c366a69799798fda89229664f9': 'atom_dac_plus_v2.1.0-upgrade.bin',
    '9eceeb1e413840fd4d2d5c9fb770e0da4ed25083': 'atom-dac-plus-v211-DPLL-15.bin (JDS test build)',
}
# Outputs flashed and verified on hardware, keyed by (input sha1, dpll, usbfix).
VERIFIED = {
    ('17345bf43258f1c8a3b3f2e1964dac7859385b4d', 15, True): '0ac271e1269ba4695be3e57691a85765c085c5d8',
    ('15cfb897c729e5bbc0aab0a5aa4be845a715d463', 15, True): '500a44b7510b6cd2f6c8d03b5137dbc6ee3bc136',
}


def sha1(b):
    return hashlib.sha1(b).hexdigest()


def describe(raw):
    h = sha1(raw)
    if h in KNOWN:
        return h, f'{KNOWN[h]} (tested)'
    if h in SEEN:
        return h, f'{SEEN[h]} (recognised, patches untested on hardware)'
    for (src, dpll, usbfix), out in VERIFIED.items():
        if out == h:
            opts = ' '.join(filter(None, [f'--dpll {dpll}' if dpll is not None else '', '--usbfix' if usbfix else '']))
            return h, f'patched {KNOWN[src]} [{opts}] (verified on hardware)'
    return h, 'unrecognised image'


def cmd_info(a):
    raw, mem, lay, ram = image.load(a.firmware)
    h, what = describe(raw)
    print(f'{a.firmware}')
    print(f'  sha1      {h}  {what}')
    print(f'  layout    stream {lay.start:#x}..{lay.end:#x} ({lay.end - lay.start} B), escapes '
          f'{" ".join(f"{e:#04x}" for e in lay.esc)}, program {len(ram)} B, CRC @{image.crc_offset(mem):#x}')
    try:
        d = patches.get_dpll(ram)
        print(f'  DPLL      {d} (reg12 = {((d << 4) | 0xA) & 0xFA:#04x}; stock is 7)')
    except ValueError as e:
        print(f'  DPLL      n/a ({e})')
    print(f'  usbfix    {patches.usbfix_state(ram)}')


def cmd_patch(a):
    if a.dpll is None and not a.usbfix:
        sys.exit('nothing to do: pass --dpll N and/or --usbfix')
    raw, mem, lay, ram = image.load(a.inp)
    h, what = describe(raw)
    print(f'input   {a.inp}\n        sha1 {h}  {what}')
    if h not in KNOWN and h not in SEEN and not a.force:
        sys.exit('refusing an unrecognised image (use --force if you know what you are doing)')
    new = bytearray(ram)
    if a.dpll is not None:
        old = patches.set_dpll(new, a.dpll)
        print(f'DPLL    {old} -> {a.dpll}  (reg12 {((old << 4) | 0xA) & 0xFA:#04x} -> {((a.dpll << 4) | 0xA) & 0xFA:#04x})')
    if a.usbfix:
        at = patches.apply_usbfix(new)
        print(f'usbfix  SET_INTERFACE hook at program offset {at:#x}')
    new = bytes(new)
    if new == ram:
        sys.exit('no change')
    changed = [i for i in range(len(ram)) if ram[i] != new[i]]
    print(f'        program bytes changed: {", ".join(hex(i) for i in changed)}')

    new_mem = image.rebuild(mem, lay, new)            # re-encode, re-sign, verify decode
    co = image.crc_offset(mem)
    outside = [i for i in range(len(mem)) if mem[i] != new_mem[i]
               and not lay.start <= i < lay.end and not co <= i < co + 4]
    if outside:
        sys.exit(f'internal error: bytes outside stream/CRC changed: {outside[:8]}')
    out = image.swap(new_mem)
    oh = sha1(out)
    open(a.out, 'wb').write(out)
    print(f'output  {a.out}\n        sha1 {oh}')
    want = VERIFIED.get((h, a.dpll, a.usbfix))
    if want:
        print('        matches a build verified on hardware' if want == oh
              else f'        WARNING: expected {want} for this combination')


def main(argv=None):
    ap = argparse.ArgumentParser(prog='atomdac_patcher', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('info', help='show what an image contains')
    p.add_argument('firmware')
    p.set_defaults(fn=cmd_info)
    p = sub.add_parser('patch', help='write a patched copy')
    p.add_argument('inp', metavar='IN.bin'); p.add_argument('out', metavar='OUT.bin')
    p.add_argument('--dpll', type=int, metavar='N', help='S/PDIF DPLL bandwidth 0..15 (stock 7; 15 fixes dropouts)')
    p.add_argument('--usbfix', action='store_true', help='fix USB audio not resuming after the host reconnects')
    p.add_argument('--force', action='store_true', help='allow unrecognised input images')
    p.set_defaults(fn=cmd_patch)
    a = ap.parse_args(argv)
    try:
        a.fn(a)
    except (ValueError, OSError) as e:
        sys.exit(f'error: {e}')


if __name__ == '__main__':
    main()
