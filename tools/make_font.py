"""Draw "Zyablick Caps", the caption lettering of the channel, and write fonts/ZyablickCaps.ttf.

Every letter is built here from bars, diagonals and rings. No existing font file is used.
Sizes are measured from the channel's captions: capitals are 107 units high, strokes 27 wide.
Run: python tools/make_font.py
"""
from math import cos, pi, radians, sin
from pathlib import Path
import struct

H, S, K = 107, 27, 700 / 107      # capital height, stroke, units per measured pixel
ASCENT, DESCENT = 950, 250
NAME = 'Zyablick Caps'
IN = S - 1                         # parts overlap by one unit and never share an edge: that would leave dents


def box(x0, y0, x1, y1):
    return [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]


def arc(cx, cy, rx, ry, ix, iy, a0, a1):
    """Part of a ring from angle a0 to a1, counterclockwise degrees."""
    n = max(4, round(abs(a1 - a0) / 6))
    steps = [radians(a0 + (a1 - a0) * i / n) for i in range(n + 1)]
    return [(cx + rx * cos(a), cy + ry * sin(a)) for a in steps] + [(cx + ix * cos(a), cy + iy * sin(a)) for a in reversed(steps)]


def ring(x0, x1, y0=-1, y1=H + 1, s=S, t=26):
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    return [arc(cx, cy, rx, ry, rx - s, ry - t, 0, 180), arc(cx, cy, rx, ry, rx - s, ry - t, 180, 360)]


def bowl(x0, x1, y0, y1, t=26):
    """Two bars closed by a half ring on the right."""
    r = (y1 - y0) / 2
    c = x1 - r
    return [box(x0, y0, c + .5, y0 + t), box(x0, y1 - t, c + .5, y1), arc(c, y0 + r, r, r, r - t, r - t, -90, 90)]


def flip(shapes, w):
    return [[(w - x, y) for x, y in p] for p in shapes]


def wide(shapes, old, new):
    return [[(x * new / old, y) for x, y in p] for p in shapes]


def shift(shapes, dx, dy=0):
    return [[(x + dx, y + dy) for x, y in p] for p in shapes]


def diagonal(w):
    """Diagonal of И between the stems; it overlaps each stem by one unit."""
    slope = (H - 8) / (w - 49)
    y = 8 + (IN - 9) * slope
    return [(IN, 0), (IN, y), (w - 40, H), (w - IN, H), (w - IN, H - y), (40, 0)]


def arms(x, reach):
    up = [(x, 53), (x, 66), (x + reach - 34, H), (x + reach, H), (x + 25, 53)]
    return [up, [(a, H - b) for a, b in up]]  # x is one unit inside the stem


MID0, MID1 = 40.5, 66.5
STEM = box(0, 0, S, H)
E = [STEM, box(IN, 0, 105, 26), box(IN, MID0, 98, MID1), box(IN, H - 26, 105, H)]
LAMBDA = [[(0, 0), (45, H), (60, H), (60, 72), (31, 0)], [(120, 0), (75, H), (60, H), (60, 72), (89, 0)]]
P = [STEM] + bowl(IN, 109, MID0 - 1, H)
SOFT = [STEM] + bowl(IN, 108, 0, MID1)
I_CYR = [STEM, box(105 - S, 0, 105, H), diagonal(105)]
C = [arc(67, H / 2, 67, H / 2 + 1, 40, H / 2 - 25, 40, 320)]
THREE = [arc(63, 74.5, 55, 33.5, 29, 7.5, -90, 152), arc(63, 32.5, 58, 33.5, 31, 7.5, -152, 90), box(40, MID0 + .5, 63.5, MID1 - .5)]
U_CYR = [[(92, H), (123, H), (56, 0), (24, 0)], [(0, H), (32, H), (74, 42), (56, 14)]]
BREVE = [arc(0, 0, 37, 29, 14, 8, 180, 360)]
SH = [STEM, box(57, 0, 84, H), box(141 - S, 0, 141, H), box(IN, 0, 58, 26), box(83, 0, 115, 26)]
N_CYR = [STEM, box(112 - S, 0, 112, H), box(IN, MID0, 86, MID1)]
G_CYR = [STEM, box(IN, H - 26, 90, H)]
DOT = 25


def dots(w):
    return [box(w / 2 - 34, H + 11, w / 2 - 34 + DOT, H + 11 + DOT), box(w / 2 + 9, H + 11, w / 2 + 9 + DOT, H + 11 + DOT)]


YU = [STEM, box(IN, MID0, 50, MID1)] + ring(41, 163, s=26)
CHE = [box(110 - S, 0, 110, H), box(0, 72, S, H), box(38, 33, 84, 59), arc(39, 72, 39, 39, 12, 13, 180, 270)]
# glyph: (left bearing, width, right bearing, shapes)
G = {
    'А': (-3, 125, -3, wide(LAMBDA + [[(14, 18), (24, 42), (96, 42), (106, 18)]], 120, 125)),
    'Б': (12, 108, 6, SOFT + [box(IN, H - 26, 98, H)]),
    'В': (12, 105, 10, [STEM] + bowl(IN, 100, MID0, H)[1:] + bowl(IN, 105, 0, MID1)),
    'Г': (12, 90, 2, G_CYR),
    'Ґ': (12, 90, 2, G_CYR + [box(66, H - 1, 90, H + 20)]),
    'Д': (-2, 124, 8, shift([[(a * .86 + 4, max(b, 4)) for a, b in p] for p in LAMBDA], 5) + [box(0, 0, 124, 25), box(0, -22, 24, 1), box(100, -22, 124, 1)]),
    'Е': (12, 105, 8, E), 'Ё': (12, 105, 8, E + dots(105)),
    'Ж': (-1, 156, -1, [box(64.5, 0, 91.5, H)] + arms(90.5, 65.5) + flip(arms(90.5, 65.5), 156)),
    'З': (2, 121, 9, THREE),
    'И': (12, 105, 12, I_CYR), 'Й': (12, 105, 12, I_CYR + shift(BREVE, 52.5, H + 38)),
    'І': (12, 27, 12, [STEM]), 'Ї': (24, 27, 24, [STEM] + dots(27)),
    'К': (12, 105, -1, [STEM] + arms(IN, 79)),
    'Л': (-4, 120, -4, LAMBDA),
    'М': (12, 115, 12, [STEM, box(115 - S, 0, 115, H), [(IN, H), (29, H), (57.5, 62), (86, H), (115 - IN, H), (115 - IN, 66.8), (57.5, 18), (IN, 66.8)]]),
    'Н': (12, 112, 12, N_CYR),
    'О': (5, 132, 5, ring(0, 132)),
    'П': (12, 108, 12, [STEM, box(108 - S, 0, 108, H), box(IN, H - 26, 82, H)]),
    'Р': (12, 109, 3, P),
    'С': (5, 118, 8, C),
    'Т': (-4, 110, -4, [box(0, H - 26, 110, H), box(41.5, 0, 68.5, H - 25)]),
    'У': (-1, 120, 0, wide(U_CYR, 123, 120)),
    'Ф': (5, 146, 5, ring(0, 146, 12, 95, t=25) + [box(59.5, 0, 86.5, H)]),
    'Х': (-3, 127, -3, [[(0, H), (36, H), (127, 0), (91, 0)], [(127, H), (91, H), (0, 0), (36, 0)]]),
    'Ц': (12, 121, 4, [STEM, box(82, 0, 82 + S, H), box(IN, 0, 83, 26), box(108, 0, 121, 26), box(97, -22, 121, 1)]),
    'Ч': (5, 110, 12, CHE),
    'Ш': (12, 141, 12, SH), 'Щ': (12, 156, 4, SH + [box(140, 0, 156, 26), box(132, -22, 156, 1)]),
    'Ъ': (-2, 132, 6, shift(SOFT, 24) + [box(0, H - 26, 25, H)]),
    'Ы': (12, 143, 12, [STEM] + bowl(IN, 103, 0, MID1) + [box(116, 0, 143, H)]),
    'Ь': (12, 108, 6, SOFT),
    'Э': (3, 115, 8, flip(C, 115) + [box(40, MID0, 100, MID1)]),
    'Є': (5, 118, 8, C + [box(13, MID0, 75, MID1)]),
    'Ю': (12, 163, 5, YU),
    'Я': (3, 109, 12, flip(P, 109) + [[(0, 0), (33, 0), (66, 46), (32, 46)]]),
    '0': (6, 118, 6, ring(0, 118)),
    '1': (58, 28, 62, [box(0, 0, 28, H)]),
    '2': (4, 108, 6, [arc(54, 74.5, 52, 33.5, 26, 7.5, -62, 165), box(0, 0, 108, 26), [(0, 20), (0, 26), (70, 58), (88, 48), (40, 20)]]),
    '3': (2, 121, 9, THREE),
    '4': (2, 116, 6, [box(66, 0, 93, H), box(0, 20, 67, 45), box(92, 20, 116, 45), [(1, 44), (52, H), (67, H), (67, 87), (32, 44)]]),
    '5': (10, 108, 6, bowl(0, 108, 0, 68) + [box(0, 67, S, H), box(IN, H - 26, 98, H)]),
    '6': (6, 110, 6, ring(0, 110, -1, 68, t=25) + [[(2, 40), (50, H), (84, H), (30, 30)]]),
    '7': (2, 104, 2, [box(0, H - 26, 104, H), [(72, H - 25), (104, H - 25), (104, H - 27), (50, 0), (19, 0)]]),
    '8': (6, 112, 6, ring(0, 112, -1, 66, t=25) + ring(5, 107, 41, H + 1, t=25)),
    '9': (6, 110, 6, [[(110 - x, H - y) for x, y in p] for p in ring(0, 110, -1, 68, t=25) + [[(2, 40), (50, H), (84, H), (30, 30)]]]),
    '-': (10, 58, 10, [box(0, 42, 58, 65)]), '—': (10, 100, 10, [box(0, 42, 100, 65)]),
    '.': (10, 27, 10, [box(0, 0, 27, 27)]), ',': (10, 27, 10, [[(0, 27), (27, 27), (27, 6), (12, -18), (0, -18)]]),
    '!': (14, 27, 14, [box(0, 38, 27, H), box(0, 0, 27, 27)]),
    '?': (4, 100, 4, [arc(50, 74.5, 49, 33.5, 23, 8, -90, 160), box(37, 38, 63, 66), box(37, 0, 64, 27)]),
    ':': (10, 27, 10, [box(0, 0, 27, 27), box(0, 48, 27, 75)]), '+': (8, 86, 8, [box(0, 41, 86, 66), box(30.5, 10, 55.5, 97)]),
    '*': (6, 60, 6, [[(30 + r * cos(a), 78 + r * sin(a)) for a, r in ((radians(90 - 36 * i), 30 if i % 2 == 0 else 12) for i in range(10))]]),
    "'": (8, 22, 8, [box(0, 70, 22, H)]),
    '%': (6, 142, 6, shift(ring(0, 60, 50, H + 1, 20, 18), 0) + ring(82, 142, -1, 57, 20, 18) + [[(28, 0), (90, H), (114, H), (52, 0)]]),
    'D': (12, 118, 5, [STEM, box(IN, 0, 60.5, 26), box(IN, H - 26, 60.5, H), arc(60, H / 2, 58, H / 2, 31, H / 2 - 26, -90, 90)]),
    'F': (12, 98, 2, [STEM, box(IN, H - 26, 98, H), box(IN, 34, 90, 60)]),
    'G': (5, 124, 8, C + [box(64, 34, 124, 58), box(98, 12, 124, 58)]),
    'J': (2, 90, 12, [box(63, 36, 90, H), arc(45, 38, 45, 39, 18, 13, 180, 360)]),
    'L': (12, 92, 4, [STEM, box(IN, 0, 92, 26)]),
    'N': (12, 108, 12, [STEM, box(81, 0, 108, H), [(IN, H), (32, H), (82, 37), (82, 0), (76, 0), (IN, 70)]]),
    'Q': (5, 132, 5, ring(0, 132) + [[(70, 40), (94, 52), (132, 0), (98, 0)]]),
    'R': (12, 109, 1, P + [[(106, 0), (72, 0), (38, 46), (74, 46)]]),
    'S': (5, 108, 5, [arc(56, 74, 52, 34, 26, 8, 25, 270), arc(52, 33, 52, 34, 26, 8, -155, 90), box(50, MID0, 58, MID1)]),
    'U': (12, 112, 12, [box(0, 50, S, H), box(85, 50, 112, H), arc(56, 50.5, 56, 51.5, 29, 25.5, 180, 360)]),
    'V': (-4, 120, -4, [[(x, H - y) for x, y in p] for p in LAMBDA]),
    'W': (-3, 176, -3, [[(0, H), (30, H), (56, 40), (88, H), (88, 60), (60, 0), (42, 0)], [(176, H), (146, H), (120, 40), (88, H), (88, 60), (116, 0), (134, 0)]]),
    'Y': (-3, 122, -3, [box(47.5, 0, 74.5, 50), [(0, H), (34, H), (61, 66), (88, H), (122, H), (74.5, 40), (47.5, 40)]]),
    'Z': (5, 104, 5, [box(0, 0, 104, 26), box(0, H - 26, 104, H), [(0, 20), (66, H - 20), (104, H - 20), (38, 20)]]),
}
for latin, cyrillic in zip('ABCEHIKMOPTX', 'АВСЕНІКМОРТХ'):
    G[latin] = G[cyrillic]
for a, b in (('–', '—'), ('’', "'"), ('ʼ', "'")):
    G[a] = G[b]
SPACE = 85


def clockwise(p):
    return p if sum((b[0] - a[0]) * (b[1] + a[1]) for a, b in zip(p, p[1:] + p[:1])) > 0 else p[::-1]


def glyph(shapes, left):
    """Simple TrueType glyph of straight segments; overlaps are filled by the nonzero rule."""
    contours = []
    for p in shapes:
        points = []
        for x, y in clockwise(p):
            q = (round((x + left) * K), round(y * K))
            if not points or points[-1] != q:
                points.append(q)
        if points[0] == points[-1]:
            points.pop()
        contours.append(points)
    flat = [q for c in contours for q in c]
    if not flat:
        return b'', (0, 0, 0, 0), 0, 0
    xs, ys = [q[0] for q in flat], [q[1] for q in flat]
    bounds = min(xs), min(ys), max(xs), max(ys)
    data = struct.pack('>hhhhh', len(contours), *bounds)
    end = -1
    for c in contours:
        end += len(c)
        data += struct.pack('>H', end)
    data += struct.pack('>H', 0) + bytes([0x41] + [1] * (len(flat) - 1))   # first flag: overlapping contours
    for axis in (0, 1):
        last = 0
        for q in flat:
            data += struct.pack('>h', q[axis] - last)
            last = q[axis]
    return data + b'\0' * (-len(data) % 4), bounds, len(flat), len(contours)


def build():
    chars = {ord(' '): (b'', (0, 0, 0, 0), 0, 0, round(SPACE * K)), 0xA0: (b'', (0, 0, 0, 0), 0, 0, round(SPACE * K))}
    for ch, (left, width, right, shapes) in G.items():
        made = (*glyph(shapes, left), round((left + width + right) * K))
        for code in {ord(ch), ord(ch.lower())} if len(ch.lower()) == 1 else {ord(ch)}:
            chars[code] = made
    codes = sorted(chars)
    glyphs = [(*glyph([box(0, 0, 60, H)], 10), round(80 * K))] + [chars[c] for c in codes]
    glyf, loca = b'', [0]
    for g in glyphs:
        glyf += g[0]
        loca.append(len(glyf))
    boxes = [g[1] for g in glyphs if g[0]]
    x0, y0, x1, y1 = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
    segments = [[codes[0], codes[0], 1]]
    for i, c in enumerate(codes[1:], 2):
        if c == segments[-1][1] + 1:
            segments[-1][1] = c
        else:
            segments.append([c, c, i])
    segments.append([0xFFFF, 0xFFFF, 0])
    n = len(segments)
    top = 2 ** (n.bit_length() - 1)
    sub = struct.pack('>HHHH', n * 2, top * 2, n.bit_length() - 1, (n - top) * 2)
    sub += struct.pack(f'>{n}H', *(s[1] for s in segments)) + b'\0\0' + struct.pack(f'>{n}H', *(s[0] for s in segments))
    sub += struct.pack(f'>{n}H', *((s[2] - s[0]) & 0xFFFF if s[0] != 0xFFFF else 1 for s in segments)) + struct.pack(f'>{n}H', *[0] * n)
    cmap = struct.pack('>HHHHI', 0, 1, 3, 1, 12) + struct.pack('>HHH', 4, len(sub) + 6, 0) + sub
    names = [(0, 'Drawn for the Zyabick Studio project'), (1, NAME), (2, 'Regular'), (3, NAME + ' 1.0'), (4, NAME), (5, 'Version 1.0'), (6, NAME.replace(' ', ''))]
    records = text = b''
    for ident, value in names:
        raw = value.encode('utf-16-be')
        records += struct.pack('>6H', 3, 1, 0x409, ident, len(raw), len(text))
        text += raw
    widths = [g[4] for g in glyphs]
    tables = {
        b'OS/2': struct.pack('>HhHHH10h', 4, sum(widths) // len(widths), 400, 5, 0, 650, 600, 0, 75, 650, 600, 0, 350, 50, 300) + struct.pack('>h', 0)
                 + bytes(10) + struct.pack('>4I', 0x203, 0, 0, 0) + b'ZYAB' + struct.pack('>HHHhhhHH', 0x40, codes[0], codes[-1], ASCENT, -DESCENT, 0, ASCENT, DESCENT)
                 + struct.pack('>IIhhHHH', 5, 0, 700, 700, 0, 32, 1),
        b'cmap': cmap, b'glyf': glyf,
        b'head': struct.pack('>IIIIHHQQhhhhHHhhh', 0x10000, 0x10000, 0, 0x5F0F3CF5, 3, 1000, 3800000000, 3800000000, x0, y0, x1, y1, 0, 8, 2, 1, 0),
        b'hhea': struct.pack('>IhhhHhhhhhh4hhH', 0x10000, ASCENT, -DESCENT, 0, max(widths), x0, 0, x1, 1, 0, 0, 0, 0, 0, 0, 0, len(glyphs)),
        b'hmtx': b''.join(struct.pack('>Hh', g[4], g[1][0]) for g in glyphs),
        b'loca': struct.pack(f'>{len(loca)}I', *loca),
        b'maxp': struct.pack('>IH13H', 0x10000, len(glyphs), max(g[2] for g in glyphs), max(g[3] for g in glyphs), 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0),
        b'name': struct.pack('>HHH', 0, len(names), 6 + len(records)) + records + text,
        b'post': struct.pack('>IihhIIIII', 0x30000, 0, -75, 50, 0, 0, 0, 0, 0),
    }

    def checksum(data):
        data += b'\0' * (-len(data) % 4)
        return sum(struct.unpack(f'>{len(data) // 4}I', data)) & 0xFFFFFFFF
    power = 2 ** (len(tables).bit_length() - 1)
    head = struct.pack('>IHHHH', 0x10000, len(tables), power * 16, len(tables).bit_length() - 1, (len(tables) - power) * 16)
    offset, body = 12 + 16 * len(tables), b''
    for tag in sorted(tables):
        data = tables[tag]
        head += tag + struct.pack('>III', checksum(data), offset + len(body), len(data))
        body += data + b'\0' * (-len(data) % 4)
    font = bytearray(head + body)
    where = next(offset + len(b''.join(tables[t] + b'\0' * (-len(tables[t]) % 4) for t in sorted(tables) if t < b'head')) for _ in (0,))
    struct.pack_into('>I', font, where + 8, (0xB1B0AFBA - checksum(bytes(font))) & 0xFFFFFFFF)
    return bytes(font)


if __name__ == '__main__':
    target = Path(__file__).resolve().parents[1] / 'fonts' / 'ZyablickCaps.ttf'
    target.write_bytes(build())
    print(target.name, target.stat().st_size, 'bytes', len(G), 'glyphs')
