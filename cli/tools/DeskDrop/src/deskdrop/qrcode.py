"""Pure Python ISO/IEC 18004 QR Code encoder (Byte mode, Versions 1-10, EC L/M).

Supports two output formats:
- Terminal Unicode half-block characters (with optional ANSI black-on-white quiet zone)
- Compact standalone SVG with merged path for crisp high-DPI rendering
"""

from __future__ import annotations

from dataclasses import dataclass

# (total_cw, ec_cw_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw)
_EC_TABLE: dict[str, dict[int, tuple[int, int, int, int, int, int]]] = {
    "L": {
        1: (26, 7, 1, 19, 0, 0),
        2: (44, 10, 1, 34, 0, 0),
        3: (70, 15, 1, 55, 0, 0),
        4: (100, 20, 1, 80, 0, 0),
        5: (134, 26, 1, 108, 0, 0),
        6: (172, 18, 2, 68, 0, 0),
        7: (196, 20, 2, 78, 0, 0),
        8: (242, 24, 2, 97, 0, 0),
        9: (292, 30, 2, 116, 0, 0),
        10: (346, 18, 2, 68, 2, 69),
    },
    "M": {
        1: (26, 10, 1, 16, 0, 0),
        2: (44, 16, 1, 28, 0, 0),
        3: (70, 26, 1, 44, 0, 0),
        4: (100, 18, 2, 32, 0, 0),
        5: (134, 24, 2, 43, 0, 0),
        6: (172, 16, 4, 27, 0, 0),
        7: (196, 18, 4, 31, 0, 0),
        8: (242, 22, 2, 38, 2, 39),
        9: (292, 22, 3, 36, 2, 37),
        10: (346, 26, 4, 43, 1, 44),
    },
}

_EC_FORMAT_BITS = {"L": 0b01, "M": 0b00}

_ALIGNMENT_CENTERS: dict[int, tuple[int, ...]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

_REMAINDER_BITS: dict[int, int] = {
    1: 0,
    2: 7,
    3: 7,
    4: 7,
    5: 7,
    6: 7,
    7: 0,
    8: 0,
    9: 0,
    10: 0,
}

# GF(256) with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_val = 1
for _i in range(255):
    _GF_EXP[_i] = _val
    _GF_LOG[_val] = _i
    _val <<= 1
    if _val & 0x100:
        _val ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(ec_len: int) -> list[int]:
    poly = [1]
    for i in range(ec_len):
        factor = [1, _GF_EXP[i]]
        nxt = [0] * (len(poly) + 1)
        for j, a in enumerate(poly):
            for k, b in enumerate(factor):
                nxt[j + k] ^= _gf_mul(a, b)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data) :]


def compute_format_bits(ec_level: str, mask: int) -> int:
    """Compute BCH(15,5) QR format information integer masked with 0x5412."""
    data = (_EC_FORMAT_BITS[ec_level] << 3) | (mask & 0x7)
    d = data << 10
    for shift in range(4, -1, -1):
        if d & (1 << (shift + 10)):
            d ^= 0x537 << shift
    return ((data << 10) | d) ^ 0x5412


def compute_version_bits(version: int) -> int:
    """Compute BCH(18,6) QR version information integer (for Versions 7-40)."""
    d = version << 12
    for shift in range(5, -1, -1):
        if d & (1 << (shift + 12)):
            d ^= 0x1F25 << shift
    return (version << 12) | d


@dataclass(frozen=True)
class QRCode:
    version: int
    size: int
    ec_level: str
    mask: int
    matrix: list[list[bool]]


def _char_count_bits(version: int) -> int:
    return 8 if version <= 9 else 16


def _choose_version(payload_len: int, ec_level: str) -> int:
    table = _EC_TABLE[ec_level]
    for ver in range(1, 11):
        _, _, g1_b, g1_d, g2_b, g2_d = table[ver]
        data_cw = g1_b * g1_d + g2_b * g2_d
        needed_bits = 4 + _char_count_bits(ver) + payload_len * 8
        if needed_bits <= data_cw * 8:
            return ver
    raise ValueError(f"QR 数据过长（{payload_len} 字节），超出 Version 10 ({ec_level}) 容量上限")


def _encode_data_codewords(payload: bytes, version: int, ec_level: str) -> list[int]:
    _, _, g1_b, g1_d, g2_b, g2_d = _EC_TABLE[ec_level][version]
    capacity_cw = g1_b * g1_d + g2_b * g2_d
    capacity_bits = capacity_cw * 8

    bits: list[int] = []

    def _append_bits(value: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((value >> shift) & 1)

    # Byte mode indicator: 0100
    _append_bits(0b0100, 4)
    _append_bits(len(payload), _char_count_bits(version))
    for byte in payload:
        _append_bits(byte, 8)

    # Terminator (up to 4 zero bits)
    term_len = min(4, capacity_bits - len(bits))
    bits.extend([0] * term_len)

    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    # Pack into bytes
    codewords = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i : i + 8]:
            val = (val << 1) | b
        codewords.append(val)

    # Pad with alternating 0xEC, 0x11
    pad_bytes = (0xEC, 0x11)
    idx = 0
    while len(codewords) < capacity_cw:
        codewords.append(pad_bytes[idx & 1])
        idx += 1

    return codewords


def _build_final_bitstream(data_cw: list[int], version: int, ec_level: str) -> list[int]:
    _, ec_per_block, g1_b, g1_d, g2_b, g2_d = _EC_TABLE[ec_level][version]
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for _ in range(g1_b):
        blk = data_cw[offset : offset + g1_d]
        offset += g1_d
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_per_block))
    for _ in range(g2_b):
        blk = data_cw[offset : offset + g2_d]
        offset += g2_d
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_per_block))

    interleaved: list[int] = []
    max_data_len = max(len(b) for b in data_blocks)
    for i in range(max_data_len):
        for blk in data_blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_per_block):
        for blk in ec_blocks:
            interleaved.append(blk[i])

    bits: list[int] = []
    for cw in interleaved:
        for shift in range(7, -1, -1):
            bits.append((cw >> shift) & 1)
    bits.extend([0] * _REMAINDER_BITS[version])
    return bits


def _init_template(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = 17 + 4 * version
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = dark
            is_func[r][c] = True

    def _place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dark = (
                        dr in (0, 6)
                        or dc in (0, 6)
                        or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                else:
                    dark = False
                _set_func(r, c, dark)

    _place_finder(0, 0)
    _place_finder(0, size - 7)
    _place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        dark = (i % 2) == 0
        if not is_func[6][i]:
            _set_func(6, i, dark)
        if not is_func[i][6]:
            _set_func(i, 6, dark)

    # Alignment patterns (skipping overlaps with finders)
    centers = _ALIGNMENT_CENTERS[version]
    for cy in centers:
        for cx in centers:
            if (
                (cy <= 8 and cx <= 8)
                or (cy <= 8 and cx >= size - 9)
                or (cy >= size - 9 and cx <= 8)
            ):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    _set_func(cy + dr, cx + dc, dark)

    # Dark module
    _set_func(size - 8, 8, True)

    # Reserve format info areas
    for i in range(9):
        if i != 6:
            is_func[8][i] = True
            is_func[i][8] = True
    for i in range(8):
        is_func[8][size - 1 - i] = True
    for i in range(7):
        is_func[size - 1 - i][8] = True

    # Version info for Versions 7-10
    if version >= 7:
        ver_bits = compute_version_bits(version)
        for i in range(18):
            bit = bool((ver_bits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            _set_func(a, b, bit)
            _set_func(b, a, bit)

    return modules, is_func


def _place_format_info(matrix: list[list[bool]], ec_level: str, mask: int) -> None:
    """Place 15-bit BCH format info per ISO/IEC 18004 Figure 25 (MSB=bit 14, LSB=bit 0)."""
    size = len(matrix)
    fmt = compute_format_bits(ec_level, mask)

    # Primary copy around top-left finder
    for i in range(6):
        matrix[8][i] = bool((fmt >> (14 - i)) & 1)
    matrix[8][7] = bool((fmt >> 8) & 1)
    matrix[8][8] = bool((fmt >> 7) & 1)
    matrix[7][8] = bool((fmt >> 6) & 1)
    for i in range(6):
        matrix[i][8] = bool((fmt >> i) & 1)

    # Secondary copy: bits 14..8 in col 8 (bottom-up), bits 7..0 in row 8 (left-to-right).
    for i in range(7):
        matrix[size - 1 - i][8] = bool((fmt >> (14 - i)) & 1)
    for i in range(8):
        matrix[8][size - 8 + i] = bool((fmt >> (7 - i)) & 1)
    matrix[size - 8][8] = True


def _mask_condition(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    if mask == 7:
        return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0
    raise ValueError(f"Unsupported mask: {mask}")


def _place_data_bits(
    modules: list[list[bool]],
    is_func: list[list[bool]],
    bits: list[int],
) -> None:
    size = len(modules)
    bit_idx = 0
    total_bits = len(bits)
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    modules[r][c] = bool(bits[bit_idx]) if bit_idx < total_bits else False
                    bit_idx += 1
        col -= 2
        upward = not upward


def _penalty_score(matrix: list[list[bool]]) -> int:
    size = len(matrix)
    penalty = 0

    # Rule 1: runs of 5+ same color in rows and columns
    def _line_runs(line: list[bool]) -> int:
        score = 0
        run_len = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)
        return score

    for r in range(size):
        penalty += _line_runs(matrix[r])
    for c in range(size):
        penalty += _line_runs([matrix[r][c] for r in range(size)])

    # Rule 2: 2x2 blocks of same color
    for r in range(size - 1):
        row0 = matrix[r]
        row1 = matrix[r + 1]
        for c in range(size - 1):
            v = row0[c]
            if v == row0[c + 1] == row1[c] == row1[c + 1]:
                penalty += 3

    # Rule 3: finder-like patterns 1:1:3:1:1 adjacent to 4 light modules
    pat_a = (True, False, True, True, True, False, True, False, False, False, False)
    pat_b = (False, False, False, False, True, False, True, True, True, False, True)
    for r in range(size):
        row = tuple(matrix[r])
        for c in range(size - 10):
            seg = row[c : c + 11]
            if seg == pat_a or seg == pat_b:
                penalty += 40
    for c in range(size):
        col = tuple(matrix[r][c] for r in range(size))
        for r in range(size - 10):
            seg = col[r : r + 11]
            if seg == pat_a or seg == pat_b:
                penalty += 40

    # Rule 4: dark module balance
    dark_count = sum(1 for row in matrix for cell in row if cell)
    total = size * size
    pct = (dark_count * 100) / total
    five_k = int(abs(pct - 50.0) // 5)
    penalty += five_k * 10
    return penalty


def encode_qr(data: str | bytes, ec_level: str = "M") -> QRCode:
    """Encode UTF-8 string or raw bytes into a QRCode (Byte mode, Versions 1-10)."""
    level = ec_level.upper()
    if level not in _EC_TABLE:
        raise ValueError(f"不支持的纠错级别：{ec_level}（仅支持 L / M）")
    payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    version = _choose_version(len(payload), level)
    size = 17 + 4 * version

    data_cw = _encode_data_codewords(payload, version, level)
    bitstream = _build_final_bitstream(data_cw, version, level)

    base_modules, is_func = _init_template(version)
    _place_data_bits(base_modules, is_func, bitstream)

    best_mask = 0
    best_score: int | None = None
    best_matrix: list[list[bool]] = base_modules

    for mask in range(8):
        cand = [row[:] for row in base_modules]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and _mask_condition(mask, r, c):
                    cand[r][c] = not cand[r][c]
        _place_format_info(cand, level, mask)
        score = _penalty_score(cand)
        if best_score is None or score < best_score:
            best_score = score
            best_mask = mask
            best_matrix = cand

    return QRCode(
        version=version,
        size=size,
        ec_level=level,
        mask=best_mask,
        matrix=best_matrix,
    )


def render_unicode(
    matrix: list[list[bool]],
    *,
    border: int = 2,
    ansi: bool = False,
    invert: bool = False,
) -> str:
    """Render QR matrix using Unicode half-block chars (`█`, `▀`, `▄`, ` `).

    When ansi=True, outputs black foreground on white background so dark-mode
    terminals (Windows Terminal / PowerShell) scan reliably with a quiet zone.
    """
    n = len(matrix)
    pad = max(0, int(border))
    full = n + 2 * pad

    def _is_dark(r: int, c: int) -> bool:
        mr, mc = r - pad, c - pad
        if 0 <= mr < n and 0 <= mc < n:
            val = matrix[mr][mc]
        else:
            val = False
        return (not val) if invert else val

    lines: list[str] = []
    for r in range(0, full, 2):
        chars: list[str] = []
        for c in range(full):
            top = _is_dark(r, c)
            bot = _is_dark(r + 1, c) if (r + 1) < full else (True if invert else False)
            if top and bot:
                chars.append("█")
            elif top and not bot:
                chars.append("▀")
            elif not top and bot:
                chars.append("▄")
            else:
                chars.append(" ")
        line = "".join(chars)
        if ansi:
            lines.append(f"\x1b[30;47m{line}\x1b[0m")
        else:
            lines.append(line)
    return "\n".join(lines)


def render_svg(
    matrix: list[list[bool]],
    *,
    border: int = 4,
    module_size: int = 8,
    dark: str = "#111827",
    light: str = "#ffffff",
) -> str:
    """Render QR matrix as a crisp standalone SVG with merged path rectangles."""
    n = len(matrix)
    pad = max(0, int(border))
    unit = max(1, int(module_size))
    view_units = n + 2 * pad
    px = view_units * unit

    d_parts: list[str] = []
    for r, row in enumerate(matrix):
        c = 0
        while c < n:
            if row[c]:
                start = c
                while c < n and row[c]:
                    c += 1
                width = c - start
                d_parts.append(f"M{start + pad},{r + pad}h{width}v1h-{width}z")
            else:
                c += 1

    path_d = "".join(d_parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {view_units} {view_units}" '
        f'width="{px}" height="{px}" '
        f'shape-rendering="crispEdges" role="img" aria-label="DeskDrop QR Code">'
        f'<rect width="100%" height="100%" fill="{light}"/>'
        f'<path d="{path_d}" fill="{dark}"/>'
        f"</svg>"
    )
