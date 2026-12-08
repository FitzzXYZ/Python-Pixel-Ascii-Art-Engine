"""art_engine.py — High-detail Dot-Matrix, Directional Edge ASCII, Pixel & Hybrid shaders + Cinematic FX."""

import math
import os
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

from media_io import MP4Writer

TWO_PI = 2.0 * math.pi

MODES = ("dot", "ascii", "pixel", "hybrid")
FX_PRESETS = ("cinematic", "sakura", "sunset", "rain", "neon", "retro", "none")
PALETTES = ("original", "gameboy", "phosphor", "amber", "noir", "cyber")

ASCII_RAMPS = {
    "fine": " .'`^\",:;Il!i><~+_-?][}{1)(|/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$",
    "classic": " .:-=+*#%@",
    "blocks": " ░▒▓█",
}
_EDGE_CHARS = ("|", "-", "/", "\\")

_BAYER4 = (np.array([
    [0, 8, 2, 10],
    [12, 4, 14, 6],
    [3, 11, 1, 9],
    [15, 7, 13, 5],
], dtype=np.int16) - 8)

_DOT_TILE_CACHE = {}
_GLYPH_ATLAS_CACHE = {}
_FX_GRID_CACHE = {}


def _build_palette_lut(stops: list[tuple[int, int, int]]) -> np.ndarray:
    """Build smooth 256x3 uint8 RGB lookup table from anchor color stops."""
    n = len(stops)
    t = np.linspace(0.0, n - 1.0, 256, dtype=np.float32)
    i0 = np.floor(t).astype(np.int32)
    i1 = np.minimum(i0 + 1, n - 1)
    f = (t - i0)[:, None]
    arr = np.array(stops, dtype=np.float32)
    return np.clip(np.round(arr[i0] * (1.0 - f) + arr[i1] * f), 0, 255).astype(np.uint8)


_PALETTE_LUTS = {
    "gameboy": _build_palette_lut([(15, 56, 15), (48, 98, 48), (139, 172, 15), (155, 188, 15)]),
    "phosphor": _build_palette_lut([(6, 18, 10), (14, 92, 44), (48, 212, 104), (192, 255, 212)]),
    "amber": _build_palette_lut([(20, 10, 4), (118, 52, 10), (228, 142, 24), (255, 232, 148)]),
    "noir": _build_palette_lut([(10, 12, 16), (72, 76, 86), (178, 182, 190), (248, 250, 255)]),
    "cyber": _build_palette_lut([(12, 10, 36), (108, 24, 124), (242, 68, 168), (112, 244, 255)]),
}


def apply_palette(grid_u8: np.ndarray, palette: str = "original") -> np.ndarray:
    """Map RGB grid into a retro hardware / cinematic color palette."""
    if palette == "original" or palette not in _PALETTE_LUTS:
        return grid_u8
    lum = (grid_u8[:, :, 0].astype(np.uint32) * 77 + grid_u8[:, :, 1].astype(np.uint32) * 150 + grid_u8[:, :, 2].astype(np.uint32) * 29) >> 8
    mapped = _PALETTE_LUTS[palette][lum]
    if palette == "cyber":
        # Preserve 20% original hue hints so neon duotone stays rich and readable.
        return np.clip((mapped.astype(np.uint16) * 204 + grid_u8.astype(np.uint16) * 52) >> 8, 0, 255).astype(np.uint8)
    return mapped


def _fast_blur(arr: np.ndarray) -> np.ndarray:
    """Fast 2x-downsampled separable box blur for real-time optical bloom."""
    h, w = arr.shape[:2]
    small = arr[::2, ::2]
    r, k = 3, 7
    p = np.pad(small, ((0, 0), (r, r), (0, 0)), mode="edge")
    cs = np.cumsum(p, axis=1, dtype=np.float32)
    bh = cs[:, k - 1 :].copy()
    bh[:, 1:] -= cs[:, :-k]
    bh *= 1.0 / k
    p2 = np.pad(bh, ((r, r), (0, 0), (0, 0)), mode="edge")
    cs2 = np.cumsum(p2, axis=0, dtype=np.float32)
    bv = cs2[k - 1 :].copy()
    bv[1:, :] -= cs2[:-k]
    bv *= 1.0 / k
    return np.repeat(np.repeat(bv, 2, axis=0), 2, axis=1)[:h, :w]


def _enhance_detail(img_f: np.ndarray, amount: float = 0.34) -> np.ndarray:
    """Subtle 3x3 unsharp mask restores crisp edge definition lost during grid downsampling."""
    p = np.pad(img_f, ((1, 1), (1, 1), (0, 0)), mode="edge")
    avg = (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:] + img_f * 2.0) * (1.0 / 6.0)
    return np.clip(img_f + (img_f - avg) * amount, 0.0, 255.0)


def _get_fx_grid(h: int, w: int):
    g = _FX_GRID_CACHE.get((h, w))
    if g is not None:
        return g
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    xn = (xx - w * 0.5) / max(w * 0.5, 1.0)
    yn = (yy - h * 0.5) / max(h * 0.5, 1.0)
    vignette = np.clip(1.0 - 0.14 * (xn * xn + yn * yn), 0.78, 1.0)[..., None].astype(np.float32)

    depth = np.clip(0.35 + 0.65 * (yy / max(h - 1.0, 1.0)), 0.35, 1.0).astype(np.float32)
    sx, sy = w * 0.52, h * 0.24
    ang = np.arctan2(yy - sy, xx - sx).astype(np.float32)
    dist = np.hypot(xx - sx, yy - sy).astype(np.float32)
    hor_glow = np.exp(-(((xx - w * 0.5) / (w * 0.52)) ** 2 + ((yy - h * 0.45) / (h * 0.30)) ** 2))[..., None].astype(np.float32)

    rng = np.random.default_rng(2026)
    n_motes = 48
    motes = np.column_stack([
        rng.uniform(0, w, n_motes),
        rng.uniform(0, h, n_motes),
        rng.choice(np.array([1.0, 2.0], np.float32), n_motes),
        rng.choice(np.array([1.0, 2.0], np.float32), n_motes),
        rng.uniform(0.0, TWO_PI, n_motes),
        rng.uniform(0.75, 1.45, n_motes),
        rng.integers(5, 13, n_motes).astype(np.float32),
    ]).astype(np.float32)

    bokeh = np.column_stack([
        rng.uniform(0, w, 6),
        rng.uniform(0, h, 6),
        rng.choice(np.array([1.0, 2.0], np.float32), 6),
        rng.choice(np.array([1.0, 2.0], np.float32), 6),
        rng.uniform(0.0, TWO_PI, 6),
        rng.uniform(max(1.8, w * 0.012), max(3.0, w * 0.022), 6),
    ]).astype(np.float32)

    n_rain = 92
    rain = np.column_stack([
        rng.uniform(0, w, n_rain),
        rng.uniform(0, h, n_rain),
        rng.choice(np.array([4.0, 6.0, 8.0], np.float32), n_rain),
        rng.uniform(3.0, 7.5, n_rain),
        rng.uniform(0.28, 0.72, n_rain),
    ]).astype(np.float32)

    grain_seed = rng.normal(0.0, 5.5, (h, w)).astype(np.float32)

    flare = np.zeros((h, w), dtype=np.float32)
    for fx_r, fy_r, rad_r, wt in ((0.44, 0.52, 0.036, 0.48), (0.35, 0.65, 0.055, 0.36), (0.28, 0.74, 0.024, 0.44)):
        d_f = np.hypot(xx - w * fx_r, yy - h * fy_r)
        flare += np.exp(-((d_f / max(2.0, w * rad_r)) ** 2)) * wt
    flare_rgb = flare[..., None] * np.array([34.0, 22.0, 12.0], dtype=np.float32)

    g = {
        "xx": xx, "yy": yy, "depth": depth, "vignette": vignette,
        "ang": ang, "dist": dist, "hor_glow": hor_glow,
        "motes": motes, "bokeh": bokeh, "rain": rain,
        "grain": grain_seed, "flare_rgb": flare_rgb,
    }
    if len(_FX_GRID_CACHE) > 8:
        _FX_GRID_CACHE.clear()
    _FX_GRID_CACHE[(h, w)] = g
    return g


def _sample_bilinear(img: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    sx = np.clip(sx, 0.0, w - 1.001)
    sy = np.clip(sy, 0.0, h - 1.001)
    x0, y0 = np.floor(sx).astype(np.int32), np.floor(sy).astype(np.int32)
    x1, y1 = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1)
    fx, fy = (sx - x0)[..., None], (sy - y0)[..., None]
    return (
        (img[y0, x0] * (1.0 - fx) + img[y0, x1] * fx) * (1.0 - fy)
        + (img[y1, x0] * (1.0 - fx) + img[y1, x1] * fx) * fy
    )


def _draw_particles(img: np.ndarray, g: dict, t: float, loop_sec: float, color_rgb: np.ndarray,
                    dir_x: float = 1.0, dir_y: float = 1.0, strength: float = 1.0,
                    add_bokeh: bool = True, additive: bool = True):
    """Exact loop-periodic drifting particles + soft foreground bokeh orbs."""
    h, w = img.shape[:2]
    om = TWO_PI / loop_sec
    p = g["motes"]
    vx = p[:, 2] * ((w + 10.0) / loop_sec) * dir_x
    vy = p[:, 3] * ((h + 10.0) / loop_sec) * dir_y
    px = (p[:, 0] + t * vx + np.sin(t * (3.0 * om) + p[:, 4]) * (w * 0.022)) % (w + 10.0) - 5.0
    py = (p[:, 1] + t * vy + np.cos(t * (2.0 * om) + p[:, 4]) * (h * 0.012)) % (h + 10.0) - 5.0
    twinkle = 0.25 + 0.75 * (0.5 + 0.5 * np.sin(t * (p[:, 6] * om) + p[:, 4]))
    cols = color_rgb[None, :] * (0.88 + 0.12 * twinkle)[:, None]

    ix0, iy0 = np.floor(px).astype(np.int32), np.floor(py).astype(np.int32)
    fx, fy = px - ix0, py - iy0
    for dy_o, wy in ((0, 1.0 - fy), (1, fy)):
        for dx_o, wx in ((0, 1.0 - fx), (1, fx)):
            xx, yy = ix0 + dx_o, iy0 + dy_o
            v = (xx >= 0) & (xx < w) & (yy >= 0) & (yy < h)
            alpha = np.clip(wx[v] * wy[v] * p[v, 5] * twinkle[v] * 0.78 * strength, 0.0, 0.88)[:, None]
            if additive:
                img[yy[v], xx[v]] += cols[v] * (alpha * 0.65)
            else:
                img[yy[v], xx[v]] = img[yy[v], xx[v]] * (1.0 - alpha) + cols[v] * alpha

    if add_bokeh:
        bp = g["bokeh"]
        bpx = (bp[:, 0] + t * bp[:, 2] * ((w + 28.0) / loop_sec) * dir_x + np.sin(t * (2.0 * om) + bp[:, 4]) * 6.0) % (w + 28.0) - 14.0
        bpy = (bp[:, 1] + t * bp[:, 3] * ((h + 28.0) / loop_sec) * dir_y) % (h + 28.0) - 14.0
        for i in range(len(bp)):
            cx, cy = float(bpx[i]), float(bpy[i])
            r = float(bp[i, 5]) * (0.65 + 0.35 * abs(math.cos(t * (4.0 * om) + float(bp[i, 4]))))
            pad = int(math.ceil(r + 1.5))
            x0, x1 = max(0, int(cx) - pad), min(w, int(cx) + pad + 1)
            y0, y1 = max(0, int(cy) - pad), min(h, int(cy) + pad + 1)
            if x0 < x1 and y0 < y1:
                d = np.hypot(g["xx"][y0:y1, x0:x1] - cx, g["yy"][y0:y1, x0:x1] - cy)
                a = np.clip((r + 0.9 - d) / 1.9, 0.0, 1.0)[..., None] * (0.24 * strength)
                if additive:
                    img[y0:y1, x0:x1] += color_rgb * (a * 0.55)
                else:
                    img[y0:y1, x0:x1] = img[y0:y1, x0:x1] * (1.0 - a) + color_rgb * a


def _draw_rain(img: np.ndarray, g: dict, t: float, loop_sec: float, energy: float = 0.0, strength: float = 1.0):
    """Exact loop-periodic diagonal rain streaks with soft wet-ground reflection."""
    h, w = img.shape[:2]
    rn = g["rain"]
    cyc_y = rn[:, 2]
    rx = (rn[:, 0] - t * ((w + 16.0) / loop_sec)) % (w + 16.0) - 8.0
    ry = (rn[:, 1] + t * cyc_y * ((h + 16.0) / loop_sec)) % (h + 16.0) - 8.0
    r_col = np.array([182.0, 224.0, 255.0], np.float32) * (1.0 + 0.18 * energy)

    for step in range(5):
        frac = step / 4.0
        sx = np.round(rx + frac * (rn[:, 3] * 0.24)).astype(np.int32)
        sy = np.round(ry - frac * rn[:, 3]).astype(np.int32)
        v = (sx >= 0) & (sx < w) & (sy >= 0) & (sy < h)
        a = (rn[v, 4] * (1.0 - 0.55 * frac) * (0.62 + 0.28 * energy) * strength)[:, None]
        img[sy[v], sx[v]] += r_col * a

    y_wet = int(h * 0.74)
    if y_wet < h - 2:
        om = TWO_PI / loop_sec
        yy_w, xx_w = g["yy"][y_wet:], g["xx"][y_wet:]
        rip = np.sin(yy_w * 1.4 - t * (10.0 * om) + np.sin(xx_w * 0.15 + t * (3.0 * om)))
        fade = np.clip((yy_w - y_wet) / max(h - y_wet, 1.0), 0.0, 1.0)
        img[y_wet:] += (rip * fade * strength)[..., None] * np.array([7.0, 12.0, 16.0], np.float32)


def resize_grid(frame_rgb: np.ndarray, cols: int, char_aspect: float = 1.0) -> np.ndarray:
    """Resize RGB frame to target art grid preserving visual aspect ratio (area-filtered)."""
    h, w = frame_rgb.shape[:2]
    dst_w = max(24, int(cols))
    dst_h = max(16, int(round((h / max(w, 1)) * dst_w / max(char_aspect, 0.25))))
    if (w, h) == (dst_w, dst_h):
        return frame_rgb
    im = Image.fromarray(frame_rgb, "RGB").resize((dst_w, dst_h), Image.Resampling.LANCZOS)
    return np.asarray(im, dtype=np.uint8)


def apply_cinematic(frame_u8: np.ndarray, t: float, fx: str = "cinematic",
                    loop_sec: float = 10.0, is_still: bool = False,
                    energy: float = 0.0, sharpen: float = 0.34,
                    fx_strength: float = 1.0, bloom: float = 1.0) -> np.ndarray:
    """Apply crisp edge detail + smooth zero-seam cinematic animation & lighting to any frame."""
    base = frame_u8.astype(np.float32)
    if sharpen > 0.01:
        base = _enhance_detail(base, amount=sharpen)
    st = float(np.clip(fx_strength, 0.0, 1.5))
    bl = float(np.clip(bloom, 0.0, 2.0))
    if fx == "none" or st <= 0.01:
        return np.clip(base, 0.0, 255.0).astype(np.uint8)

    img = base.copy()
    h, w = img.shape[:2]
    g = _get_fx_grid(h, w)
    om = TWO_PI / max(loop_sec, 1.0)
    phase = math.sin(t * om)
    breath = 0.5 - 0.5 * math.cos(t * om)
    pulse = float(np.clip(energy, 0.0, 1.0))

    if is_still:
        s_mot = min(1.3, st)
        zoom = 1.0 + 0.024 * breath * s_mot
        pan_x = math.sin(t * om) * (w * 0.013 * s_mot) * g["depth"]
        pan_y = math.cos(t * om) * (h * 0.008 * s_mot) * g["depth"]
        sway_w = np.clip(1.0 - g["yy"] / max(h * 0.65, 1.0), 0.0, 1.0)
        sway_x = (0.52 * np.sin(t * (2.0 * om) + g["yy"] * 0.06) + 0.24 * np.cos(t * (3.0 * om) + g["xx"] * 0.05)) * sway_w * s_mot
        sway_y = 0.22 * np.cos(t * (2.0 * om) + g["xx"] * 0.05) * sway_w * s_mot
        sx = (g["xx"] - w * 0.5) / zoom + w * 0.5 + pan_x - sway_x
        sy = (g["yy"] - h * 0.5) / zoom + h * 0.5 + pan_y - sway_y
        img = _sample_bilinear(img, sx, sy)

    if fx == "cinematic":
        shafts = 0.5 + 0.30 * np.sin(g["ang"] * 8.0 + t * om) + 0.20 * np.sin(g["ang"] * 15.0 - t * om + 1.2)
        atten = np.exp(-g["dist"] / max(w * 0.65, 1.0)) * np.clip((g["yy"] - h * 0.10) / max(h * 0.35, 1.0), 0.0, 1.0)
        beams = (np.clip(shafts - 0.45, 0.0, 0.55) * atten * (0.45 + 0.55 * breath + 0.30 * pulse) * st)[..., None]
        img += beams * np.array([28.0, 22.0, 14.0], np.float32)

        img = (img - 128.0) * (1.0 + 0.06 * st) + 128.0
        img += g["hor_glow"] * (np.array([10.0, 6.0, -3.0], np.float32) * (0.4 + 0.6 * breath) * st)
        _draw_particles(img, g, t, loop_sec, np.array([255.0, 240.0, 210.0], np.float32),
                        dir_x=1.0, dir_y=-1.0, strength=(0.68 + 0.25 * pulse) * st)
        if bl > 0.01:
            img += _fast_blur(np.maximum(0.0, img - 196.0)) * ((0.34 + 0.14 * breath + 0.18 * pulse) * bl * st)
        img *= 1.0 - (1.0 - g["vignette"]) * min(1.0, st)

    elif fx == "sakura":
        warm = np.array([1.0 + 0.07 * breath * st, 1.0 - 0.02 * breath * st, 1.0 - 0.08 * breath * st], np.float32)
        img = img * warm + g["hor_glow"] * (np.array([22.0, 10.0, 4.0], np.float32) * breath * st)
        p_col = np.array([255.0, 214.0, 230.0], np.float32) * (1.0 - 0.35 * breath) + np.array([255.0, 200.0, 182.0], np.float32) * (0.35 * breath)
        _draw_particles(img, g, t, loop_sec, p_col, dir_x=1.0, dir_y=1.0, strength=1.05 * st, add_bokeh=True, additive=False)
        if bl > 0.01:
            img += _fast_blur(np.maximum(0.0, img - 200.0)) * ((0.32 + 0.18 * breath + 0.16 * pulse) * bl * st)
        img *= 1.0 - (1.0 - g["vignette"]) * min(1.0, st)

    elif fx == "sunset":
        grade = np.array([1.0 + 0.14 * breath * st, 1.0 - 0.03 * breath * st, 1.0 - 0.22 * breath * st], np.float32)
        img = img * grade + g["hor_glow"] * (np.array([34.0, 15.0, -10.0], np.float32) * breath * st)
        shafts = 0.5 + 0.32 * np.sin(g["ang"] * 10.0 + t * om) + 0.18 * np.sin(g["ang"] * 18.0 - t * om + 0.9)
        atten = np.exp(-g["dist"] / max(w * 0.62, 1.0)) * np.clip((g["yy"] - h * 0.18) / max(h * 0.30, 1.0), 0.0, 1.0)
        img += (np.clip(shafts - 0.42, 0.0, 0.58) * atten * (0.35 + 0.65 * breath + 0.25 * pulse) * st)[..., None] * np.array([42.0, 26.0, 8.0], np.float32)
        if breath > 0.35:
            img += g["flare_rgb"] * (((breath - 0.35) / 0.65) * st)
        _draw_particles(img, g, t, loop_sec, np.array([255.0, 224.0, 148.0], np.float32),
                        dir_x=-1.0, dir_y=-1.0, strength=(0.85 + 0.20 * pulse) * st)
        if bl > 0.01:
            img += _fast_blur(np.maximum(0.0, img - 190.0)) * ((0.38 + 0.22 * breath + 0.18 * pulse) * bl * st)
        img *= 1.0 - (1.0 - g["vignette"]) * min(1.0, st)

    elif fx == "rain":
        cool = np.array([1.0 - 0.14 * st, 1.0 - 0.05 * st, 1.0 + 0.10 * st], np.float32)
        img = (img - 120.0) * (1.0 + 0.07 * st) + 120.0
        img *= cool
        flash = ((max(0.0, math.sin(t * (2.0 * om) + 0.6)) ** 14) * 26.0 + pulse * 12.0) * st
        if flash > 0.5:
            img += np.array([0.75, 0.88, 1.0], np.float32) * flash
        _draw_rain(img, g, t, loop_sec, energy=pulse, strength=st)
        if bl > 0.01:
            img += _fast_blur(np.maximum(0.0, img - 186.0)) * ((0.36 + 0.16 * pulse) * bl * st)
        img *= 1.0 - (1.0 - g["vignette"]) * min(1.0, st)

    elif fx == "neon":
        shift = 1 if (abs(phase) > 0.55 or pulse > 0.65) else 0
        if shift:
            r_ch = np.roll(img[:, :, 0], shift, axis=1)
            b_ch = np.roll(img[:, :, 2], -shift, axis=1)
            mix = min(0.55, 0.45 * st)
            img[:, :, 0] = img[:, :, 0] * (1.0 - mix) + r_ch * mix
            img[:, :, 2] = img[:, :, 2] * (1.0 - mix) + b_ch * mix
        scan = 1.0 - 0.035 * st + 0.035 * st * np.sin(g["yy"] * 1.9 - t * (6.0 * om))
        img *= scan[..., None]
        img = (img - 120.0) * (1.0 + 0.12 * st) + 120.0
        img[:, :, 0] *= 1.0 + (0.06 * breath + 0.05 * pulse) * st
        img[:, :, 2] *= 1.0 + (0.08 - 0.04 * breath + 0.04 * pulse) * st
        c_neon = np.array([120.0, 245.0, 255.0], np.float32) * (1.0 - breath) + np.array([255.0, 110.0, 225.0], np.float32) * breath
        _draw_particles(img, g, t, loop_sec, c_neon, dir_x=1.0, dir_y=1.0, strength=(0.95 + 0.25 * pulse) * st)
        if bl > 0.01:
            img += _fast_blur(np.maximum(0.0, img - 182.0)) * ((0.45 + 0.15 * breath + 0.22 * pulse) * bl * st)
        img *= 1.0 - (1.0 - g["vignette"]) * min(1.0, st)

    elif fx == "retro":
        r_ch = np.roll(img[:, :, 0], 1, axis=1)
        b_ch = np.roll(img[:, :, 2], -1, axis=1)
        mix = min(0.35, 0.22 * st)
        img[:, :, 0] = img[:, :, 0] * (1.0 - mix) + r_ch * mix
        img[:, :, 2] = img[:, :, 2] * (1.0 - mix) + b_ch * mix
        band_y = ((t / loop_sec) % 1.0) * h
        band = np.exp(-((g["yy"] - band_y) / max(2.5, h * 0.03)) ** 2)[..., None]
        img += band * np.array([16.0, 14.0, 18.0], np.float32) * st
        img = img * np.array([1.0 + 0.05 * st, 1.0 + 0.01 * st, 1.0 - 0.08 * st], np.float32) + np.array([8.0, 5.0, 2.0], np.float32) * st
        g_shift = int(round(((t % loop_sec) / loop_sec) * h)) % max(1, h)
        img += np.roll(g["grain"], g_shift, axis=0)[..., None] * st
        if bl > 0.01:
            img += _fast_blur(np.maximum(0.0, img - 192.0)) * ((0.42 + 0.14 * pulse) * bl * st)
        img *= 1.0 - (1.0 - g["vignette"]) * min(1.0, st)

    return np.clip(img, 0.0, 255.0).astype(np.uint8)


def _dot_kernel(cell: int) -> np.ndarray:
    if cell >= 5:
        k = np.array([
            [-0.08, +0.20, +0.32, +0.20, -0.34],
            [+0.20, +0.46, +0.58, +0.46, -0.24],
            [+0.32, +0.58, +0.68, +0.58, -0.20],
            [+0.20, +0.46, +0.58, +0.46, -0.24],
            [-0.34, -0.24, -0.20, -0.24, -0.50],
        ], dtype=np.float32)
    elif cell == 4:
        k = np.array([
            [+0.12, +0.40, +0.12, -0.34],
            [+0.40, +0.66, +0.40, -0.26],
            [+0.12, +0.40, +0.12, -0.34],
            [-0.34, -0.26, -0.34, -0.52],
        ], dtype=np.float32)
    else:
        k = np.array([
            [+0.22, +0.46, -0.30],
            [+0.46, +0.18, -0.30],
            [-0.30, -0.30, -0.46],
        ], dtype=np.float32)
    return k - k.mean()


def _get_dot_tiles(h: int, w: int, cell: int):
    key = (h, w, cell)
    tiles = _DOT_TILE_CACHE.get(key)
    if tiles is None:
        k_f = _dot_kernel(cell)
        k_pos = np.clip(np.round(np.maximum(0.0, k_f) * 255.0), 0, 255).astype(np.uint8)
        k_neg = np.clip(np.round(np.maximum(0.0, -k_f) * 255.0), 0, 255).astype(np.uint8)
        pos_tile = Image.fromarray(np.tile(k_pos, (h, w)), "L")
        neg_tile = Image.fromarray(np.tile(k_neg, (h, w)), "L")
        tiles = (pos_tile, neg_tile, (w * cell, h * cell))
        if len(_DOT_TILE_CACHE) > 8:
            _DOT_TILE_CACHE.clear()
        _DOT_TILE_CACHE[key] = tiles
    return tiles


def render_dot_image(grid_u8: np.ndarray, cell: int = 4) -> Image.Image:
    """Fast Pillow C-accelerated luminance-preserving LED dot-matrix render."""
    h, w = grid_u8.shape[:2]
    pos_tile, neg_tile, size = _get_dot_tiles(h, w, cell)
    base = Image.fromarray(grid_u8, "RGB").resize(size, Image.Resampling.NEAREST)
    lum_u8 = ((grid_u8[:, :, 0].astype(np.uint32) * 77 + grid_u8[:, :, 1].astype(np.uint32) * 150 + grid_u8[:, :, 2].astype(np.uint32) * 29) >> 8).astype(np.uint8)
    lum = Image.fromarray(lum_u8, "L").resize(size, Image.Resampling.NEAREST)
    p = ImageChops.multiply(lum, pos_tile)
    n = ImageChops.multiply(lum, neg_tile)
    return ImageChops.subtract(
        ImageChops.add(base, Image.merge("RGB", (p, p, p))),
        Image.merge("RGB", (n, n, n)),
    )


def _load_mono_font(px_size: int):
    for path in (
        r"C:\Windows\Fonts\consolab.ttf",
        r"C:\Windows\Fonts\consola.ttf",
        r"C:\Windows\Fonts\lucon.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/System/Library/Fonts/Menlo.ttc",
    ):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, px_size)
            except OSError:
                pass
    return ImageFont.load_default()


def _raster_glyph(ch: str, ch_w: int, ch_h: int, font) -> np.ndarray:
    tile = Image.new("L", (ch_w, ch_h), 0)
    draw = ImageDraw.Draw(tile)
    bbox = draw.textbbox((0, 0), ch, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    ox = (ch_w - tw) // 2 - bbox[0]
    oy = (ch_h - th) // 2 - bbox[1]
    draw.text((ox, oy), ch, fill=255, font=font)
    arr = np.asarray(tile, dtype=np.uint8)
    mx = int(arr.max())
    if 0 < mx < 255:
        arr = np.clip((arr.astype(np.uint32) * 255) // mx, 0, 255).astype(np.uint8)
    return arr


def _get_glyph_atlas(ramp_name: str, ch_w: int, ch_h: int):
    key = (ramp_name, ch_w, ch_h)
    atlas = _GLYPH_ATLAS_CACHE.get(key)
    if atlas is not None:
        return atlas
    ramp = ASCII_RAMPS.get(ramp_name, ASCII_RAMPS["fine"])
    font = _load_mono_font(max(8, int(round(ch_h * 1.08))))
    raw_masks = np.stack([_raster_glyph(ch, ch_w, ch_h, font) for ch in ramp], axis=0)
    density = raw_masks.mean(axis=(1, 2))
    order = np.argsort(density, kind="stable")
    n_ramp = len(ramp)
    edge_masks = np.stack([_raster_glyph(ch, ch_w, ch_h, font) for ch in _EDGE_CHARS], axis=0)
    # Append 4 directional edge glyphs ('|', '-', '/', '\\') right after luminance ramp.
    masks = np.ascontiguousarray(np.concatenate([raw_masks[order], edge_masks], axis=0))
    sorted_ramp = "".join(ramp[i] for i in order)
    gamma_lut = np.clip(np.round(((np.arange(256, dtype=np.float32) / 255.0) ** 0.80) * (n_ramp - 1)), 0, n_ramp - 1).astype(np.int32)
    atlas = (masks, sorted_ramp, gamma_lut, n_ramp)
    if len(_GLYPH_ATLAS_CACHE) > 10:
        _GLYPH_ATLAS_CACHE.clear()
    _GLYPH_ATLAS_CACHE[key] = atlas
    return atlas


def _sobel_edge_indices(lum_u8: np.ndarray, edge_offset: int, thresh: float = 115.0) -> tuple[np.ndarray, np.ndarray]:
    """3x3 Sobel gradient returning (edge_mask, glyph_index_array) mapping edges to |, -, /, \\."""
    p = np.pad(lum_u8.astype(np.float32), 1, mode="edge")
    gx = (p[:-2, 2:] + 2.0 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2.0 * p[1:-1, :-2] + p[2:, :-2])
    gy = (p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2.0 * p[:-2, 1:-1] + p[:-2, 2:])
    mag = np.hypot(gx, gy)
    mask = mag > thresh
    # Gradient angle is perpendicular to edge tangent: 0deg->'|', 90deg->'-', 45deg->'/', 135deg->'\\'.
    ang = (np.degrees(np.arctan2(gy, gx)) + 180.0) % 180.0
    edge_id = np.empty(lum_u8.shape, dtype=np.int32)
    edge_id[:] = edge_offset  # '|'
    edge_id[(ang >= 67.5) & (ang < 112.5)] = edge_offset + 1  # '-'
    edge_id[(ang >= 22.5) & (ang < 67.5)] = edge_offset + 2   # '/'
    edge_id[(ang >= 112.5) & (ang < 157.5)] = edge_offset + 3 # '\\'
    return mask, edge_id


def render_ascii_image(grid_u8: np.ndarray, ch_w: int = 6, ch_h: int = 10,
                       ramp: str = "fine", bg_tint: float = 0.28, edge_ascii: bool = True) -> Image.Image:
    """Vectorized True-Color ASCII Art renderer with optional Sobel directional edge strokes."""
    masks, _, gamma_lut, n_ramp = _get_glyph_atlas(ramp, ch_w, ch_h)
    h, w = grid_u8.shape[:2]

    lum = ((grid_u8[:, :, 0].astype(np.uint32) * 77 + grid_u8[:, :, 1].astype(np.uint32) * 150 + grid_u8[:, :, 2].astype(np.uint32) * 29) >> 8).astype(np.uint8)
    idx = gamma_lut[lum]
    if edge_ascii and ramp != "blocks":
        e_mask, e_idx = _sobel_edge_indices(lum, edge_offset=n_ramp)
        idx = np.where(e_mask, e_idx, idx)

    g_alpha = masks[idx].astype(np.uint16)
    bg_scale = int(round(bg_tint * 255))
    fg_boost = np.minimum(255, (grid_u8.astype(np.uint32) * 305) >> 8).astype(np.uint16)
    w_eff = (bg_scale + ((255 - bg_scale) * g_alpha) // 255)[..., None]
    out = ((fg_boost[:, :, None, None, :] * w_eff) >> 8).astype(np.uint8)
    out = out.transpose(0, 2, 1, 3, 4).reshape(h * ch_h, w * ch_w, 3)
    return Image.fromarray(out, "RGB")


def render_pixel_image(grid_u8: np.ndarray, cell: int = 4, scanlines: bool = True) -> Image.Image:
    """High-detail crisp Pixel Art with smooth 4x4 Bayer dithering + micro-pixel grid."""
    h, w = grid_u8.shape[:2]
    dith = np.tile(_BAYER4, ((h + 3) // 4, (w + 3) // 4))[:h, :w, None] >> 1
    quant = np.clip(((grid_u8.astype(np.int16) + dith + 4) // 8) * 8, 0, 255).astype(np.uint8)
    out = np.repeat(np.repeat(quant, cell, axis=0), cell, axis=1)
    if scanlines and cell >= 3:
        out[cell - 1 :: cell, :, :] = (out[cell - 1 :: cell, :, :].astype(np.uint16) * 234 >> 8).astype(np.uint8)
        out[:, cell - 1 :: cell, :] = (out[:, cell - 1 :: cell, :].astype(np.uint16) * 244 >> 8).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def render_hybrid_image(grid_u8: np.ndarray, ch_w: int = 6, ch_h: int = 10,
                        ramp: str = "classic", edge_ascii: bool = True) -> Image.Image:
    """Pixel-ASCII Hybrid: photographic true-color cells with crisp luminous directional ASCII relief."""
    masks, _, gamma_lut, n_ramp = _get_glyph_atlas(ramp, ch_w, ch_h)
    h, w = grid_u8.shape[:2]
    lum = ((grid_u8[:, :, 0].astype(np.uint32) * 77 + grid_u8[:, :, 1].astype(np.uint32) * 150 + grid_u8[:, :, 2].astype(np.uint32) * 29) >> 8).astype(np.uint8)
    idx = gamma_lut[lum]
    if edge_ascii and ramp != "blocks":
        e_mask, e_idx = _sobel_edge_indices(lum, edge_offset=n_ramp, thresh=130.0)
        idx = np.where(e_mask, e_idx, idx)

    g_alpha = masks[idx].astype(np.uint32)[..., None]
    base = grid_u8.astype(np.uint32)[:, :, None, None, :]
    out = np.minimum(255, (base * (182 + ((124 * g_alpha) >> 8))) >> 8).astype(np.uint8)
    out = out.transpose(0, 2, 1, 3, 4).reshape(h * ch_h, w * ch_w, 3)
    return Image.fromarray(out, "RGB")


def _apply_letterbox(im: Image.Image) -> Image.Image:
    """Overlay sleek 2.35:1 anamorphic cinema matte bars with subtle 1px silver edge."""
    w, h = im.size
    bar = max(6, int(round(h * 0.105)))
    if bar * 2 >= h - 16:
        return im
    out = im.copy()
    dr = ImageDraw.Draw(out)
    dr.rectangle([0, 0, w - 1, bar - 1], fill=(5, 6, 9))
    dr.rectangle([0, h - bar, w - 1, h - 1], fill=(5, 6, 9))
    dr.line([(0, bar), (w - 1, bar)], fill=(48, 54, 68))
    dr.line([(0, h - bar - 1), (w - 1, h - bar - 1)], fill=(48, 54, 68))
    return out


def _apply_split_compare(orig_rgb: np.ndarray, art_im: Image.Image, split: float) -> Image.Image:
    """Composite Before/After split-screen with glowing divider line."""
    w, h = art_im.size
    cut = max(2, min(w - 2, int(round(w * float(split)))))
    orig_im = Image.fromarray(orig_rgb, "RGB").resize((w, h), Image.Resampling.LANCZOS)
    out = art_im.copy()
    out.paste(orig_im.crop((0, 0, cut, h)), (0, 0))
    dr = ImageDraw.Draw(out)
    dr.line([(cut - 1, 0), (cut - 1, h - 1)], fill=(18, 22, 30))
    dr.line([(cut, 0), (cut, h - 1)], fill=(235, 244, 255))
    dr.line([(cut + 1, 0), (cut + 1, h - 1)], fill=(18, 22, 30))
    cy = h // 2
    dr.ellipse([cut - 7, cy - 7, cut + 7, cy + 7], fill=(22, 28, 40), outline=(235, 244, 255), width=2)
    return out


def frame_to_ascii_text(frame_rgb: np.ndarray, cols: int = 120, ramp: str = "fine", edge_ascii: bool = True) -> str:
    """Convert any RGB frame to aspect-corrected plain-text ASCII art with optional directional edges."""
    grid = resize_grid(frame_rgb, cols=cols, char_aspect=2.0)
    chars = ASCII_RAMPS.get(ramp, ASCII_RAMPS["fine"])
    lum = ((grid[:, :, 0].astype(np.uint32) * 77 + grid[:, :, 1].astype(np.uint32) * 150 + grid[:, :, 2].astype(np.uint32) * 29) >> 8).astype(np.uint8)
    idx = (lum.astype(np.int32) * (len(chars) - 1)) // 255
    all_chars = chars + "".join(_EDGE_CHARS)
    if edge_ascii and ramp != "blocks":
        e_mask, e_idx = _sobel_edge_indices(lum, edge_offset=len(chars))
        idx = np.where(e_mask, e_idx, idx)
    return "\n".join("".join(all_chars[c] for c in row) for row in idx)


def choose_scale(grid_w: int, grid_h: int, mode: str, max_px_w: int = 1120, max_px_h: int = 760):
    """Pick crisp integer cell / glyph dimensions that fit cleanly on screen."""
    if mode in ("ascii", "hybrid"):
        best = (4, 6)
        for ch_w, ch_h in ((4, 6), (5, 8), (6, 10), (7, 12), (8, 13)):
            if grid_w * ch_w <= max_px_w and grid_h * ch_h <= max_px_h:
                best = (ch_w, ch_h)
        return best
    cell = max(2, min(6, max_px_w // max(grid_w, 1), max_px_h // max(grid_h, 1)))
    return (cell, cell)


def render_art_frame(
    frame_rgb: np.ndarray,
    t: float,
    mode: str = "dot",
    cols: int = 160,
    fx: str = "cinematic",
    loop_sec: float = 10.0,
    is_still: bool = False,
    max_px_w: int = 1120,
    max_px_h: int = 760,
    ramp: str = "fine",
    palette: str = "original",
    edge_ascii: bool = True,
    fx_strength: float = 1.0,
    bloom: float = 1.0,
    energy: float = 0.0,
    letterbox: bool = False,
    split: float | None = None,
) -> tuple[Image.Image, tuple[int, int]]:
    """Full pipeline: resize -> cinematic FX -> palette -> Dot/ASCII/Pixel/Hybrid -> split/letterbox."""
    h0, w0 = frame_rgb.shape[:2]
    aspect = h0 / max(w0, 1)
    if mode in ("ascii", "hybrid"):
        max_cols_h = max(32, int((max_px_h / 6.0) * 1.5 / max(aspect, 0.1)))
        eff_cols = min(int(cols), max_cols_h, max_px_w // 4)
        ch_w, ch_h = choose_scale(eff_cols, max(16, int(eff_cols * aspect / 1.5)), mode, max_px_w, max_px_h)
        grid = resize_grid(frame_rgb, cols=eff_cols, char_aspect=ch_h / ch_w)
        ch_w, ch_h = choose_scale(grid.shape[1], grid.shape[0], mode, max_px_w, max_px_h)
        grid = apply_cinematic(grid, t, fx=fx, loop_sec=loop_sec, is_still=is_still,
                               energy=energy, fx_strength=fx_strength, bloom=bloom)
        grid = apply_palette(grid, palette)
        if mode == "ascii":
            im = render_ascii_image(grid, ch_w=ch_w, ch_h=ch_h, ramp=ramp, edge_ascii=edge_ascii)
        else:
            im = render_hybrid_image(grid, ch_w=ch_w, ch_h=ch_h, ramp=ramp if ramp != "fine" else "classic", edge_ascii=edge_ascii)
    else:
        max_cols_h = max(32, int((max_px_h / 2.0) / max(aspect, 0.1)))
        eff_cols = min(int(cols), max_cols_h, max_px_w // 2)
        grid = resize_grid(frame_rgb, cols=eff_cols, char_aspect=1.0)
        cell, _ = choose_scale(grid.shape[1], grid.shape[0], mode, max_px_w, max_px_h)
        grid = apply_cinematic(grid, t, fx=fx, loop_sec=loop_sec, is_still=is_still,
                               energy=energy, fx_strength=fx_strength, bloom=bloom)
        grid = apply_palette(grid, palette)
        im = render_dot_image(grid, cell=cell) if mode == "dot" else render_pixel_image(grid, cell=cell)

    if split is not None and 0.01 < split < 0.99:
        im = _apply_split_compare(frame_rgb, im, split)
    if letterbox:
        im = _apply_letterbox(im)
    return im, (grid.shape[1], grid.shape[0])


def export_animation(
    clip,
    out_path: str,
    mode: str = "dot",
    cols: int = 140,
    fx: str = "cinematic",
    fps: float | None = None,
    seconds: float | None = None,
    max_px: int = 760,
    ramp: str = "fine",
    palette: str = "original",
    edge_ascii: bool = True,
    fx_strength: float = 1.0,
    bloom: float = 1.0,
    letterbox: bool = False,
    progress_cb=None,
) -> tuple[str, int]:
    """Export seamless animation as H.264+AAC .mp4 (streaming), 24-bit .webp, or optimized .gif."""
    ext = os.path.splitext(out_path)[1].lower()
    is_mp4 = ext == ".mp4"
    is_webp = ext == ".webp"
    out_fps = float(fps) if fps else (24.0 if is_mp4 else 18.0)
    dur = float(seconds) if seconds else (6.0 if clip.is_still else (clip.duration if is_mp4 else min(clip.duration, 10.0)))
    n_frames = max(12, int(round(dur * out_fps)))
    loop_sec = dur if clip.is_still else max(clip.duration, 1.0)

    def render_i(i: int) -> Image.Image:
        t = (i / n_frames) * dur
        im, _ = render_art_frame(
            clip.frame_at(t), t, mode=mode, cols=cols, fx=fx,
            loop_sec=loop_sec, is_still=clip.is_still,
            max_px_w=max_px, max_px_h=max_px, ramp=ramp, palette=palette,
            edge_ascii=edge_ascii, fx_strength=fx_strength, bloom=bloom,
            energy=clip.energy_at(t), letterbox=letterbox,
        )
        return im

    if is_mp4:
        first = render_i(0)
        writer = MP4Writer(
            out_path, first.width, first.height, fps=int(round(out_fps)),
            audio_wav=clip.audio_path,
        )
        try:
            writer.write(first)
            if progress_cb:
                progress_cb(1, n_frames)
            for i in range(1, n_frames):
                writer.write(render_i(i))
                if progress_cb:
                    progress_cb(i + 1, n_frames)
        finally:
            writer.close()
        return out_path, n_frames

    pil_frames = []
    for i in range(n_frames):
        im = render_i(i)
        if is_webp:
            pil_frames.append(im)
        else:
            pil_frames.append(im.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE))
        if progress_cb:
            progress_cb(i + 1, n_frames)

    frame_ms = max(20, int(round(1000.0 / out_fps)))
    if is_webp:
        pil_frames[0].save(
            out_path, format="WEBP", save_all=True,
            append_images=pil_frames[1:], duration=frame_ms, loop=0, quality=92, method=4,
        )
    else:
        pil_frames[0].save(
            out_path, save_all=True,
            append_images=pil_frames[1:], duration=frame_ms, loop=0, optimize=True,
        )
    return out_path, len(pil_frames)


export_gif = export_animation
