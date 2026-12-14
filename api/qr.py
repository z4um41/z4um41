"""Minimal, zero-dependency ISO/IEC 18004 QR Code SVG generator (Byte mode, EC Level L, Versions 1-10)."""
from __future__ import annotations

from typing import Sequence

# (version, total_data_codewords, ec_per_block, blocks_spec [(count, data_cw), ...], alignment_centers)
_VERSION_SPECS: tuple[tuple[int, int, int, tuple[tuple[int, int], ...], tuple[int, ...]], ...] = (
    (1, 19, 7, ((1, 19),), ()),
    (2, 34, 10, ((1, 34),), (6, 18)),
    (3, 55, 15, ((1, 55),), (6, 22)),
    (4, 80, 20, ((1, 80),), (6, 26)),
    (5, 108, 26, ((1, 108),), (6, 30)),
    (6, 136, 18, ((2, 68),), (6, 34)),
    (7, 156, 20, ((2, 78),), (6, 22, 38)),
    (8, 194, 24, ((2, 97),), (6, 24, 42)),
    (9, 232, 30, ((2, 116),), (6, 26, 46)),
    (10, 274, 18, ((2, 68), (2, 69)), (6, 28, 50)),
)

# GF(256) tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: Sequence[int], ec_count: int) -> list[int]:
    gen = _rs_generator(ec_count)
    rem = [0] * ec_count
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor != 0:
            for i in range(ec_count):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def _format_bits(mask: int) -> int:
    # EC Level L = 01
    data = (0b01 << 3) | mask
    rem = data << 10
    for shift in range(14, 9, -1):
        if rem & (1 << shift):
            rem ^= 0x537 << (shift - 10)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version << 12
    for shift in range(17, 11, -1):
        if rem & (1 << shift):
            rem ^= 0x1F25 << (shift - 12)
    return (version << 12) | rem


def _mask_fn(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask == 5:
        return (r * c) % 2 + (r * c) % 3 == 0
    if mask == 6:
        return ((r * c) % 2 + (r * c) % 3) % 2 == 0
    return ((r + c) % 2 + (r * c) % 3) % 2 == 0


def _penalty(grid: list[list[bool]]) -> int:
    n = len(grid)
    score = 0
    # Rule 1: 5+ same-color runs in rows/cols
    for r in range(n):
        run = 1
        for c in range(1, n):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
            else:
                run = 1
    for c in range(n):
        run = 1
        for r in range(1, n):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
                if run == 5:
                    score += 3
                elif run > 5:
                    score += 1
            else:
                run = 1
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    return score


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode UTF-8 text into a boolean QR matrix (True = dark module)."""
    payload = text.encode("utf-8")
    spec = None
    for candidate in _VERSION_SPECS:
        ver, total_data_cw, _, _, _ = candidate
        cc_bits = 8 if ver <= 9 else 16
        # 4-bit mode + cc_bits + 8*len(payload) must fit in total_data_cw * 8 bits
        if 4 + cc_bits + 8 * len(payload) <= total_data_cw * 8:
            spec = candidate
            break
    if spec is None:
        raise ValueError(f"QR payload too large ({len(payload)} bytes; max 271 bytes)")

    version, total_data_cw, ec_per_block, blocks_spec, align_centers = spec
    size = 17 + 4 * version

    # Build bit stream: Byte mode (0100) + char count + payload + terminator + pad
    bits: list[int] = [0, 1, 0, 0]
    cc_bits = 8 if version <= 9 else 16
    for shift in range(cc_bits - 1, -1, -1):
        bits.append((len(payload) >> shift) & 1)
    for b in payload:
        for shift in range(7, -1, -1):
            bits.append((b >> shift) & 1)
    max_bits = total_data_cw * 8
    for _ in range(min(4, max_bits - len(bits))):
        bits.append(0)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        val = 0
        for bit in bits[i : i + 8]:
            val = (val << 1) | bit
        data_cw.append(val)
    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_bytes[pad_idx % 2])
        pad_idx += 1

    # Split into blocks and interleave data + EC codewords
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for count, cw_len in blocks_spec:
        for _ in range(count):
            blk = data_cw[pos : pos + cw_len]
            pos += cw_len
            data_blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_per_block))

    final_cw: list[int] = []
    max_d = max(len(b) for b in data_blocks)
    for i in range(max_d):
        for b in data_blocks:
            if i < len(b):
                final_cw.append(b[i])
    for i in range(ec_per_block):
        for b in ec_blocks:
            final_cw.append(b[i])

    code_bits: list[bool] = []
    for cw in final_cw:
        for shift in range(7, -1, -1):
            code_bits.append(bool((cw >> shift) & 1))

    # Build base matrix and function-module mask
    base = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        base[r][c] = val
        is_func[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_func(r, c, in_outer and (on_border or in_center))

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Alignment patterns
    for ar in align_centers:
        for ac in align_centers:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == size - 7) or (ar == size - 7 and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dist = max(abs(dr), abs(dc))
                    set_func(ar + dr, ac + dc, dist != 1)

    # Dark module + reserve format areas
    set_func(4 * version + 9, 8, True)
    for i in range(9):
        if not is_func[8][i]:
            set_func(8, i, False)
        if not is_func[i][8]:
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, size - 1 - i, False)
        set_func(size - 1 - i, 8, False)

    # Version info for v7+
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a, b = size - 11 + (i % 3), i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    # Place data bits in upward/downward 2-column zig-zag
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[row][c]:
                    base[row][c] = code_bits[bit_idx] if bit_idx < len(code_bits) else False
                    bit_idx += 1
        upward = not upward
        col -= 2

    # Evaluate all 8 masks and pick the lowest penalty
    best_grid: list[list[bool]] | None = None
    best_score = 10**9
    for mask in range(8):
        cand = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and _mask_fn(mask, r, c):
                    cand[r][c] = not cand[r][c]
        fbits = _format_bits(mask)
        # Format strip around top-left finder
        coords_a = (
            (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
            (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
        )
        for i, (r, c) in enumerate(coords_a):
            cand[r][c] = bool((fbits >> (14 - i)) & 1)
        # Format strip around bottom-left and top-right finders
        for i in range(7):
            cand[size - 1 - i][8] = bool((fbits >> (14 - i)) & 1)
        for i in range(8):
            cand[8][size - 8 + i] = bool((fbits >> (7 - i)) & 1)
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand

    assert best_grid is not None
    return best_grid


def render_qr_svg(text: str, *, quiet: int = 4, module_px: int = 6) -> str:
    """Render UTF-8 text as a crisp, self-contained monochrome SVG QR code."""
    matrix = encode_qr_matrix(text)
    n = len(matrix)
    total = (n + 2 * quiet) * module_px
    rects: list[str] = []
    for r, row in enumerate(matrix):
        y = (r + quiet) * module_px
        for c, dark in enumerate(row):
            if dark:
                x = (c + quiet) * module_px
                rects.append(f"M{x} {y}h{module_px}v{module_px}h-{module_px}z")
    path_d = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" shape-rendering="crispEdges" role="img" '
        f'aria-label="ZAUM mobile pairing QR code">'
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<path d="{path_d}" fill="#000000"/>'
        f"</svg>"
    )
