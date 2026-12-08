"""art_engine.py — High-detail Dot-Matrix, True-Color ASCII, Pixel & Hybrid shaders + Cinematic FX."""

import math
import os
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

TWO_PI = 2.0 * math.pi

MODES = ("dot", "ascii", "pixel", "hybrid")
FX_PRESETS = ("cinematic", "sakura", "sunset", "neon", "none")

# Sorted dark -> bright visual ink density for crisp readable ASCII shading.
ASCII_RAMPS = {
    "fine": " .'`^\",:;Il!i><~+_-?][}{1)(|/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$",
    "classic": " .:-=+*#%@",
    "blocks": " ░▒▓█",
}

_DOT_TILE_CACHE = {}
_GLYPH_ATLAS_CACHE = {}
_FX_GRID_CACHE = {}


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


def _get_fx_grid(h: int, w: int):
    g = _FX_GRID_CACHE.get((h, w))
    if g is not None:
        return g
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    xn = (xx - w * 0.5) / max(w * 0.5, 1.0)
    yn = (yy - h * 0.5) / max(h * 0.5, 1.0)
    vignette = np.clip(1.0 - 0.14 * (xn * xn + yn * yn), 0.78, 1.0)[..., None].astype(np.float32)

    sx, sy = w * 0.52, h * 0.24
    ang = np.arctan2(yy - sy, xx - sx).astype(np.float32)
    dist = np.hypot(xx - sx, yy - sy).astype(np.float32)
    hor_glow = np.exp(-(((xx - w * 0.5) / (w * 0.52)) ** 2 + ((yy - h * 0.45) / (h * 0.30)) ** 2))[..., None].astype(np.float32)

    rng = np.random.default_rng(2026)
    n_motes = 46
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

    # Diagonal lens flare orbs along sun axis for golden-hour cinema look.
    flare = np.zeros((h, w), dtype=np.float32)
    for fx_r, fy_r, rad_r, wt in ((0.44, 0.52, 0.036, 0.48), (0.35, 0.65, 0.055, 0.36), (0.28, 0.74, 0.024, 0.44)):
        d_f = np.hypot(xx - w * fx_r, yy - h * fy_r)
        flare += np.exp(-((d_f / max(2.0, w * rad_r)) ** 2)) * wt
    flare_rgb = flare[..., None] * np.array([34.0, 22.0, 12.0], dtype=np.float32)

    g = {
        "xx": xx,
        "yy": yy,
        "vignette": vignette,
        "ang": ang,
        "dist": dist,
        "hor_glow": hor_glow,
        "motes": motes,
        "bokeh": bokeh,
        "flare_rgb": flare_rgb,
    }
    if len(_FX_GRID_CACHE) > 8:
        _FX_GRID_CACHE.clear()
    _FX_GRID_CACHE[(h, w)] = g
    return g


def _sample_bilinear(img: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    sx = np.clip(sx, 0.0, w - 1.001)
    sy = np.clip(sy, 0.0, h - 1.001)
    x0 = np.floor(sx).astype(np.int32)
    y0 = np.floor(sy).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (sx - x0)[..., None]
    fy = (sy - y0)[..., None]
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
    # Modulate opacity/glow rather than darkening RGB so fading motes never paint dark specks over bright sky.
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
                    loop_sec: float = 10.0, is_still: bool = False) -> np.ndarray:
    """Apply smooth zero-seam cinematic animation & atmospheric lighting to any frame."""
    if fx == "none":
        return frame_u8

    img = frame_u8.astype(np.float32)
    h, w = img.shape[:2]
    g = _get_fx_grid(h, w)
    om = TWO_PI / max(loop_sec, 1.0)
    phase = math.sin(t * om)
    breath = 0.5 - 0.5 * math.cos(t * om)  # 0 -> 1 -> 0 seamlessly over loop_sec

    if is_still:
        # Subtle parallax zoom-breath + gentle organic wind ripple so static photos come alive.
        zoom = 1.0 + 0.022 * breath
        pan_x = math.sin(t * om) * (w * 0.011)
        pan_y = math.cos(t * om) * (h * 0.007)
        sway_w = np.clip(1.0 - g["yy"] / max(h * 0.68, 1.0), 0.0, 1.0)
        sway_x = (0.55 * np.sin(t * (2.0 * om) + g["yy"] * 0.06) + 0.25 * np.cos(t * (3.0 * om) + g["xx"] * 0.05)) * sway_w
        sway_y = 0.22 * np.cos(t * (2.0 * om) + g["xx"] * 0.05) * sway_w
        sx = (g["xx"] - w * 0.5) / zoom + w * 0.5 + pan_x - sway_x
        sy = (g["yy"] - h * 0.5) / zoom + h * 0.5 + pan_y - sway_y
        img = _sample_bilinear(img, sx, sy)

    if fx == "cinematic":
        # Volumetric light shafts + subtle warm-cool filmic grade + floating golden dust + optical bloom.
        shafts = 0.5 + 0.30 * np.sin(g["ang"] * 8.0 + t * om) + 0.20 * np.sin(g["ang"] * 15.0 - t * om + 1.2)
        atten = np.exp(-g["dist"] / max(w * 0.65, 1.0)) * np.clip((g["yy"] - h * 0.10) / max(h * 0.35, 1.0), 0.0, 1.0)
        beams = (np.clip(shafts - 0.45, 0.0, 0.55) * atten * (0.45 + 0.55 * breath))[..., None]
        img += beams * np.array([28.0, 22.0, 14.0], np.float32)

        # Filmic S-curve contrast pop + gentle shadow coolness / highlight warmth.
        img = (img - 128.0) * 1.06 + 128.0
        img += g["hor_glow"] * (np.array([10.0, 6.0, -3.0], np.float32) * (0.4 + 0.6 * breath))
        _draw_particles(img, g, t, loop_sec, np.array([255.0, 240.0, 210.0], np.float32), dir_x=1.0, dir_y=-1.0, strength=0.68)

        bright = np.maximum(0.0, img - 196.0)
        img += _fast_blur(bright) * (0.34 + 0.14 * breath)
        img *= g["vignette"]

    elif fx == "sakura":
        # Warm twilight breath + drifting pink sakura petals + bokeh + soft bloom.
        warm = np.array([1.0 + 0.07 * breath, 1.0 - 0.02 * breath, 1.0 - 0.08 * breath], np.float32)
        img = img * warm + g["hor_glow"] * (np.array([22.0, 10.0, 4.0], np.float32) * breath)
        p_col = np.array([255.0, 214.0, 230.0], np.float32) * (1.0 - 0.35 * breath) + np.array([255.0, 200.0, 182.0], np.float32) * (0.35 * breath)
        _draw_particles(img, g, t, loop_sec, p_col, dir_x=1.0, dir_y=1.0, strength=1.05, add_bokeh=True, additive=False)
        bright = np.maximum(0.0, img - 200.0)
        img += _fast_blur(bright) * (0.32 + 0.18 * breath)
        img *= g["vignette"]

    elif fx == "sunset":
        # Full golden-hour transition + dramatic god-rays + diagonal lens flare + glowing fireflies.
        grade = np.array([1.0 + 0.14 * breath, 1.0 - 0.03 * breath, 1.0 - 0.22 * breath], np.float32)
        img = img * grade + g["hor_glow"] * (np.array([34.0, 15.0, -10.0], np.float32) * breath)
        shafts = 0.5 + 0.32 * np.sin(g["ang"] * 10.0 + t * om) + 0.18 * np.sin(g["ang"] * 18.0 - t * om + 0.9)
        atten = np.exp(-g["dist"] / max(w * 0.62, 1.0)) * np.clip((g["yy"] - h * 0.18) / max(h * 0.30, 1.0), 0.0, 1.0)
        img += (np.clip(shafts - 0.42, 0.0, 0.58) * atten * (0.35 + 0.65 * breath))[..., None] * np.array([42.0, 26.0, 8.0], np.float32)
        if breath > 0.35:
            img += g["flare_rgb"] * ((breath - 0.35) / 0.65)
        _draw_particles(img, g, t, loop_sec, np.array([255.0, 224.0, 148.0], np.float32), dir_x=-1.0, dir_y=-1.0, strength=0.85)
        bright = np.maximum(0.0, img - 190.0)
        img += _fast_blur(bright) * (0.38 + 0.22 * breath)
        img *= g["vignette"]

    elif fx == "neon":
        # Cyber RGB chroma shift pulse + electric highlight bloom + neon sparks + subtle scanline shimmer.
        shift = 1 if abs(phase) > 0.55 else 0
        if shift:
            r_ch = np.roll(img[:, :, 0], shift, axis=1)
            b_ch = np.roll(img[:, :, 2], -shift, axis=1)
            img[:, :, 0] = img[:, :, 0] * 0.55 + r_ch * 0.45
            img[:, :, 2] = img[:, :, 2] * 0.55 + b_ch * 0.45
        scan = 0.965 + 0.035 * np.sin(g["yy"] * 1.9 - t * (6.0 * om))
        img *= scan[..., None]
        img = (img - 120.0) * 1.12 + 120.0
        img[:, :, 0] *= 1.0 + 0.06 * breath
        img[:, :, 2] *= 1.08 - 0.04 * breath
        c_neon = np.array([120.0, 245.0, 255.0], np.float32) * (1.0 - breath) + np.array([255.0, 110.0, 225.0], np.float32) * breath
        _draw_particles(img, g, t, loop_sec, c_neon, dir_x=1.0, dir_y=1.0, strength=0.95)
        bright = np.maximum(0.0, img - 182.0)
        img += _fast_blur(bright) * (0.45 + 0.15 * breath)
        img *= g["vignette"]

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
    lum_u8 = ((grid_u8[:, :, 0].astype(np.uint16) * 77 + grid_u8[:, :, 1].astype(np.uint16) * 150 + grid_u8[:, :, 2].astype(np.uint16) * 29) >> 8).astype(np.uint8)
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
    ):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, px_size)
            except OSError:
                pass
    return ImageFont.load_default()


def _get_glyph_atlas(ramp_name: str, ch_w: int, ch_h: int):
    key = (ramp_name, ch_w, ch_h)
    atlas = _GLYPH_ATLAS_CACHE.get(key)
    if atlas is not None:
        return atlas
    ramp = ASCII_RAMPS.get(ramp_name, ASCII_RAMPS["fine"])
    font = _load_mono_font(max(8, int(round(ch_h * 1.08))))
    masks = np.zeros((len(ramp), ch_h, ch_w), dtype=np.uint8)
    for i, ch in enumerate(ramp):
        tile = Image.new("L", (ch_w, ch_h), 0)
        draw = ImageDraw.Draw(tile)
        bbox = draw.textbbox((0, 0), ch, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        ox = (ch_w - tw) // 2 - bbox[0]
        oy = (ch_h - th) // 2 - bbox[1]
        draw.text((ox, oy), ch, fill=255, font=font)
        masks[i] = np.asarray(tile, dtype=np.uint8)
    # Sort glyphs strictly by actual ink coverage so shading gradient is silky smooth.
    density = masks.mean(axis=(1, 2))
    order = np.argsort(density, kind="stable")
    masks = np.ascontiguousarray(masks[order])
    sorted_ramp = "".join(ramp[i] for i in order)
    # Normalize non-space peak intensity so crisp thin glyphs stay bright and readable.
    for i in range(1, len(masks)):
        mx = int(masks[i].max())
        if 0 < mx < 255:
            masks[i] = np.clip((masks[i].astype(np.uint16) * 255) // mx, 0, 255).astype(np.uint8)
    atlas = (masks, sorted_ramp)
    if len(_GLYPH_ATLAS_CACHE) > 8:
        _GLYPH_ATLAS_CACHE.clear()
    _GLYPH_ATLAS_CACHE[key] = atlas
    return atlas


def render_ascii_image(grid_u8: np.ndarray, ch_w: int = 6, ch_h: int = 10,
                       ramp: str = "fine", bg_tint: float = 0.22) -> Image.Image:
    """Vectorized True-Color ASCII Art renderer using pre-rasterized glyph atlas."""
    masks, _ = _get_glyph_atlas(ramp, ch_w, ch_h)
    n_glyphs = len(masks)
    h, w = grid_u8.shape[:2]

    # Perceptual luminance selects glyph density; boost in uint32 to prevent NumPy 2.x uint16 wraparound.
    lum = (grid_u8[:, :, 0].astype(np.uint32) * 77 + grid_u8[:, :, 1].astype(np.uint32) * 150 + grid_u8[:, :, 2].astype(np.uint32) * 29) >> 8
    idx = np.clip((lum * (n_glyphs - 1) + 127) // 255, 0, n_glyphs - 1)

    g_alpha = masks[idx].astype(np.uint16)  # (h, w, ch_h, ch_w)
    bg_scale = int(round(bg_tint * 255))
    fg_boost = np.minimum(255, (grid_u8.astype(np.uint32) * 290) >> 8).astype(np.uint16)
    w_eff = (bg_scale + ((255 - bg_scale) * g_alpha) // 255)[..., None]  # 0..255
    out = ((fg_boost[:, :, None, None, :] * w_eff) >> 8).astype(np.uint8)
    out = out.transpose(0, 2, 1, 3, 4).reshape(h * ch_h, w * ch_w, 3)
    return Image.fromarray(out, "RGB")


def render_pixel_image(grid_u8: np.ndarray, cell: int = 4, scanlines: bool = True) -> Image.Image:
    """High-detail crisp Pixel Art with gentle color quantization + subtle micro-bevel/scanline."""
    h, w = grid_u8.shape[:2]
    # Gentle 6-bit-per-channel color snapping + tiny ordered Bayer dither keeps photographic fidelity + crisp pixel look.
    bayer = np.array([[0, 2], [3, 1]], dtype=np.int16) - 1
    dith = np.tile(bayer, ((h + 1) // 2, (w + 1) // 2))[:h, :w, None] * 2
    quant = np.clip(((grid_u8.astype(np.int16) + dith + 4) // 8) * 8, 0, 255).astype(np.uint8)
    out = np.repeat(np.repeat(quant, cell, axis=0), cell, axis=1)
    if scanlines and cell >= 3:
        # Crisp subtle pixel-grid micro-grooves so every pixel reads individually without darkening the image.
        out[cell - 1 :: cell, :, :] = (out[cell - 1 :: cell, :, :].astype(np.uint16) * 232 >> 8).astype(np.uint8)
        out[:, cell - 1 :: cell, :] = (out[:, cell - 1 :: cell, :].astype(np.uint16) * 242 >> 8).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def render_hybrid_image(grid_u8: np.ndarray, ch_w: int = 6, ch_h: int = 10, ramp: str = "classic") -> Image.Image:
    """Pixel-ASCII Hybrid: near-original pixel detail fused with luminous ASCII glyph micro-texture."""
    return render_ascii_image(grid_u8, ch_w=ch_w, ch_h=ch_h, ramp=ramp, bg_tint=0.62)


def frame_to_ascii_text(frame_rgb: np.ndarray, cols: int = 120, ramp: str = "fine") -> str:
    """Convert any RGB frame to aspect-corrected plain-text ASCII art."""
    grid = resize_grid(frame_rgb, cols=cols, char_aspect=2.0)
    chars = ASCII_RAMPS.get(ramp, ASCII_RAMPS["fine"])
    lum = (grid[:, :, 0].astype(np.uint16) * 77 + grid[:, :, 1].astype(np.uint16) * 150 + grid[:, :, 2].astype(np.uint16) * 29) >> 8
    idx = (lum * (len(chars) - 1)) // 255
    return "\n".join("".join(chars[c] for c in row) for row in idx)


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
) -> tuple[Image.Image, tuple[int, int]]:
    """Full single-frame pipeline: resize -> cinematic FX -> Dot / ASCII / Pixel / Hybrid render."""
    h0, w0 = frame_rgb.shape[:2]
    aspect = h0 / max(w0, 1)
    if mode in ("ascii", "hybrid"):
        # Cap cols for tall portrait frames so minimum crisp glyphs always fit cleanly inside viewport height.
        max_cols_h = max(32, int((max_px_h / 6.0) * 1.5 / max(aspect, 0.1)))
        eff_cols = min(int(cols), max_cols_h, max_px_w // 4)
        ch_w, ch_h = choose_scale(eff_cols, max(16, int(eff_cols * aspect / 1.5)), mode, max_px_w, max_px_h)
        grid = resize_grid(frame_rgb, cols=eff_cols, char_aspect=ch_h / ch_w)
        ch_w, ch_h = choose_scale(grid.shape[1], grid.shape[0], mode, max_px_w, max_px_h)
        grid = apply_cinematic(grid, t, fx=fx, loop_sec=loop_sec, is_still=is_still)
        im = render_ascii_image(grid, ch_w=ch_w, ch_h=ch_h) if mode == "ascii" else render_hybrid_image(grid, ch_w=ch_w, ch_h=ch_h)
        return im, (grid.shape[1], grid.shape[0])

    max_cols_h = max(32, int((max_px_h / 2.0) / max(aspect, 0.1)))
    eff_cols = min(int(cols), max_cols_h, max_px_w // 2)
    grid = resize_grid(frame_rgb, cols=eff_cols, char_aspect=1.0)
    cell, _ = choose_scale(grid.shape[1], grid.shape[0], mode, max_px_w, max_px_h)
    grid = apply_cinematic(grid, t, fx=fx, loop_sec=loop_sec, is_still=is_still)
    im = render_dot_image(grid, cell=cell) if mode == "dot" else render_pixel_image(grid, cell=cell)
    return im, (grid.shape[1], grid.shape[0])


def export_gif(
    clip,
    out_path: str,
    mode: str = "dot",
    cols: int = 140,
    fx: str = "cinematic",
    fps: float = 16.0,
    seconds: float | None = None,
    max_px: int = 720,
    progress_cb=None,
) -> tuple[str, int]:
    """Export seamless looping Pixel/ASCII/Dot-Matrix animation as an optimized GIF."""
    dur = float(seconds) if seconds else (6.0 if clip.is_still else min(clip.duration, 10.0))
    n_frames = max(12, int(round(dur * fps)))
    loop_sec = dur if clip.is_still else max(clip.duration, 1.0)
    pil_frames = []
    for i in range(n_frames):
        t = (i / n_frames) * dur
        base = clip.frame_at(t)
        im, _ = render_art_frame(
            base, t, mode=mode, cols=cols, fx=fx,
            loop_sec=loop_sec, is_still=clip.is_still,
            max_px_w=max_px, max_px_h=max_px,
        )
        # Adaptive 256-color quantization preserves crisp glowing colors in GIF output.
        pil_frames.append(im.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE))
        if progress_cb:
            progress_cb(i + 1, n_frames)

    frame_ms = max(20, int(round(1000.0 / fps)))
    pil_frames[0].save(
        out_path,
        save_all=True,
        append_images=pil_frames[1:],
        duration=frame_ms,
        loop=0,
        optimize=True,
    )
    return out_path, len(pil_frames)
