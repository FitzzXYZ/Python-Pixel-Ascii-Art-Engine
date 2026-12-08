"""art_engine.py — High-detail Dot-Matrix, 2x2 Shape-ASCII, Pixel, Hybrid & 2x4 Braille shaders + Cinematic FX."""

import base64
import html
import io
import math
import os
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

from media_io import MP4Writer

TWO_PI = 2.0 * math.pi

MODES = ("dot", "ascii", "pixel", "hybrid", "braille")
FX_PRESETS = ("cinematic", "sakura", "sunset", "rain", "neon", "retro", "none")
PALETTES = ("original", "gameboy", "phosphor", "amber", "noir", "cyber")

CURATED_PRESETS = {
    "Custom": None,
    "Cinema Dot": dict(mode="dot", fx="cinematic", palette="original", edge_ascii=True, letterbox=True, sharpen=0.42, fx_strength=1.0, bloom=1.0),
    "Sharp Edge ASCII": dict(mode="ascii", fx="cinematic", palette="original", ramp="fine", edge_ascii=True, letterbox=False, sharpen=0.52, fx_strength=0.85, bloom=0.9),
    "HD Braille": dict(mode="braille", fx="cinematic", palette="original", edge_ascii=True, letterbox=False, sharpen=0.56, fx_strength=0.90, bloom=0.85),
    "Cyber Rain Hybrid": dict(mode="hybrid", fx="rain", palette="original", ramp="classic", edge_ascii=True, letterbox=True, sharpen=0.45, fx_strength=1.10, bloom=1.15),
    "GameBoy DMG": dict(mode="pixel", fx="retro", palette="gameboy", letterbox=False, sharpen=0.45, fx_strength=0.75, bloom=0.60),
    "Kodachrome Retro": dict(mode="dot", fx="retro", palette="original", letterbox=True, sharpen=0.38, fx_strength=1.0, bloom=1.05),
}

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
_BRAILLE_ATLAS_CACHE = {}
_FX_GRID_CACHE = {}


class TemporalStabilizer:
    """Motion-adaptive temporal stabilizer to prevent ASCII shimmer without ghosting."""

    def __init__(self, thresh: float = 16.0, smooth: float = 0.72):
        self.thresh = thresh
        self.smooth = smooth
        self._prev: np.ndarray | None = None

    def reset(self):
        self._prev = None

    def apply(self, frame_u8: np.ndarray) -> np.ndarray:
        cur = frame_u8.astype(np.float32)
        if self._prev is None or self._prev.shape != cur.shape:
            self._prev = cur.copy()
            return frame_u8
        diff = np.abs(cur - self._prev).mean(axis=-1)
        alpha = np.clip((diff - 4.0) / max(self.thresh, 1.0), 1.0 - self.smooth, 1.0)[..., None]
        self._prev = self._prev * (1.0 - alpha) + cur * alpha
        return np.clip(self._prev, 0.0, 255.0).astype(np.uint8)


def _build_palette_lut(stops: list[tuple[int, int, int]]) -> np.ndarray:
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

# Filmic HDR highlight roll-off LUT (0..383 -> 0..255): 1:1 up to 195, silky shoulder above 195.
_HDR_X = np.arange(384, dtype=np.float32)
_HDR_U = np.maximum(0.0, _HDR_X - 195.0) / 188.0
_HDR_LUT = np.clip(
    np.where(_HDR_X <= 195.0, _HDR_X, 195.0 + 100.8 * (_HDR_U / (0.68 + _HDR_U))),
    0.0, 255.0,
).astype(np.uint8)


def _tonemap_hdr(img_f: np.ndarray) -> np.ndarray:
    idx = np.clip(np.round(img_f), 0, 383).astype(np.int32)
    return _HDR_LUT[idx]


def apply_palette(grid_u8: np.ndarray, palette: str = "original") -> np.ndarray:
    """Map RGB grid into a retro hardware / cinematic color palette."""
    if palette == "original" or palette not in _PALETTE_LUTS:
        return grid_u8
    lum = (grid_u8[:, :, 0].astype(np.uint32) * 77 + grid_u8[:, :, 1].astype(np.uint32) * 150 + grid_u8[:, :, 2].astype(np.uint32) * 29) >> 8
    mapped = _PALETTE_LUTS[palette][lum]
    if palette == "cyber":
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


def _enhance_detail(img_u8: np.ndarray, amount: float = 0.42) -> np.ndarray:
    """Fast int16 3x3 unsharp clarity pass restores crisp edges lost during grid downsampling."""
    if amount <= 0.01:
        return img_u8
    a_q = int(round(float(amount) * 256.0))
    c = img_u8.astype(np.int16)
    p = np.pad(c, ((1, 1), (1, 1), (0, 0)), mode="edge")
    avg = (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:] + (c << 1)) // 6
    return np.clip(c + (((c - avg) * a_q) >> 8), 0, 255).astype(np.uint8)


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
    if len(_FX_GRID_CACHE) > 12:
        _FX_GRID_CACHE.clear()
    _FX_GRID_CACHE[(h, w)] = g
    return g


def _warp_still_25d(img_u8: np.ndarray, t: float, loop_sec: float, fx_strength: float) -> np.ndarray:
    """2.5D depth parallax + upper breeze sway via Pillow C MESH transform (~9x faster than NumPy)."""
    h, w = img_u8.shape[:2]
    om = TWO_PI / max(loop_sec, 1.0)
    breath = 0.5 - 0.5 * math.cos(t * om)
    s_mot = min(1.3, max(0.0, float(fx_strength)))
    # Subtle 1.8% base zoom keeps 2.5D panning strictly inside image bounds (no black edge border).
    zoom = 1.0 + (0.018 + 0.022 * breath) * s_mot
    nx, ny = 6, 6
    xs = [w * i / nx for i in range(nx + 1)]
    ys = [h * j / ny for j in range(ny + 1)]
    sxs, sys_l = [], []
    for y in ys:
        depth = 0.35 + 0.65 * (y / max(h, 1.0))
        sway_w = max(0.0, 1.0 - y / max(h * 0.65, 1.0))
        pan_x = math.sin(t * om) * (w * 0.012 * s_mot) * depth
        pan_y = math.cos(t * om) * (h * 0.008 * s_mot) * depth
        rx, ry = [], []
        for x in xs:
            sway_x = (0.52 * math.sin(t * (2.0 * om) + y * 0.06) + 0.24 * math.cos(t * (3.0 * om) + x * 0.05)) * sway_w * s_mot
            sway_y = 0.22 * math.cos(t * (2.0 * om) + x * 0.05) * sway_w * s_mot
            rx.append(min(w - 1.0, max(0.0, (x - w * 0.5) / zoom + w * 0.5 + pan_x - sway_x)))
            ry.append(min(h - 1.0, max(0.0, (y - h * 0.5) / zoom + h * 0.5 + pan_y - sway_y)))
        sxs.append(rx)
        sys_l.append(ry)

    mesh = []
    for j in range(ny):
        y0, y1 = int(round(ys[j])), int(round(ys[j + 1]))
        for i in range(nx):
            x0, x1 = int(round(xs[i])), int(round(xs[i + 1]))
            mesh.append((
                (x0, y0, x1, y1),
                (sxs[j][i], sys_l[j][i], sxs[j + 1][i], sys_l[j + 1][i],
                 sxs[j + 1][i + 1], sys_l[j + 1][i + 1], sxs[j][i + 1], sys_l[j][i + 1]),
            ))
    pil = Image.fromarray(img_u8, "RGB").transform((w, h), Image.Transform.MESH, mesh, Image.Resampling.BILINEAR)
    return np.asarray(pil, dtype=np.uint8)


def _draw_particles(img: np.ndarray, g: dict, t: float, loop_sec: float, color_rgb: np.ndarray,
                    dir_x: float = 1.0, dir_y: float = 1.0, strength: float = 1.0,
                    add_bokeh: bool = True, additive: bool = True):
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
    """Resize RGB frame to target art grid preserving visual aspect ratio (Lanczos)."""
    h, w = frame_rgb.shape[:2]
    dst_w = max(24, int(cols))
    dst_h = max(16, int(round((h / max(w, 1)) * dst_w / max(char_aspect, 0.25))))
    if (w, h) == (dst_w, dst_h):
        return frame_rgb
    im = Image.fromarray(frame_rgb, "RGB").resize((dst_w, dst_h), Image.Resampling.LANCZOS)
    return np.asarray(im, dtype=np.uint8)


def _apply_fx_grade(base_f: np.ndarray, t: float, fx: str, loop_sec: float,
                    energy: float, fx_strength: float, bloom: float) -> np.ndarray:
    """Apply atmospheric lighting, particles, vignette & ACES bloom roll-off without warping."""
    st = float(np.clip(fx_strength, 0.0, 1.5))
    bl = float(np.clip(bloom, 0.0, 2.0))
    if fx == "none" or st <= 0.01:
        return np.clip(base_f, 0.0, 255.0).astype(np.uint8)

    img = base_f.copy()
    h, w = img.shape[:2]
    g = _get_fx_grid(h, w)
    om = TWO_PI / max(loop_sec, 1.0)
    phase = math.sin(t * om)
    breath = 0.5 - 0.5 * math.cos(t * om)
    pulse = float(np.clip(energy, 0.0, 1.0))

    if fx == "cinematic":
        shafts = 0.5 + 0.30 * np.sin(g["ang"] * 8.0 + t * om) + 0.20 * np.sin(g["ang"] * 15.0 - t * om + 1.2)
        atten = np.exp(-g["dist"] / max(w * 0.65, 1.0)) * np.clip((g["yy"] - h * 0.10) / max(h * 0.35, 1.0), 0.0, 1.0)
        img += (np.clip(shafts - 0.45, 0.0, 0.55) * atten * (0.45 + 0.55 * breath + 0.30 * pulse) * st)[..., None] * np.array([28.0, 22.0, 14.0], np.float32)
        img = (img - 128.0) * (1.0 + 0.06 * st) + 128.0
        img += g["hor_glow"] * (np.array([10.0, 6.0, -3.0], np.float32) * (0.4 + 0.6 * breath) * st)
        _draw_particles(img, g, t, loop_sec, np.array([255.0, 240.0, 210.0], np.float32),
                        dir_x=1.0, dir_y=-1.0, strength=(0.68 + 0.25 * pulse) * st)
        if bl > 0.01:
            img += _fast_blur(np.maximum(0.0, img - 196.0)) * ((0.34 + 0.14 * breath + 0.18 * pulse) * bl * st)

    elif fx == "sakura":
        warm = np.array([1.0 + 0.07 * breath * st, 1.0 - 0.02 * breath * st, 1.0 - 0.08 * breath * st], np.float32)
        img = img * warm + g["hor_glow"] * (np.array([22.0, 10.0, 4.0], np.float32) * breath * st)
        p_col = np.array([255.0, 214.0, 230.0], np.float32) * (1.0 - 0.35 * breath) + np.array([255.0, 200.0, 182.0], np.float32) * (0.35 * breath)
        _draw_particles(img, g, t, loop_sec, p_col, dir_x=1.0, dir_y=1.0, strength=1.05 * st, add_bokeh=True, additive=False)
        if bl > 0.01:
            img += _fast_blur(np.maximum(0.0, img - 200.0)) * ((0.32 + 0.18 * breath + 0.16 * pulse) * bl * st)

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
    return _tonemap_hdr(img)


def apply_cinematic(frame_u8: np.ndarray, t: float, fx: str = "cinematic",
                    loop_sec: float = 10.0, is_still: bool = False,
                    energy: float = 0.0, sharpen: float = 0.42,
                    fx_strength: float = 1.0, bloom: float = 1.0) -> np.ndarray:
    """Apply crisp clarity + optional 2.5D still motion + zero-seam cinematic lighting."""
    u8 = _enhance_detail(frame_u8, amount=sharpen) if sharpen > 0.01 else frame_u8
    if fx == "none" or fx_strength <= 0.01:
        return u8
    if is_still:
        u8 = _warp_still_25d(u8, t, loop_sec, fx_strength)
    return _apply_fx_grade(u8.astype(np.float32), t, fx=fx, loop_sec=loop_sec, energy=energy, fx_strength=fx_strength, bloom=bloom)


def _apply_cinematic_subcell(frame_rgb: np.ndarray, t: float, grid_w: int, grid_h: int,
                             sub_x: int, sub_y: int, fx: str, loop_sec: float, is_still: bool,
                             energy: float, sharpen: float, fx_strength: float, bloom: float,
                             palette: str) -> tuple[np.ndarray, np.ndarray]:
    """Warp hi-res sub-cell grid cleanly (for crisp 2x2 / 2x4 geometry) & grade at fast (grid_h, grid_w)."""
    hi_w, hi_h = grid_w * sub_x, grid_h * sub_y
    hi_u8 = np.asarray(Image.fromarray(frame_rgb, "RGB").resize((hi_w, hi_h), Image.Resampling.LANCZOS), dtype=np.uint8)
    if sharpen > 0.01:
        hi_u8 = _enhance_detail(hi_u8, amount=sharpen)
    if is_still and fx != "none" and fx_strength > 0.01:
        hi_u8 = _warp_still_25d(hi_u8, t, loop_sec, fx_strength)

    # Pixel-locked integer block mean produces exact low-res cell grid for O(grid) FX speed.
    lo_u8 = (hi_u8.reshape(grid_h, sub_y, grid_w, sub_x, 3).sum(axis=(1, 3), dtype=np.uint32) // (sub_x * sub_y)).astype(np.uint8)
    if fx == "none" or fx_strength <= 0.01:
        return apply_palette(lo_u8, palette), apply_palette(hi_u8, palette)

    lo_f = lo_u8.astype(np.float32)
    fx_lo_u8 = _apply_fx_grade(lo_f, t, fx=fx, loop_sec=loop_sec, energy=energy, fx_strength=fx_strength, bloom=bloom)
    delta_lo = fx_lo_u8.astype(np.int16) - lo_u8.astype(np.int16)
    delta_hi = np.repeat(np.repeat(delta_lo, sub_y, axis=0), sub_x, axis=1)
    hi_fx = _tonemap_hdr(np.maximum(0, hi_u8.astype(np.int16) + delta_hi))
    return apply_palette(fx_lo_u8, palette), apply_palette(hi_fx, palette)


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
    sorted_masks = raw_masks[order]
    n_ramp = len(ramp)
    edge_masks = np.stack([_raster_glyph(ch, ch_w, ch_h, font) for ch in _EDGE_CHARS], axis=0)
    masks = np.ascontiguousarray(np.concatenate([sorted_masks, edge_masks], axis=0))
    sorted_ramp = "".join(ramp[i] for i in order)
    gamma_lut = np.clip(np.round(((np.arange(256, dtype=np.float32) / 255.0) ** 0.80) * (n_ramp - 1)), 0, n_ramp - 1).astype(np.int32)

    # Precompute 2x2 quadrant shape vectors (TL, TR, BL, BR) normalized to [0..1] per ramp glyph.
    hx, hy = max(1, ch_w // 2), max(1, ch_h // 2)
    q4 = np.stack([
        sorted_masks[:, :hy, :hx].mean(axis=(1, 2)),
        sorted_masks[:, :hy, hx:].mean(axis=(1, 2)),
        sorted_masks[:, hy:, :hx].mean(axis=(1, 2)),
        sorted_masks[:, hy:, hx:].mean(axis=(1, 2)),
    ], axis=1).astype(np.float32) / 255.0
    max_cov = max(float(q4.mean(axis=1).max()), 0.25)
    q4 = np.clip(q4 / max_cov, 0.0, 1.0)
    q4_T = np.ascontiguousarray(q4.T)
    q4_half_n2 = (0.5 * np.sum(q4 * q4, axis=1)).astype(np.float32)[None, :]

    atlas = (masks, sorted_ramp, gamma_lut, n_ramp, q4_T, q4_half_n2)
    if len(_GLYPH_ATLAS_CACHE) > 10:
        _GLYPH_ATLAS_CACHE.clear()
    _GLYPH_ATLAS_CACHE[key] = atlas
    return atlas


def _get_braille_atlas(ch_w: int, ch_h: int) -> np.ndarray:
    """Analytic 256-glyph crisp 2x4 micro-dot Braille bitmap bank (zero font-metric glitches)."""
    key = (ch_w, ch_h)
    cached = _BRAILLE_ATLAS_CACHE.get(key)
    if cached is not None:
        return cached
    yy, xx = np.mgrid[0:ch_h, 0:ch_w].astype(np.float32)
    # 8 standard Braille dot bit positions in (dx, dy, bit).
    dot_bits = ((0, 0, 0x01), (0, 1, 0x02), (0, 2, 0x04), (1, 0, 0x08),
                (1, 1, 0x10), (1, 2, 0x20), (0, 3, 0x40), (1, 3, 0x80))
    rad = max(0.55, min(ch_w / 4.2, ch_h / 8.2) * 1.12)
    single = np.zeros((8, ch_h, ch_w), dtype=np.uint8)
    for b_idx, (dx, dy, _) in enumerate(dot_bits):
        cx = (dx + 0.5) * (ch_w / 2.0) - 0.5
        cy = (dy + 0.5) * (ch_h / 4.0) - 0.5
        d = np.hypot(xx - cx, yy - cy)
        single[b_idx] = np.clip((rad + 0.55 - d) * 255.0, 0, 255).astype(np.uint8)

    bank = np.zeros((256, ch_h, ch_w), dtype=np.uint8)
    for code in range(256):
        m = np.zeros((ch_h, ch_w), dtype=np.uint8)
        for b_idx, (_, _, bit) in enumerate(dot_bits):
            if code & bit:
                m = np.maximum(m, single[b_idx])
        bank[code] = m
    if len(_BRAILLE_ATLAS_CACHE) > 8:
        _BRAILLE_ATLAS_CACHE.clear()
    _BRAILLE_ATLAS_CACHE[key] = bank
    return bank


def _sobel_edge_indices(lum_u8: np.ndarray, edge_offset: int, thresh: float = 115.0) -> tuple[np.ndarray, np.ndarray]:
    p = np.pad(lum_u8.astype(np.float32), 1, mode="edge")
    gx = (p[:-2, 2:] + 2.0 * p[1:-1, 2:] + p[2:, 2:]) - (p[:-2, :-2] + 2.0 * p[1:-1, :-2] + p[2:, :-2])
    gy = (p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]) - (p[:-2, :-2] + 2.0 * p[:-2, 1:-1] + p[:-2, 2:])
    mag = np.hypot(gx, gy)
    mask = mag > thresh
    ang = (np.degrees(np.arctan2(gy, gx)) + 180.0) % 180.0
    edge_id = np.empty(lum_u8.shape, dtype=np.int32)
    edge_id[:] = edge_offset
    edge_id[(ang >= 67.5) & (ang < 112.5)] = edge_offset + 1
    edge_id[(ang >= 22.5) & (ang < 67.5)] = edge_offset + 2
    edge_id[(ang >= 112.5) & (ang < 157.5)] = edge_offset + 3
    return mask, edge_id


def render_ascii_image(grid_u8: np.ndarray, ch_w: int = 6, ch_h: int = 10,
                       ramp: str = "fine", edge_ascii: bool = True,
                       sub_hi: np.ndarray | None = None) -> Image.Image:
    """2x2 Shape-Matched Dual-Tone True-Color ASCII Art via C-accelerated Image.composite."""
    masks, _, gamma_lut, n_ramp, q4_T, q4_half_n2 = _get_glyph_atlas(ramp, ch_w, ch_h)
    h, w = grid_u8.shape[:2]

    lum = ((grid_u8[:, :, 0].astype(np.uint32) * 77 + grid_u8[:, :, 1].astype(np.uint32) * 150 + grid_u8[:, :, 2].astype(np.uint32) * 29) >> 8).astype(np.uint8)
    if sub_hi is not None and sub_hi.shape[:2] == (h * 2, w * 2):
        b = sub_hi.reshape(h, 2, w, 2, 3).transpose(0, 2, 1, 3, 4).reshape(h * w, 4, 3)
        l4 = ((b[:, :, 0].astype(np.float32) * 0.299 + b[:, :, 1] * 0.587 + b[:, :, 2] * 0.114) / 255.0) ** 0.86
        score = l4 @ q4_T - q4_half_n2
        idx = np.argmax(score, axis=1).reshape(h, w)
        hi_rgb = b.max(axis=1).reshape(h, w, 3).astype(np.int32)
        lo_rgb = b.min(axis=1).reshape(h, w, 3).astype(np.int32)
        mean_rgb = grid_u8.astype(np.int32)
        fg_rgb = np.clip((mean_rgb * 225 + hi_rgb * 135) >> 8, 0, 255).astype(np.uint8)
        bg_rgb = np.clip((mean_rgb * 116 + lo_rgb * 52) >> 8, 0, 255).astype(np.uint8)
    else:
        idx = gamma_lut[lum]
        mean_rgb = grid_u8.astype(np.int32)
        fg_rgb = np.clip((mean_rgb * 330) >> 8, 0, 255).astype(np.uint8)
        bg_rgb = np.clip((mean_rgb * 168) >> 8, 0, 255).astype(np.uint8)

    if edge_ascii and ramp != "blocks":
        e_mask, e_idx = _sobel_edge_indices(lum, edge_offset=n_ramp)
        idx = np.where(e_mask, e_idx, idx)

    out_size = (w * ch_w, h * ch_h)
    fg_im = Image.fromarray(fg_rgb, "RGB").resize(out_size, Image.Resampling.NEAREST)
    bg_im = Image.fromarray(bg_rgb, "RGB").resize(out_size, Image.Resampling.NEAREST)
    # 1-channel uint8 mask avoids 5D int32 allocations; C composite runs ~5x faster!
    mask_im = Image.fromarray(masks[idx].transpose(0, 2, 1, 3).reshape(h * ch_h, w * ch_w), "L")
    return Image.composite(fg_im, bg_im, mask_im)


def render_braille_image(sub_2x4_u8: np.ndarray, ch_w: int = 5, ch_h: int = 8) -> Image.Image:
    """Ultra-sharp 2x4 Sub-Pixel True-Color Braille Art via C-accelerated Image.composite."""
    sh, sw = sub_2x4_u8.shape[:2]
    h, w = sh // 4, sw // 2
    sub_2x4_u8 = sub_2x4_u8[: h * 4, : w * 2]
    bank = _get_braille_atlas(ch_w, ch_h)

    lum = ((sub_2x4_u8[:, :, 0].astype(np.uint32) * 77 + sub_2x4_u8[:, :, 1].astype(np.uint32) * 150 + sub_2x4_u8[:, :, 2].astype(np.uint32) * 29) >> 8).astype(np.int16)
    l8 = lum.reshape(h, 4, w, 2).transpose(0, 2, 1, 3).reshape(h, w, 8)
    rgb8 = sub_2x4_u8.reshape(h, 4, w, 2, 3).transpose(0, 2, 1, 3, 4).reshape(h, w, 8, 3)

    cell_mean = l8.mean(axis=2, keepdims=True)
    d_pat = np.array([-14, +10, +4, -8, -4, +14, +8, -10], dtype=np.float32)[None, None, :]
    on = l8 >= (0.45 * cell_mean + 0.55 * 118.0 + d_pat)

    bit_weights = np.array([0x01, 0x08, 0x02, 0x10, 0x04, 0x20, 0x40, 0x80], dtype=np.int32)[None, None, :]
    codes = np.sum(on.astype(np.int32) * bit_weights, axis=2)

    mean_rgb = rgb8.mean(axis=2).astype(np.int32)
    hi_rgb = rgb8.max(axis=2).astype(np.int32)
    lo_rgb = rgb8.min(axis=2).astype(np.int32)
    fg_rgb = np.clip((mean_rgb * 225 + hi_rgb * 125) >> 8, 0, 255).astype(np.uint8)
    bg_rgb = np.clip((mean_rgb * 120 + lo_rgb * 32) >> 8, 0, 255).astype(np.uint8)

    out_size = (w * ch_w, h * ch_h)
    fg_im = Image.fromarray(fg_rgb, "RGB").resize(out_size, Image.Resampling.NEAREST)
    bg_im = Image.fromarray(bg_rgb, "RGB").resize(out_size, Image.Resampling.NEAREST)
    mask_im = Image.fromarray(bank[codes].transpose(0, 2, 1, 3).reshape(h * ch_h, w * ch_w), "L")
    return Image.composite(fg_im, bg_im, mask_im)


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
                        ramp: str = "classic", edge_ascii: bool = True,
                        sub_hi: np.ndarray | None = None) -> Image.Image:
    """Luminance-preserving 2x2 Pixel-ASCII Hybrid via C-accelerated Pillow pipeline."""
    masks, _, gamma_lut, n_ramp, _, _ = _get_glyph_atlas(ramp, ch_w, ch_h)
    h, w = grid_u8.shape[:2]
    lum = ((grid_u8[:, :, 0].astype(np.uint32) * 77 + grid_u8[:, :, 1].astype(np.uint32) * 150 + grid_u8[:, :, 2].astype(np.uint32) * 29) >> 8).astype(np.uint8)
    idx = gamma_lut[lum]
    if edge_ascii and ramp != "blocks":
        e_mask, e_idx = _sobel_edge_indices(lum, edge_offset=n_ramp, thresh=130.0)
        idx = np.where(e_mask, e_idx, idx)

    out_size = (w * ch_w, h * ch_h)
    src = sub_hi if (sub_hi is not None and sub_hi.shape[:2] == (h * 2, w * 2)) else grid_u8
    base_u8 = ((src.astype(np.uint16) * 228) >> 8).astype(np.uint8)
    base_im = Image.fromarray(base_u8, "RGB").resize(out_size, Image.Resampling.NEAREST)
    # Luminance-preserving glowing directional glyph relief composited cleanly in C.
    glow_u8 = ((src.astype(np.uint16) * 82) >> 8).astype(np.uint8)
    glow_im = Image.fromarray(glow_u8, "RGB").resize(out_size, Image.Resampling.NEAREST)
    m_im = Image.fromarray(masks[idx].transpose(0, 2, 1, 3).reshape(h * ch_h, w * ch_w), "L")
    return ImageChops.add(base_im, ImageChops.multiply(glow_im, Image.merge("RGB", (m_im, m_im, m_im))))


def _apply_letterbox(im: Image.Image) -> Image.Image:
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


def frame_to_braille_text(frame_rgb: np.ndarray, cols: int = 80) -> str:
    """Convert any RGB frame into aspect-corrected 2x4 Unicode Braille text art (U+2800..U+28FF)."""
    grid_w = max(20, int(cols))
    sub_w = grid_w * 2
    sub_h = max(16, (int(round((frame_rgb.shape[0] / max(frame_rgb.shape[1], 1)) * sub_w)) // 4) * 4)
    im = Image.fromarray(frame_rgb, "RGB").resize((sub_w, sub_h), Image.Resampling.LANCZOS)
    arr = np.asarray(im, dtype=np.uint16)
    lum = ((arr[:, :, 0] * 77 + arr[:, :, 1] * 150 + arr[:, :, 2] * 29) >> 8).astype(np.int16)
    h = sub_h // 4
    l8 = lum.reshape(h, 4, grid_w, 2).transpose(0, 2, 1, 3).reshape(h, grid_w, 8)
    d_pat = np.array([-14, +10, +4, -8, -4, +14, +8, -10], dtype=np.float32)[None, None, :]
    on = l8 >= (0.45 * l8.mean(axis=2, keepdims=True) + 0.55 * 118.0 + d_pat)
    bits = np.array([0x01, 0x08, 0x02, 0x10, 0x04, 0x20, 0x40, 0x80], dtype=np.int32)[None, None, :]
    codes = 0x2800 + np.sum(on.astype(np.int32) * bits, axis=2)
    return "\n".join("".join(chr(int(c)) for c in row) for row in codes)


def frame_to_ascii_text(frame_rgb: np.ndarray, cols: int = 120, ramp: str = "fine",
                        edge_ascii: bool = True, mode: str = "ascii") -> str:
    """Convert any RGB frame to aspect-corrected plain-text ASCII or Unicode Braille art."""
    if mode == "braille":
        return frame_to_braille_text(frame_rgb, cols=cols)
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
    if mode in ("ascii", "hybrid", "braille"):
        best = (4, 6)
        choices = ((4, 6), (4, 8), (5, 8), (6, 10), (7, 12)) if mode == "braille" else ((4, 6), (5, 8), (6, 10), (7, 12), (8, 13))
        for ch_w, ch_h in choices:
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
    sharpen: float = 0.42,
    energy: float = 0.0,
    letterbox: bool = False,
    split: float | None = None,
) -> tuple[Image.Image, tuple[int, int]]:
    """Full pipeline: sub-cell resize -> FX -> palette -> Dot/ASCII/Pixel/Hybrid/Braille -> split/letterbox."""
    h0, w0 = frame_rgb.shape[:2]
    aspect = h0 / max(w0, 1)
    if mode in ("ascii", "hybrid", "braille"):
        max_cols_h = max(32, int((max_px_h / 6.0) * 1.5 / max(aspect, 0.1)))
        eff_cols = min(int(cols), max_cols_h, max_px_w // 4)
        ch_w, ch_h = choose_scale(eff_cols, max(16, int(eff_cols * aspect / 1.5)), mode, max_px_w, max_px_h)
        grid_w = max(24, eff_cols)
        grid_h = max(16, int(round(aspect * grid_w / max(ch_h / ch_w, 0.25))))
        ch_w, ch_h = choose_scale(grid_w, grid_h, mode, max_px_w, max_px_h)
        if mode == "braille":
            _, sub_hi = _apply_cinematic_subcell(
                frame_rgb, t, grid_w, grid_h, 2, 4,
                fx=fx, loop_sec=loop_sec, is_still=is_still,
                energy=energy, sharpen=sharpen, fx_strength=fx_strength, bloom=bloom, palette=palette,
            )
            im = render_braille_image(sub_hi, ch_w=ch_w, ch_h=ch_h)
        else:
            lo_u8, hi_u8 = _apply_cinematic_subcell(
                frame_rgb, t, grid_w, grid_h, 2, 2,
                fx=fx, loop_sec=loop_sec, is_still=is_still,
                energy=energy, sharpen=sharpen, fx_strength=fx_strength, bloom=bloom, palette=palette,
            )
            if mode == "ascii":
                im = render_ascii_image(lo_u8, ch_w=ch_w, ch_h=ch_h, ramp=ramp, edge_ascii=edge_ascii, sub_hi=hi_u8)
            else:
                im = render_hybrid_image(lo_u8, ch_w=ch_w, ch_h=ch_h, ramp=ramp if ramp != "fine" else "classic", edge_ascii=edge_ascii, sub_hi=hi_u8)
        gs = (grid_w, grid_h)
    else:
        max_cols_h = max(32, int((max_px_h / 2.0) / max(aspect, 0.1)))
        eff_cols = min(int(cols), max_cols_h, max_px_w // 2)
        grid = resize_grid(frame_rgb, cols=eff_cols, char_aspect=1.0)
        cell, _ = choose_scale(grid.shape[1], grid.shape[0], mode, max_px_w, max_px_h)
        grid = apply_cinematic(grid, t, fx=fx, loop_sec=loop_sec, is_still=is_still,
                               energy=energy, sharpen=sharpen, fx_strength=fx_strength, bloom=bloom)
        grid = apply_palette(grid, palette)
        im = render_dot_image(grid, cell=cell) if mode == "dot" else render_pixel_image(grid, cell=cell)
        gs = (grid.shape[1], grid.shape[0])

    if split is not None and 0.01 < split < 0.99:
        im = _apply_split_compare(frame_rgb, im, split)
    if letterbox:
        im = _apply_letterbox(im)
    return im, gs


def export_html_player(
    clip,
    out_path: str,
    mode: str = "dot",
    cols: int = 140,
    fx: str = "cinematic",
    fps: float = 16.0,
    seconds: float | None = None,
    max_px: int = 760,
    ramp: str = "fine",
    palette: str = "original",
    edge_ascii: bool = True,
    fx_strength: float = 1.0,
    bloom: float = 1.0,
    sharpen: float = 0.42,
    letterbox: bool = False,
    progress_cb=None,
) -> tuple[str, int]:
    """Export standalone zero-server interactive HTML showcase (WebP animation + Freeze/Theme/TXT view)."""
    dur = float(seconds) if seconds else (6.0 if clip.is_still else min(clip.duration, 10.0))
    n_frames = max(12, int(round(dur * fps)))
    loop_sec = dur if clip.is_still else max(clip.duration, 1.0)

    pil_frames = []
    for i in range(n_frames):
        t = (i / n_frames) * dur
        im, _ = render_art_frame(
            clip.frame_at(t), t, mode=mode, cols=cols, fx=fx,
            loop_sec=loop_sec, is_still=clip.is_still,
            max_px_w=max_px, max_px_h=max_px, ramp=ramp, palette=palette,
            edge_ascii=edge_ascii, fx_strength=fx_strength, bloom=bloom,
            sharpen=sharpen, energy=clip.energy_at(t), letterbox=letterbox,
        )
        pil_frames.append(im)
        if progress_cb:
            progress_cb(i + 1, n_frames)

    buf = io.BytesIO()
    frame_ms = max(20, int(round(1000.0 / fps)))
    pil_frames[0].save(
        buf, format="WEBP", save_all=True,
        append_images=pil_frames[1:], duration=frame_ms, loop=0, quality=88, method=4,
    )
    b64_anim = base64.b64encode(buf.getvalue()).decode("ascii")
    still_buf = io.BytesIO()
    pil_frames[0].save(still_buf, format="PNG")
    b64_still = base64.b64encode(still_buf.getvalue()).decode("ascii")

    txt_art = html.escape(frame_to_ascii_text(clip.frame_at(0.0), cols=min(120, cols), ramp=ramp, edge_ascii=edge_ascii, mode="braille" if mode == "braille" else "ascii"))
    title = html.escape(os.path.basename(clip.source_path))
    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} — Pixel &amp; ASCII Art</title>
<style>
  :root {{ --bg:#090b10; --panel:#121620; --fg:#e6ecf8; --muted:#8e9ab4; --acc:#6ea8fe; }}
  body {{ margin:0; min-height:100vh; display:flex; flex-direction:column; align-items:center; justify-content:center;
         background:var(--bg); color:var(--fg); font-family:system-ui,-apple-system,Segoe UI,sans-serif; padding:20px; box-sizing:border-box; }}
  body.grid-bg {{ background-image:radial-gradient(#232a3b 1px,transparent 1px); background-size:18px 18px; }}
  .card {{ background:var(--panel); border:1px solid #222a3a; border-radius:14px; padding:16px; max-width:96vw; box-shadow:0 20px 55px rgba(0,0,0,.55); }}
  .bar {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; justify-content:space-between; margin-bottom:12px; font-size:13px; color:var(--muted); }}
  .btns {{ display:flex; gap:8px; flex-wrap:wrap; }}
  button, a.btn {{ background:#1d2536; color:var(--fg); border:1px solid #2c374f; border-radius:8px; padding:6px 12px;
                   font-size:12px; font-weight:600; cursor:pointer; text-decoration:none; }}
  button:hover, a.btn:hover {{ background:#29344b; border-color:var(--acc); }}
  .stage img {{ display:block; max-width:90vw; max-height:76vh; border-radius:8px; image-rendering:pixelated; }}
  pre#txt {{ display:none; margin:0; padding:12px; background:#07090d; color:#d8e2f8; border-radius:8px;
             font:10px/1.1 Consolas,monospace; max-width:90vw; max-height:76vh; overflow:auto; }}
</style>
</head>
<body>
  <div class="card">
    <div class="bar">
      <div><strong>{title}</strong> &middot; mode: <code>{html.escape(mode)}</code> &middot; fx: <code>{html.escape(fx)}</code> &middot; {n_frames}f</div>
      <div class="btns">
        <button id="playBtn" onclick="togglePlay()">Pause</button>
        <button onclick="document.body.classList.toggle('grid-bg')">Grid BG</button>
        <button onclick="toggleTxt()">ASCII TXT</button>
        <a class="btn" download="pixel_ascii_art.webp" href="data:image/webp;base64,{b64_anim}">Download WebP</a>
      </div>
    </div>
    <div class="stage">
      <img id="artImg" src="data:image/webp;base64,{b64_anim}" alt="Pixel ASCII Animation">
      <pre id="txt">{txt_art}</pre>
    </div>
  </div>
<script>
  const ANIM = "data:image/webp;base64,{b64_anim}";
  const STILL = "data:image/png;base64,{b64_still}";
  let playing = true, showTxt = false;
  function togglePlay() {{
    playing = !playing;
    document.getElementById("artImg").src = playing ? ANIM : STILL;
    document.getElementById("playBtn").textContent = playing ? "Pause" : "Play";
  }}
  function toggleTxt() {{
    showTxt = !showTxt;
    document.getElementById("artImg").style.display = showTxt ? "none" : "block";
    document.getElementById("txt").style.display = showTxt ? "block" : "none";
  }}
</script>
</body>
</html>"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)
    return out_path, n_frames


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
    sharpen: float = 0.42,
    letterbox: bool = False,
    progress_cb=None,
) -> tuple[str, int]:
    """Export seamless animation as H.264+AAC .mp4, 24-bit .webp, .gif, or interactive .html."""
    ext = os.path.splitext(out_path)[1].lower()
    if ext in (".html", ".htm"):
        return export_html_player(
            clip, out_path, mode=mode, cols=cols, fx=fx,
            fps=float(fps) if fps else 16.0, seconds=seconds, max_px=max_px,
            ramp=ramp, palette=palette, edge_ascii=edge_ascii,
            fx_strength=fx_strength, bloom=bloom, sharpen=sharpen,
            letterbox=letterbox, progress_cb=progress_cb,
        )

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
            sharpen=sharpen, energy=clip.energy_at(t), letterbox=letterbox,
        )
        return im

    if is_mp4:
        first = render_i(0)
        writer = MP4Writer(out_path, first.width, first.height, fps=int(round(out_fps)), audio_wav=clip.audio_path)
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
        pil_frames.append(im if is_webp else im.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE))
        if progress_cb:
            progress_cb(i + 1, n_frames)

    frame_ms = max(20, int(round(1000.0 / out_fps)))
    if is_webp:
        pil_frames[0].save(out_path, format="WEBP", save_all=True, append_images=pil_frames[1:], duration=frame_ms, loop=0, quality=92, method=4)
    else:
        pil_frames[0].save(out_path, save_all=True, append_images=pil_frames[1:], duration=frame_ms, loop=0, optimize=True)
    return out_path, len(pil_frames)


export_gif = export_animation
