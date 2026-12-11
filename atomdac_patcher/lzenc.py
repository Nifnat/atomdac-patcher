# SPDX-License-Identifier: GPL-3.0-only
"""Encoder for the xflash byte-LZ used by the Atom DAC+ images (decoder: image.decompress).

encode(data, esc, target_len) -> bytes of exactly target_len that decode to data.

Token costs (see image.py): literal 1 (2 if the byte equals an escape), E0 2 bytes
(len 3..18, dist 2..30 even), E1 2 bytes (len 3..6, dist 30..156 even), E2 3 bytes
(len 3..18, dist 30..8220 even). A parameter byte x == 0 always decodes as an
escaped literal, so E0/E1/E2 tokens with x == 0 are never emitted.
Optimal parse by DP, then padded to target_len by swapping a 2-byte match for an
equivalent 3-byte E2 (+1) or splitting a literal off a match (+1 / +2).
"""
from collections import defaultdict

MAXL = 18


def _match_len(d, i, dist, cap):
    n = 0
    lim = min(cap, len(d) - i)
    while n < lim and d[i + n] == d[i + n - dist]:
        n += 1
    return n


def _tok_bytes(kind, ln, dist, esc):
    e0, e1, e2 = esc
    if kind == 'E0':
        x = ((ln - 3) << 4) | (dist // 2)
        assert 1 <= dist // 2 <= 15 and x
        return bytes([e0, x])
    if kind == 'E1':
        x = ((ln - 3) << 6) | (dist // 2 - 15)
        assert 0 <= dist // 2 - 15 <= 63 and ln <= 6 and x
        return bytes([e1, x])
    k = dist // 2 - 15
    x = ((ln - 3) << 4) | (k >> 8)
    assert 0 <= k <= 0xfff and x
    return bytes([e2, x, k & 0xff])


def legal(kind, l, dist):
    if l < 3 or dist & 1: return False
    if kind == 'E0': return l <= 18 and 2 <= dist <= 30
    if kind == 'E1': return l <= 6 and 30 <= dist <= 156 and not (l == 3 and dist == 30)
    return l <= 18 and 30 <= dist <= 8220 and not (l == 3 and dist // 2 - 15 < 256)


def _options(d, i, chain, esc):
    """Best (kind, len, dist) candidates at i: for each kind the longest legal match."""
    best = {}
    if i + 3 > len(d):
        return best
    # E0: dist 2..30
    for dist in range(2, 31, 2):
        if dist > i: break
        L = _match_len(d, i, dist, MAXL)
        if L >= 3 and L > best.get('E0', (0,))[0]:
            best['E0'] = (L, dist)
    # E1: dist 30..156, len 3..6, x != 0 (len3 & dist30 is illegal)
    for dist in range(30, 157, 2):
        if dist > i: break
        L = _match_len(d, i, dist, 6)
        if L == 3 and dist == 30:
            continue
        if L >= 3 and L > best.get('E1', (0,))[0]:
            best['E1'] = (L, dist)
    # E2: dist 30..8220 via hash chain on 3-byte prefix
    key = bytes(d[i:i + 3])
    for j in reversed(chain.get(key, ())):
        dist = i - j
        if dist > 8220: break
        if dist < 30 or dist & 1: continue
        L = _match_len(d, i, dist, MAXL)
        if not legal('E2', L, dist): continue
        if L > best.get('E2', (0,))[0]:
            best['E2'] = (L, dist)
            if L == MAXL: break
    return best


def encode(d, esc, target_len=None):
    d = bytes(d); n = len(d)
    chain = defaultdict(list)
    opts = []
    for i in range(n):
        opts.append(_options(d, i, chain, esc))
        if i + 3 <= n:
            chain[d[i:i + 3]].append(i)
    INF = 1 << 60
    cost = [INF] * (n + 1); cost[n] = 0; choice = [None] * n
    for i in range(n - 1, -1, -1):
        c = (2 if d[i] in esc else 1) + cost[i + 1]; ch = ('L',)
        for kind, (L, dist) in opts[i].items():
            tc = 3 if kind == 'E2' else 2
            for l in range(3, L + 1):
                if not legal(kind, l, dist): continue
                if tc + cost[i + l] < c:
                    c = tc + cost[i + l]; ch = (kind, l, dist)
        cost[i] = c; choice[i] = ch
    toks = []; i = 0
    while i < n:
        ch = choice[i]
        if ch[0] == 'L': toks.append(('L', d[i])); i += 1
        else: toks.append(ch); i += ch[1]

    def size(t):
        if t[0] == 'L': return 2 if t[1] in esc else 1
        return 3 if t[0] == 'E2' else 2
    total = sum(map(size, toks))
    if target_len is not None:
        if total > target_len:
            raise ValueError(f'encoded {total} > target {target_len}')
        need = target_len - total
        k = 0
        while need and k < len(toks):
            t = toks[k]
            if t[0] in ('E0', 'E1') and legal('E2', t[1], t[2]):
                toks[k] = ('E2', t[1], t[2]); need -= 1
            k += 1
        k = 0
        while need and k < len(toks):     # split first byte off a 2-byte match: +1 (or +2 if escape)
            t = toks[k]
            if t[0] in ('E0', 'E1', 'E2') and legal(t[0], t[1] - 1, t[2]):
                pos = sum(1 if x[0] == 'L' else x[1] for x in toks[:k])
                add = (2 if d[pos] in esc else 1)
                if add <= need:
                    toks[k:k + 1] = [('L', d[pos]), (t[0], t[1] - 1, t[2])]
                    need -= add
            k += 1
        if need:
            raise ValueError(f'could not pad, {need} bytes short')
    out = bytearray()
    for t in toks:
        if t[0] == 'L':
            out += bytes([t[1], 0]) if t[1] in esc else bytes([t[1]])
        else:
            out += _tok_bytes(t[0], t[1], t[2], esc)
    return bytes(out)
