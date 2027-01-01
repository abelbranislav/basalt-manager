"""Generate a crisp multi-resolution Windows .ico emblem using pure Python stdlib."""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
OUTPUT_PATH = Path(__file__).resolve().parents[1] / "assets" / "basalt_manager.ico"


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def _mix(c1: tuple[float, float, float], c2: tuple[float, float, float], t: float) -> tuple[float, float, float]:
    t = _clamp01(t)
    return (
        c1[0] + (c2[0] - c1[0]) * t,
        c1[1] + (c2[1] - c1[1]) * t,
        c1[2] + (c2[2] - c1[2]) * t,
    )


def _blend_over(
    dst: tuple[float, float, float, float],
    src_rgb: tuple[float, float, float],
    src_a: float,
) -> tuple[float, float, float, float]:
    sa = _clamp01(src_a)
    da = dst[3]
    oa = sa + da * (1.0 - sa)
    if oa <= 1e-6:
        return (0.0, 0.0, 0.0, 0.0)
    or_ = (src_rgb[0] * sa + dst[0] * da * (1.0 - sa)) / oa
    og_ = (src_rgb[1] * sa + dst[1] * da * (1.0 - sa)) / oa
    ob_ = (src_rgb[2] * sa + dst[2] * da * (1.0 - sa)) / oa
    return (or_, og_, ob_, oa)


def _sdf_round_rect(x: float, y: float, half: float, radius: float) -> float:
    qx = abs(x) - (half - radius)
    qy = abs(y) - (half - radius)
    ox = max(qx, 0.0)
    oy = max(qy, 0.0)
    return math.hypot(ox, oy) + min(max(qx, qy), 0.0) - radius


def _point_in_triangle(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
    cx: float,
    cy: float,
) -> bool:
    d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by)
    d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy)
    d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay)
    has_neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
    has_pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
    return not (has_neg and has_pos)


def _dist_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    len2 = vx * vx + vy * vy
    if len2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = _clamp01((wx * vx + wy * vy) / len2)
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _hex_vertices(radius: float, cy: float = 0.0) -> list[tuple[float, float]]:
    # Pointy-top hexagon (basalt column silhouette)
    return [
        (radius * math.cos(math.radians(60 * i - 90)), cy + radius * math.sin(math.radians(60 * i - 90)))
        for i in range(6)
    ]


# Palette matching Basalt Manager UI
BG_TOP = (0.059, 0.090, 0.165)     # #0f172a
BG_BOT = (0.118, 0.161, 0.231)     # #1e293b
BORDER_COL = (0.220, 0.741, 0.973) # #38bdf8
CYAN_HI = (0.490, 0.855, 1.000)    # bright cyan highlight
CYAN = (0.220, 0.741, 0.973)       # #38bdf8
SKY = (0.055, 0.647, 0.914)        # #0ea5e9
INDIGO = (0.388, 0.400, 0.945)     # #6366f1
INDIGO_DK = (0.263, 0.220, 0.792)  # #4338ca
SLATE_DK = (0.150, 0.200, 0.340)   # deep crystal base
CORE_HI = (0.878, 0.961, 1.000)    # subtle inner specular

OUTER_HEX = _hex_vertices(0.66)
INNER_HEX = _hex_vertices(0.32)
CENTER = (0.0, 0.0)

# 6 outer facets around the crystal center
FACET_COLORS = (
    CYAN_HI,    # upper-right
    CYAN,       # right
    INDIGO,     # bottom-right
    INDIGO_DK,  # bottom-left
    SKY,        # left
    (0.310, 0.680, 0.980),  # upper-left
)

INNER_COLORS = (
    CORE_HI,
    CYAN_HI,
    (0.490, 0.560, 0.980),
    INDIGO,
    CYAN,
    (0.680, 0.900, 1.000),
)


def _sample_pixel(nx: float, ny: float, aa: float) -> tuple[float, float, float, float]:
    """Sample normalized coordinates in [-1, 1] x [-1, 1]."""
    out = (0.0, 0.0, 0.0, 0.0)

    # Rounded dark-slate badge background
    d_bg = _sdf_round_rect(nx, ny, half=0.90, radius=0.22)
    a_bg = _clamp01(0.5 - d_bg / aa)
    if a_bg > 0.0:
        bg_grad = _mix(BG_TOP, BG_BOT, (ny + 0.90) / 1.80)
        # Subtle radial cyan/indigo ambient glow behind crystal
        rad = math.hypot(nx, ny + 0.05)
        glow = max(0.0, 1.0 - rad / 0.95) ** 2.2
        bg_rgb = _mix(bg_grad, _mix(CYAN, INDIGO, (nx + 1.0) * 0.5), glow * 0.28)
        out = _blend_over(out, bg_rgb, a_bg)

        # Crisp subtle rim stroke
        rim_d = abs(d_bg + 0.025) - 0.018
        a_rim = _clamp01(0.5 - rim_d / aa) * a_bg
        if a_rim > 0.0:
            rim_rgb = _mix(BORDER_COL, INDIGO, (ny + 0.9) / 1.8)
            out = _blend_over(out, rim_rgb, a_rim * 0.65)

    # Faceted basalt crystal hexagon
    for i in range(6):
        v0 = OUTER_HEX[i]
        v1 = OUTER_HEX[(i + 1) % 6]
        if _point_in_triangle(nx, ny, CENTER[0], CENTER[1], v0[0], v0[1], v1[0], v1[1]):
            # Depth shading slightly darker toward outer rim
            dist_c = math.hypot(nx, ny) / 0.66
            col = _mix(FACET_COLORS[i], SLATE_DK, dist_c * 0.22)
            out = _blend_over(out, col, 1.0)
            break

    # Inner elevated crystal crown (creates crisp 3D isometric basalt column feel)
    for i in range(6):
        v0 = INNER_HEX[i]
        v1 = INNER_HEX[(i + 1) % 6]
        if _point_in_triangle(nx, ny, CENTER[0], CENTER[1], v0[0], v0[1], v1[0], v1[1]):
            out = _blend_over(out, INNER_COLORS[i], 0.92)
            break

    # Subtle edge highlight lines along inner crown & spoke seams
    min_edge = 999.0
    for i in range(6):
        a = OUTER_HEX[i]
        b = OUTER_HEX[(i + 1) % 6]
        min_edge = min(min_edge, _dist_to_segment(nx, ny, a[0], a[1], b[0], b[1]))
        ia = INNER_HEX[i]
        ib = INNER_HEX[(i + 1) % 6]
        min_edge = min(min_edge, _dist_to_segment(nx, ny, ia[0], ia[1], ib[0], ib[1]))
    if min_edge < 0.016 + aa:
        line_a = _clamp01(0.5 - (min_edge - 0.010) / aa)
        out = _blend_over(out, CORE_HI, line_a * 0.45)

    return out


def render_png(size: int) -> bytes:
    """Render an RGBA PNG image of the emblem at size x size pixels."""
    sub = 2 if size >= 48 else 3
    aa = 1.6 / size
    raw = bytearray()
    inv_size = 2.0 / size

    for py in range(size):
        raw.append(0)  # PNG filter type 0 (None)
        for px in range(size):
            r = g = b = a = 0.0
            for sy in range(sub):
                ny = (py + (sy + 0.5) / sub) * inv_size - 1.0
                for sx in range(sub):
                    nx = (px + (sx + 0.5) / sub) * inv_size - 1.0
                    sr, sg, sb, sa = _sample_pixel(nx, ny, aa)
                    r += sr * sa
                    g += sg * sa
                    b += sb * sa
                    a += sa
            n = float(sub * sub)
            a /= n
            if a > 1e-6:
                r = r / (n * a)
                g = g / (n * a)
                b = b / (n * a)
            else:
                r = g = b = 0.0
            raw.extend((
                int(round(_clamp01(r) * 255)),
                int(round(_clamp01(g) * 255)),
                int(round(_clamp01(b) * 255)),
                int(round(_clamp01(a) * 255)),
            ))

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    idat = zlib.compress(bytes(raw), level=9)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def build_ico(sizes: tuple[int, ...] = ICON_SIZES) -> bytes:
    """Pack PNG-encoded icon frames into a valid Windows multi-resolution .ico file."""
    images = [(sz, render_png(sz)) for sz in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))  # reserved=0, type=1 (ICO), count
    entries = bytearray()
    payload = bytearray()
    offset = 6 + 16 * len(images)

    for sz, png in images:
        w = 0 if sz >= 256 else sz
        h = 0 if sz >= 256 else sz
        entries.extend(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(png), offset))
        payload.extend(png)
        offset += len(png)

    return header + bytes(entries) + bytes(payload)


def main() -> None:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    ico_bytes = build_ico()
    OUTPUT_PATH.write_bytes(ico_bytes)
    print(f"Generated {OUTPUT_PATH} ({len(ico_bytes):,} bytes, {len(ICON_SIZES)} sizes: {ICON_SIZES})")


if __name__ == "__main__":
    main()
