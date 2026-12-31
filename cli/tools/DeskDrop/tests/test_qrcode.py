"""QR Code encoder tests: structure, BCH, RS syndromes, byte-mode round-trip V1-V10, SVG/Unicode."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from deskdrop.qrcode import (
    _ALIGNMENT_CENTERS,
    _EC_TABLE,
    _GF_EXP,
    _GF_LOG,
    _init_template,
    _mask_condition,
    compute_format_bits,
    compute_version_bits,
    encode_qr,
    render_svg,
    render_unicode,
)


def _gf_eval(poly: list[int], x: int) -> int:
    acc = 0
    for coef in poly:
        acc = (0 if acc == 0 else _GF_EXP[_GF_LOG[acc] + _GF_LOG[x]]) ^ coef
    return acc


def _decode_qr_payload(qr) -> bytes:
    """Independent matrix reader + BCH check + RS syndrome check + Byte-mode decoder."""
    size = qr.size
    version = qr.version
    ec_level = qr.ec_level
    mask = qr.mask
    matrix = qr.matrix

    # Read primary format bits per ISO/IEC 18004 Figure 25 (MSB=bit 14, LSB=bit 0)
    fmt_bits = 0
    for i in range(6):
        fmt_bits |= (1 if matrix[8][i] else 0) << (14 - i)
    fmt_bits |= (1 if matrix[8][7] else 0) << 8
    fmt_bits |= (1 if matrix[8][8] else 0) << 7
    fmt_bits |= (1 if matrix[7][8] else 0) << 6
    for i in range(6):
        fmt_bits |= (1 if matrix[i][8] else 0) << i
    expected_fmt = compute_format_bits(ec_level, mask)
    assert fmt_bits == expected_fmt, f"Format mismatch: {fmt_bits:#x} != {expected_fmt:#x}"

    # Verify secondary copy matches (bits 14..8 in col 8 bottom-up, bits 7..0 in row 8)
    fmt2 = 0
    for i in range(7):
        fmt2 |= (1 if matrix[size - 1 - i][8] else 0) << (14 - i)
    for i in range(8):
        fmt2 |= (1 if matrix[8][size - 8 + i] else 0) << (7 - i)
    assert fmt2 == expected_fmt, f"Secondary format mismatch: {fmt2:#x} != {expected_fmt:#x}"

    # Verify version bits for V7-V10
    if version >= 7:
        exp_ver = compute_version_bits(version)
        v1 = 0
        v2 = 0
        for i in range(18):
            a = size - 11 + (i % 3)
            b = i // 3
            v1 |= (1 if matrix[a][b] else 0) << i
            v2 |= (1 if matrix[b][a] else 0) << i
        assert v1 == exp_ver and v2 == exp_ver, f"Version bits mismatch for V{version}"

    # Extract raw codeword bits in zigzag order skipping function modules
    _, is_func = _init_template(version)
    bits: list[int] = []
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
                    val = matrix[r][c]
                    if _mask_condition(mask, r, c):
                        val = not val
                    bits.append(1 if val else 0)
        col -= 2
        upward = not upward

    total_cw, ec_per_block, g1_b, g1_d, g2_b, g2_d = _EC_TABLE[ec_level][version]
    codewords = []
    for i in range(total_cw):
        b = 0
        for j in range(8):
            b = (b << 1) | bits[i * 8 + j]
        codewords.append(b)

    # De-interleave blocks
    data_blocks = [[] for _ in range(g1_b + g2_b)]
    ec_blocks = [[] for _ in range(g1_b + g2_b)]
    idx = 0
    max_d = max(g1_d, g2_d) if g2_b else g1_d
    for pos in range(max_d):
        for bi in range(g1_b + g2_b):
            cap = g1_d if bi < g1_b else g2_d
            if pos < cap:
                data_blocks[bi].append(codewords[idx])
                idx += 1
    for _ in range(ec_per_block):
        for bi in range(g1_b + g2_b):
            ec_blocks[bi].append(codewords[idx])
            idx += 1
    assert idx == total_cw

    # Verify RS syndrome == 0 for every block
    for bi in range(g1_b + g2_b):
        block = data_blocks[bi] + ec_blocks[bi]
        for s in range(ec_per_block):
            syndrome = _gf_eval(block, _GF_EXP[s])
            assert syndrome == 0, f"RS syndrome non-zero for V{version} {ec_level} block {bi} root {s}"

    data_bytes = [b for blk in data_blocks for b in blk]
    data_bits: list[int] = []
    for cw in data_bytes:
        for shift in range(7, -1, -1):
            data_bits.append((cw >> shift) & 1)

    def _read_bits(pos: int, count: int) -> int:
        v = 0
        for k in range(count):
            v = (v << 1) | data_bits[pos + k]
        return v

    mode = _read_bits(0, 4)
    assert mode == 0b0100, f"Expected Byte mode 0b0100, got {mode:#b}"
    cc_bits = 8 if version <= 9 else 16
    length = _read_bits(4, cc_bits)
    start = 4 + cc_bits
    out = bytes(_read_bits(start + i * 8, 8) for i in range(length))
    return out


class TestQRCode(unittest.TestCase):
    def test_finder_timing_and_dark_module_structure(self) -> None:
        qr = encode_qr("http://192.168.1.23:8790/?t=abc123XYZ", ec_level="M")
        self.assertEqual(qr.size, 17 + 4 * qr.version)
        self.assertEqual(len(qr.matrix), qr.size)
        self.assertTrue(all(len(row) == qr.size for row in qr.matrix))

        # Check all three 7x7 finder corners
        for top, left in ((0, 0), (0, qr.size - 7), (qr.size - 7, 0)):
            for dr in range(7):
                for dc in range(7):
                    expected = dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                    self.assertEqual(qr.matrix[top + dr][left + dc], expected)

        # Timing patterns
        for i in range(8, qr.size - 8):
            self.assertEqual(qr.matrix[6][i], i % 2 == 0)
            self.assertEqual(qr.matrix[i][6], i % 2 == 0)

        # Dark module
        self.assertTrue(qr.matrix[qr.size - 8][8])

    def test_roundtrip_versions_1_to_10_both_ec_levels(self) -> None:
        # Lengths chosen to hit every version from V1 through V10 for EC M
        sample_lengths_m = [10, 20, 38, 56, 80, 100, 118, 145, 175, 205]
        seen_versions = set()
        for n in sample_lengths_m:
            payload = ("A" * (n - 4)) + "1234"
            qr = encode_qr(payload, ec_level="M")
            seen_versions.add(qr.version)
            decoded = _decode_qr_payload(qr)
            self.assertEqual(decoded, payload.encode("utf-8"))
        self.assertEqual(seen_versions, set(range(1, 11)))

        # Also test V10 with 16-bit character count under EC L and UTF-8 URL payload
        for url in (
            "http://192.168.100.88:8790/?t=AbCdEfGhIjKlMnOpQrStUvWxYz012345",
            "https://example.local/中文?k=" + "x" * 210,
        ):
            qr_l = encode_qr(url, ec_level="L")
            self.assertEqual(_decode_qr_payload(qr_l), url.encode("utf-8"))
            qr_m = encode_qr(url, ec_level="M") if len(url.encode("utf-8")) <= 213 else None
            if qr_m is not None:
                self.assertEqual(_decode_qr_payload(qr_m), url.encode("utf-8"))

    def test_iso_format_and_version_vectors(self) -> None:
        # Known ISO/IEC 18004 Annex C format info vectors
        self.assertEqual(compute_format_bits("M", 0), 0x5412)
        self.assertEqual(compute_format_bits("M", 2), 0x5E7C)
        self.assertEqual(compute_format_bits("M", 4), 0x45F9)
        self.assertEqual(compute_format_bits("L", 0), 0x77C4)
        self.assertEqual(compute_format_bits("L", 7), 0x6976)
        # Known ISO/IEC 18004 Annex D version info vectors
        self.assertEqual(compute_version_bits(7), 0x07C94)
        self.assertEqual(compute_version_bits(8), 0x085BC)
        self.assertEqual(compute_version_bits(9), 0x09A99)
        self.assertEqual(compute_version_bits(10), 0x0A4D3)

    def test_overflow_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            encode_qr("x" * 300, ec_level="L")
        with self.assertRaises(ValueError):
            encode_qr("x" * 220, ec_level="M")

    def test_alignment_pattern_centers_v7_to_v10(self) -> None:
        for ver, expected_len in ((7, 118), (8, 145), (9, 175), (10, 205)):
            qr = encode_qr("B" * expected_len, ec_level="M")
            self.assertEqual(qr.version, ver)
            centers = _ALIGNMENT_CENTERS[ver]
            for cy in centers:
                for cx in centers:
                    if (
                        (cy <= 8 and cx <= 8)
                        or (cy <= 8 and cx >= qr.size - 9)
                        or (cy >= qr.size - 9 and cx <= 8)
                    ):
                        continue
                    self.assertTrue(qr.matrix[cy][cx])
                    self.assertFalse(qr.matrix[cy - 1][cx])
                    self.assertTrue(qr.matrix[cy - 2][cx - 2])

    def test_unicode_and_svg_outputs(self) -> None:
        qr = encode_qr("http://192.168.1.10:8790/?t=token_xyz", ec_level="M")
        uni = render_unicode(qr.matrix, border=2, ansi=False)
        lines = uni.splitlines()
        self.assertGreater(len(lines), 10)
        self.assertTrue(set(uni).issubset({"█", "▀", "▄", " ", "\n"}))

        uni_ansi = render_unicode(qr.matrix, border=2, ansi=True)
        self.assertIn("\x1b[30;47m", uni_ansi)
        self.assertIn("\x1b[0m", uni_ansi)

        svg = render_svg(qr.matrix, border=4, module_size=6)
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertEqual(root.attrib.get("shape-rendering"), "crispEdges")


if __name__ == "__main__":
    unittest.main()
