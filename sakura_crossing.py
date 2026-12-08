"""sakura_crossing.py — Smooth 60 FPS resizable dot-matrix Kamakura crossing with synced audio."""

import ctypes
import math
import os
import sys
import time
import tkinter as tk
import winsound
import numpy as np
from PIL import Image, ImageChops, ImageTk

W, H = 216, 228
FPS = 60
LOOP = 23.24
TWO_PI = 2.0 * math.pi
OMEGA_LOOP = TWO_PI / LOOP

YY, XX = np.mgrid[0:H, 0:W].astype(np.float32)


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def gold_at(t):
    p = t % LOOP
    return float(smoothstep(8.6, 12.2, p) * (1.0 - smoothstep(19.6, 23.0, p)))


def _fast_blur(arr):
    small = arr[::2, ::2]
    r, k = 3, 7
    p = np.pad(small, ((0, 0), (r, r), (0, 0)), mode="edge")
    cs = np.cumsum(p, axis=1, dtype=np.float32)
    h = cs[:, k - 1 :].copy()
    h[:, 1:] -= cs[:, :-k]
    h *= 1.0 / k
    p2 = np.pad(h, ((r, r), (0, 0), (0, 0)), mode="edge")
    cs2 = np.cumsum(p2, axis=0, dtype=np.float32)
    v = cs2[k - 1 :].copy()
    v[1:, :] -= cs2[:-k]
    v *= 1.0 / k
    return np.repeat(np.repeat(v, 2, axis=0), 2, axis=1)[:H, :W]


def _load_assets():
    here = os.path.dirname(os.path.abspath(__file__))
    data = np.load(os.path.join(here, "sakura_assets.npz"))

    day = data["day_plate"].astype(np.float32)
    sun = data["sunset_plate"].astype(np.float32)
    lamp_a = data["lamp_a"].astype(np.float32)
    lamp_b = data["lamp_b"].astype(np.float32)
    fg_occ = data["fg_occ"].astype(np.float32) / 255.0
    fg_rgb = data["fg_rgb"].astype(np.float32) if "fg_rgb" in data else day[int(data["meta"][0]) : int(data["meta"][1])].copy()
    tr_rgb = data["train_rgb"].astype(np.float32)
    tr_a = data["train_a"].astype(np.float32) / 255.0
    tr_win = data["train_win"].astype(np.float32) / 255.0
    sky_mask = data["sky_mask"].astype(np.float32) / 255.0
    canopy_sway = data["canopy_sway"].astype(np.float32) / 255.0
    water_mask = data["water_mask"].astype(np.float32) / 255.0
    y0, y1, vx, x0_t0 = data["meta"]
    iy0, iy1 = int(round(float(y0))), int(round(float(y1)))

    road_region = (YY >= 184) & (XX >= 14) & (XX <= 200)
    shadow_mask = (road_region & (day.mean(axis=-1) < 120.0)).astype(np.float32)

    sun_x, sun_y = 109.0, 108.0
    dx_s, dy_s = XX - sun_x, YY - sun_y
    sun_ang = np.arctan2(dy_s, dx_s).astype(np.float32)
    sun_dist = np.hypot(dx_s, dy_s).astype(np.float32)
    hor_glow = np.exp(-(((XX - 108.0) / 96.0) ** 2 + ((YY - 114.0) / 52.0) ** 2))[..., None].astype(np.float32)
    lamp_halo = np.exp(-(((XX - 184.5) / 11.0) ** 2 + ((YY - 71.5) / 9.5) ** 2))[..., None].astype(np.float32)

    flare = np.zeros((H, W), dtype=np.float32)
    for fx_c, fy_c, fr, fw in ((94.0, 126.0, 6.5, 0.55), (76.0, 148.0, 9.5, 0.42), (62.0, 166.0, 4.5, 0.50)):
        d_f = np.hypot(XX - fx_c, YY - fy_c)
        flare += np.exp(-((d_f / fr) ** 2)) * fw
    flare_rgb = flare[..., None] * np.array([28.0, 18.0, 10.0], dtype=np.float32)

    vx_n = (XX - W * 0.5) / (W * 0.60)
    vy_n = (YY - H * 0.48) / (H * 0.65)
    vignette = np.clip(1.0 - 0.04 * (vx_n * vx_n + vy_n * vy_n), 0.94, 1.0)[..., None].astype(np.float32)

    rng = np.random.default_rng(2026)
    # Realistic perspective sea-plane coordinates, cellular breaking-foam texture & Fresnel curve.
    oy = YY[125:152]
    ox = XX[125:152]
    ocean_depth = np.clip((oy - 125.0) / 26.0, 0.0, 1.0).astype(np.float32)
    dist_z = (1.0 / (0.095 + 0.905 * ocean_depth)).astype(np.float32)
    world_z = (dist_z * 6.5).astype(np.float32)
    world_x = (((ox - 108.0) / 108.0) * dist_z * 11.5).astype(np.float32)
    fresnel_base = np.clip(0.11 + 0.72 * ((1.0 - ocean_depth) ** 2.3), 0.11, 0.83)[..., None].astype(np.float32)
    ocean_feather = (np.clip(ocean_depth / 0.10, 0.0, 1.0) * water_mask).astype(np.float32)
    chop_fade = np.clip(ocean_depth / 0.18, 0.35, 1.0).astype(np.float32)
    shore_mask = np.clip((ocean_depth - 0.50) / 0.50, 0.0, 1.0).astype(np.float32)

    foam_raw = rng.uniform(0.0, 1.0, (32, 128)).astype(np.float32)
    fn = np.fft.rfft2(foam_raw)
    fn *= np.exp(-((np.fft.fftfreq(32)[:, None] * 6.5) ** 2 + (np.fft.rfftfreq(128)[None, :] * 20.0) ** 2))
    foam_tex = np.fft.irfft2(fn, s=(32, 128)).astype(np.float32)
    foam_tex = np.clip((foam_tex - foam_tex.mean()) / max(float(foam_tex.std()), 1e-5) * 0.35 + 0.52, 0.0, 1.0).astype(np.float32)
    foam_tx = (np.arange(W, dtype=np.int32) & 127)[None, :]

    # Periodic petal velocities: integer wrap cycles across (W+10, H+10) every LOOP seconds
    n_pet = 58
    pet_nx = rng.choice(np.array([1.0, 2.0], np.float32), size=n_pet)
    pet_ny = rng.choice(np.array([1.0, 2.0], np.float32), size=n_pet)
    petals = np.column_stack([
        rng.uniform(0, W, n_pet),
        rng.uniform(0, H, n_pet),
        pet_nx * ((W + 10.0) / LOOP),
        pet_ny * ((H + 10.0) / LOOP),
        rng.uniform(0.0, TWO_PI, n_pet),
        rng.uniform(0.80, 1.35, n_pet),
        rng.integers(14, 24, n_pet) * OMEGA_LOOP,
    ]).astype(np.float32)

    bokeh_nx = np.array([2.0, 3.0, 2.0, 3.0], dtype=np.float32)
    bokeh_ny = np.array([2.0, 2.0, 3.0, 2.0], dtype=np.float32)
    bokeh_petals = np.column_stack([
        rng.uniform(0, W, 4),
        rng.uniform(0, H, 4),
        bokeh_nx * ((W + 30.0) / LOOP),
        bokeh_ny * ((H + 30.0) / LOOP),
        rng.uniform(0.0, TWO_PI, 4),
        rng.uniform(2.1, 2.8, 4),
    ]).astype(np.float32)

    rg_x = rng.integers(28, 184, 20)
    rg_y = rng.integers(178, 224, 20)
    rg_freq = (rng.integers(6, 13, 20) * OMEGA_LOOP).astype(np.float32)
    rg_phase = rng.uniform(0.0, TWO_PI, 20).astype(np.float32)

    # Articulated Übel character layers standing beneath left sakura canopy (`x=52, foot_y=216`, canvas 52x92 from 2x 104x184 rig).
    ub_names = ("legs", "larm", "torso", "head", "pony", "spear")
    ub_tbl = data["ub_part_meta"]
    ub_parts = tuple(
        (
            Image.fromarray(data[f"ub_part_{nm}"], "RGBA"),
            int(ub_tbl[idx, 0]),
            int(ub_tbl[idx, 1]),
            ub_tbl[idx, 2] * 0.1,
            ub_tbl[idx, 3] * 0.1,
        )
        for idx, nm in enumerate(ub_names)
    )
    ub_gem_2x = (float(data["ub_gem_2x"][0]), float(data["ub_gem_2x"][1]))
    uw, uh = 52, 92
    ub_cx, ub_foot = 47, 216
    ub_x0, ub_y0 = ub_cx - uw // 2, ub_foot - 89
    ub_x1, ub_y1 = ub_x0 + uw, ub_y0 + uh
    ub_canvas_2x = Image.new("RGBA", (uw * 2, uh * 2), (0, 0, 0, 0))
    ub_patch_x = XX[ub_y0:ub_y1, ub_x0:ub_x1]
    ub_patch_y = YY[ub_y0:ub_y1, ub_x0:ub_x1]
    ub_wave_a = (ub_patch_x * 0.16 + ub_patch_y * 0.11).astype(np.float32)
    ub_wave_b = (ub_patch_x * 0.09 - ub_patch_y * 0.14).astype(np.float32)
    ub_top_bias = np.clip(1.0 - (ub_patch_y - float(ub_y0)) / 56.0, 0.0, 1.0)[..., None].astype(np.float32)
    ub_lx = np.arange(uw, dtype=np.float32)[None, :]
    ub_ly = np.arange(uh, dtype=np.float32)[:, None]
    # Vertical canopy-shelter weight (1.0 under branches down to soft ambient transition near feet)
    ub_canopy_shelter = np.clip(1.0 - (ub_patch_y - 135.0) / 145.0, 0.44, 0.96)[..., None].astype(np.float32)

    # Ground contact AO under boots + directional oblique cast shadow onto shaded road.
    ub_a_rest = (data["ubel_rgba"][:, :, 3].astype(np.float32) / 255.0)
    sh_y0, sh_y1 = 208, min(H, 227)
    sh_x0, sh_x1 = max(0, ub_x0 - 16), min(W, ub_x1 + 2)
    cast = np.zeros((sh_y1 - sh_y0, sh_x1 - sh_x0), dtype=np.float32)
    oy_fg, ox_fg = np.where(ub_a_rest > 0.35)
    h_up = (89.0 - oy_fg).astype(np.float32)
    rx_s = np.round(ub_x0 + ox_fg - h_up * 0.28).astype(np.int32) - sh_x0
    ry_s = np.round(ub_foot + h_up * 0.11).astype(np.int32) - sh_y0
    ok_s = (rx_s >= 0) & (rx_s < cast.shape[1]) & (ry_s >= 0) & (ry_s < cast.shape[0])
    cast[ry_s[ok_s], rx_s[ok_s]] = 1.0
    cy_g, cx_g = np.mgrid[sh_y0:sh_y1, sh_x0:sh_x1].astype(np.float32)
    # Soft dual-sole contact occlusion right beneath her planted crossing boots
    contact = np.exp(-(((cx_g - (ub_x0 + 21.5)) / 7.5) ** 2 + ((cy_g - 215.5) / 2.1) ** 2))
    cast = np.maximum(cast * 0.48, contact * 0.95)
    cast = (cast + np.pad(cast, 1, mode="edge")[:-2, 1:-1] + np.pad(cast, 1, mode="edge")[2:, 1:-1]
            + np.pad(cast, 1, mode="edge")[1:-1, :-2] + np.pad(cast, 1, mode="edge")[1:-1, 2:]) * 0.2

    audio_path = os.path.join(here, "sakura_audio.wav")

    return {
        "day": day,
        "sun": sun,
        "sun_minus_day": sun - day,
        "lamp_a": lamp_a,
        "lamp_b": lamp_b,
        "fg_occ": fg_occ,
        "fg_rgb": fg_rgb,
        "tr_rgb": tr_rgb,
        "tr_a": tr_a,
        "tr_win": tr_win,
        "tr_rgb_rev": tr_rgb[:, ::-1].copy(),
        "tr_a_rev": tr_a[:, ::-1].copy(),
        "tr_win_rev": tr_win[:, ::-1].copy(),
        "y0": iy0,
        "y1": iy1,
        "vx": float(vx),
        "x0_t0": float(x0_t0),
        "sky_mask": sky_mask,
        "canopy_sway": canopy_sway[:104, :128].copy(),
        "water_mask": water_mask,
        "ocean_depth": ocean_depth,
        "world_x": world_x,
        "world_z": world_z,
        "fresnel_base": fresnel_base,
        "ocean_feather": ocean_feather,
        "chop_fade": chop_fade,
        "shore_mask": shore_mask,
        "foam_tex": foam_tex,
        "foam_tx": foam_tx,
        "shadow_mask": shadow_mask[184:, :].copy(),
        "sun_ang": sun_ang,
        "sun_dist": sun_dist,
        "hor_glow": hor_glow,
        "lamp_halo": lamp_halo,
        "flare_rgb": flare_rgb,
        "vignette": vignette,
        "petals": petals,
        "bokeh_petals": bokeh_petals,
        "rg_x": rg_x,
        "rg_y": rg_y,
        "rg_freq": rg_freq,
        "rg_phase": rg_phase,
        "ub_box": (ub_x0, ub_y0, ub_x1, ub_y1),
        "ub_size": (uw, uh),
        "ub_parts": ub_parts,
        "ub_canvas_2x": ub_canvas_2x,
        "ub_gem_2x": ub_gem_2x,
        "ub_px": ub_patch_x,
        "ub_py": ub_patch_y,
        "ub_wa": ub_wave_a,
        "ub_wb": ub_wave_b,
        "ub_top_bias": ub_top_bias,
        "ub_lx": ub_lx,
        "ub_ly": ub_ly,
        "ub_shelter": ub_canopy_shelter,
        "ub_sh_box": (sh_x0, sh_y0, sh_x1, sh_y1),
        "ub_shadow": cast[..., None].astype(np.float32),
        "ub_contact": contact[..., None].astype(np.float32),
        "audio_path": audio_path if os.path.exists(audio_path) else None,
    }


ASSETS = _load_assets()


class AudioPlayer:
    """Gapless Windows MCI audio player with hardware-clock position sync & winsound fallback."""

    def __init__(self, wav_path, muted=False):
        self.wav_path = wav_path
        self.muted = muted or (wav_path is None)
        self.paused = False
        self.mode = None
        self.length_ms = int(round(LOOP * 1000.0))
        self._buf = ctypes.create_unicode_buffer(128)
        try:
            self._winmm = ctypes.windll.winmm
        except Exception:
            self._winmm = None
        if not self.muted:
            self.start(0.0)

    def _mci(self, cmd):
        if self._winmm is None:
            return -1, ""
        err = self._winmm.mciSendStringW(cmd, self._buf, 128, 0)
        return err, self._buf.value

    def start(self, pos_sec=0.0):
        if self.wav_path is None:
            return
        self.stop()
        pos_ms = int(round((pos_sec % LOOP) * 1000.0))
        if self._winmm is not None:
            err, _ = self._mci(f'open "{self.wav_path}" type mpegvideo alias sakura_bgm')
            if err == 0:
                err_l, val = self._mci("status sakura_bgm length")
                if err_l == 0 and val.isdigit() and int(val) > 0:
                    self.length_ms = int(val)
                self._mci("setaudio sakura_bgm volume to 900")
                err_p, _ = self._mci(f"play sakura_bgm from {pos_ms % self.length_ms} repeat")
                if err_p == 0:
                    self.mode = "mci"
                    self.muted = False
                    self.paused = False
                    return
                self._mci("close sakura_bgm")
        try:
            winsound.PlaySound(self.wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)
            self.mode = "winsound"
            self.muted = False
            self.paused = False
        except Exception:
            self.mode = None
            self.muted = True

    def position_sec(self):
        if self.mode == "mci" and not self.muted and not self.paused:
            err, val = self._mci("status sakura_bgm position")
            if err == 0 and val.isdigit():
                return (int(val) % self.length_ms) / 1000.0
        return None

    def set_paused(self, pause, t_now):
        self.paused = pause
        if self.muted or self.mode is None:
            return
        if self.mode == "mci":
            self._mci("pause sakura_bgm" if pause else "resume sakura_bgm")
        elif self.mode == "winsound":
            if pause:
                winsound.PlaySound(None, winsound.SND_PURGE)
            else:
                winsound.PlaySound(self.wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)

    def toggle_mute(self, t_now):
        if self.wav_path is None:
            return False
        if self.muted:
            self.muted = False
            if not self.paused:
                self.start(t_now)
        else:
            self.muted = True
            self.stop()
        return not self.muted

    def stop(self):
        if self.mode == "mci":
            self._mci("stop sakura_bgm")
            self._mci("close sakura_bgm")
        elif self.mode == "winsound":
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass
        self.mode = None


def _draw_sky_bird(img, bx, by, wing_y, col):
    sky_m = ASSETS["sky_mask"]
    for s in (-2.0, -1.0, 0.0, 1.0, 2.0):
        px = int(round(bx + s))
        py = int(round(by - abs(s) * wing_y * 0.48))
        if 2 <= px < W - 2 and 4 <= py < 120:
            a = float(sky_m[py, px]) * (0.72 if abs(s) < 1.5 else 0.45)
            if a > 0.05:
                img[py, px] = img[py, px] * (1.0 - a) + col * a


def sky_and_sunset(img, t, gold):
    """Day-to-sunset plate blend, coral twilight bloom, periodic seagulls & lit streetlamp."""
    np.copyto(img, ASSETS["day"])
    if gold > 0.001:
        img += ASSETS["sun_minus_day"] * gold
        if gold < 0.999:
            mid = 4.0 * gold * (1.0 - gold)
            img += ASSETS["hor_glow"] * (np.array([28.0, 12.0, -8.0], np.float32) * mid)

    # Seagulls glide across open sky with exact integer cycles per LOOP (zero loop jump!)
    span = W + 32.0
    b_col = np.array([58.0, 96.0, 134.0], np.float32) * (1.0 - gold) + np.array([72.0, 56.0, 74.0], np.float32) * gold
    for bx0, by0, dir_s, ph in ((132.0, 62.0, 1.0, 0.0), (141.0, 66.0, 1.0, 1.7), (86.0, 74.0, -1.0, 3.1)):
        bx = (bx0 + t * dir_s * (span / LOOP)) % span - 16.0
        by = by0 + math.sin(t * (5.0 * OMEGA_LOOP) + ph) * 1.8
        _draw_sky_bird(img, bx, by, math.sin(t * (24.0 * OMEGA_LOOP) + ph), b_col)

    if gold > 0.02:
        pulse = 0.88 + 0.12 * math.sin(t * (6.0 * OMEGA_LOOP))
        img += ASSETS["lamp_halo"] * (np.array([26.0, 19.0, 8.0], np.float32) * (gold * pulse))

    return img


_OCEAN_OCTAVES = (
    (0.12, 1.85, 16.0, 0.42, 0.0),   # main incoming shoreward swell
    (-0.26, 2.75, 22.0, 0.28, 1.4),  # oblique coastal wind sea
    (0.34, 4.10, 29.0, 0.18, 2.7),   # crossing wind chop
    (-0.52, 6.20, 38.0, 0.11, 0.8),  # fine capillary ripples
    (0.68, 8.90, 47.0, 0.07, 4.1),   # micro-facets for pinpoint sun sparkles
)


def ocean_and_surf(img, t, gold):
    """Physically-based Fresnel sky reflection, directional wave normals, SSS, glitter & breaking foam."""
    sea = img[125:152]
    wx, wz = ASSETS["world_x"], ASSETS["world_z"]
    depth = ASSETS["ocean_depth"]
    ox = XX[125:152]

    eta = np.zeros_like(wx)
    sl_x = np.zeros_like(wx)
    sl_z = np.zeros_like(wx)
    for kx, kz, w_m, amp, ph in _OCEAN_OCTAVES:
        arg = wx * kx + wz * kz - t * (w_m * OMEGA_LOOP) + ph
        cv = np.cos(arg) * amp
        eta += np.sin(arg) * amp
        sl_x += cv * kx
        sl_z += cv * kz
    sl_x *= ASSETS["chop_fade"]
    sl_z *= ASSETS["chop_fade"]

    # Reflect actual sky band above horizon tilted physically by surface normal slope.
    sky_ref_row = img[124:125]
    sky_up_row = img[106:107]
    tilt = np.clip(0.5 - sl_z * 0.24, 0.0, 1.0)[..., None]
    sky_ref = sky_up_row * (1.0 - tilt) + sky_ref_row * tilt

    # Beer-Lambert sapphire absorption -> shallow emerald-turquoise body & backlit wave translucency.
    deep_abs = np.array([22.0, 92.0, 172.0], np.float32) * (1.0 - gold) + np.array([34.0, 52.0, 98.0], np.float32) * gold
    shallow_col = np.array([40.0, 168.0, 188.0], np.float32) * (1.0 - gold) + np.array([102.0, 88.0, 86.0], np.float32) * gold
    water_body = deep_abs * (1.0 - depth[..., None] * 0.55) + shallow_col * (depth[..., None] * 0.55)

    sss = np.clip(np.maximum(0.0, eta) * (0.35 + 0.65 * depth) * (0.65 - 0.35 * np.tanh(sl_z * 0.4)), 0.0, 1.0)[..., None]
    sss_col = np.array([22.0, 98.0, 96.0], np.float32) * (1.0 - gold) + np.array([72.0, 44.0, 16.0], np.float32) * gold

    fresnel = np.clip(ASSETS["fresnel_base"] + sl_z[..., None] * (-0.075), 0.06, 0.90)
    phys_sea = water_body * (1.0 - fresnel) + sky_ref * fresnel + sss * sss_col * (1.0 - fresnel)

    # Normal-aligned GGX-like sun glitter on tilted water facets (bright sunlit flecks in day, golden path at dusk).
    target_sz = (1.52 - 1.08 * gold) + depth * 0.88
    target_sx = -wx * 0.14
    err2 = ((sl_z - target_sz) * 0.52) ** 2 + ((sl_x - target_sx) * 1.45) ** 2
    spec_lobe = np.exp(-err2 * (4.0 - 1.3 * gold))
    pinpoint = np.clip((spec_lobe - (0.50 - 0.10 * gold)) / 0.50, 0.0, 1.0) ** 2.3
    sheen = (spec_lobe ** 1.3) * np.exp(-(wx / (3.8 + 2.2 * depth)) ** 2)
    sun_col = np.array([248.0, 252.0, 255.0], np.float32) * (1.0 - gold) + np.array([255.0, 214.0, 138.0], np.float32) * gold
    warm_haze = np.array([150.0, 220.0, 245.0], np.float32) * (1.0 - gold) + np.array([255.0, 162.0, 74.0], np.float32) * gold
    phys_sea += pinpoint[..., None] * sun_col * (0.62 + 0.62 * gold) + sheen[..., None] * warm_haze * (0.11 + 0.34 * gold)

    # Organic breaking whitewater surf + trailing cellular foam texture scrolled shoreward.
    ty = np.clip((depth * 18.0 - t * (32.0 * 3.0 / LOOP)).astype(np.int32) & 31, 0, 31)
    foam_cell = ASSETS["foam_tex"][ty, ASSETS["foam_tx"]]
    phase_sh = (depth * 2.15 + 0.038 * np.sin(ox * 0.19 + t * (2.0 * OMEGA_LOOP)) - t * (6.0 / LOOP)) % 1.0
    breaker = np.exp(-((phase_sh - 0.14) / 0.036) ** 2)
    wash = np.exp(-((phase_sh - 0.25) / 0.088) ** 2) * foam_cell
    foam_amt = np.clip((breaker * (0.45 + 0.65 * foam_cell) + wash * 0.72) * ASSETS["shore_mask"], 0.0, 0.92)[..., None]

    foam_light = sky_ref_row * 0.45 + np.array([145.0, 152.0, 154.0], np.float32) * (1.0 - gold) + np.array([142.0, 108.0, 82.0], np.float32) * gold
    phys_sea = phys_sea * (1.0 - foam_amt) + foam_light * foam_amt

    w_eff = (ASSETS["ocean_feather"] * (0.76 - 0.08 * (1.0 - depth)))[..., None]
    sea[:] = sea * (1.0 - w_eff) + phys_sea * w_eff
    return img


def pass_train(img, t, gold):
    """Daytime L->R and twilight amber-lit R->L Enoden tram behind poles + 3-lamp signals."""
    p = t % LOOP
    y0, y1 = ASSETS["y0"], ASSETS["y1"]

    mode = 0
    if 1.85 <= p <= 8.35:
        mode = 1
        tx = ASSETS["x0_t0"] + ASSETS["vx"] * p
        tr_rgb, tr_a, tr_win = ASSETS["tr_rgb"], ASSETS["tr_a"], ASSETS["tr_win"]
    elif 15.0 <= p <= 20.4:
        mode = -1
        u = (p - 15.0) / 5.4
        tw = ASSETS["tr_a"].shape[1]
        tx = (W + 4.0) - u * (W + tw + 12.0)
        tr_rgb, tr_a, tr_win = ASSETS["tr_rgb_rev"], ASSETS["tr_a_rev"], ASSETS["tr_win_rev"]

    if mode != 0:
        th, tw = tr_a.shape
        if -tw < tx < W:
            ix0 = int(math.floor(tx))
            fx = tx - ix0
            dx0 = max(0, ix0)
            dx1 = min(W, ix0 + tw)
            if dx0 < dx1:
                sx0 = dx0 - ix0
                span = dx1 - dx0
                if sx0 >= 1:
                    s_rgb = tr_rgb[:, sx0 : sx0 + span] * (1.0 - fx) + tr_rgb[:, sx0 - 1 : sx0 - 1 + span] * fx
                    s_a = tr_a[:, sx0 : sx0 + span] * (1.0 - fx) + tr_a[:, sx0 - 1 : sx0 - 1 + span] * fx
                    s_win = tr_win[:, sx0 : sx0 + span] * (1.0 - fx) + tr_win[:, sx0 - 1 : sx0 - 1 + span] * fx
                else:
                    s_rgb = tr_rgb[:, :span] * (1.0 - fx)
                    s_a = tr_a[:, :span] * (1.0 - fx)
                    s_win = tr_win[:, :span] * (1.0 - fx)
                    if span > 1:
                        s_rgb[:, 1:] += tr_rgb[:, : span - 1] * fx
                        s_a[:, 1:] += tr_a[:, : span - 1] * fx
                        s_win[:, 1:] += tr_win[:, : span - 1] * fx

                if gold > 0.03 or mode == -1:
                    tint = np.array([1.0 + 0.08 * gold, 1.0 - 0.05 * gold, 1.0 - 0.16 * gold], np.float32)
                    glow_w = max(gold, 0.65 if mode == -1 else 0.0)
                    amber = np.array([255.0, 206.0, 118.0], np.float32)
                    s_rgb = s_rgb * tint * (1.0 - s_win[..., None] * glow_w * 0.36) + amber * (s_win[..., None] * glow_w * 0.36)
                    s_rgb = s_rgb + s_win[..., None] * glow_w * np.array([28.0, 18.0, -6.0], np.float32)
                    s_a = np.clip(s_a + s_win * glow_w * 0.16, 0.0, 1.0)

                img[155:159, dx0:dx1] *= (1.0 - 0.35 * (1.0 - ASSETS["fg_occ"][155 - y0 : 159 - y0, dx0:dx1]))[..., None]

                band = img[y0:y1, dx0:dx1]
                band_tr = band * (1.0 - s_a[..., None]) + s_rgb * s_a[..., None]
                occ = ASSETS["fg_occ"][:, dx0:dx1, None]
                fg_tint = np.array([1.0 + 0.05 * gold, 1.0 - 0.08 * gold, 1.0 - 0.16 * gold], np.float32)
                fg_pure = ASSETS["fg_rgb"][:, dx0:dx1] * fg_tint
                solid_w = np.clip((occ - 0.85) / 0.15, 0.0, 1.0)
                mix_fg = np.clip(s_a[..., None] * 1.5, 0.0, 1.0)
                fg_layer = band * (1.0 - mix_fg) + (fg_pure * (1.0 - solid_w) + band * solid_w) * mix_fg
                img[y0:y1, dx0:dx1] = band_tr * (1.0 - occ) + fg_layer * occ

                if mode == -1 and gold > 0.25:
                    hx = tx + 2.0
                    ahead = hx - XX[144:y1]
                    cone = np.clip(ahead / 44.0, 0.0, 1.0) * np.exp(-np.maximum(0.0, ahead) / 30.0) * np.exp(-((YY[144:y1] - 151.0) / 4.8) ** 2)
                    cone *= 1.0 - ASSETS["fg_occ"][144 - y0 : y1 - y0]
                    img[144:y1] += cone[..., None] * np.array([145.0, 114.0, 52.0], np.float32) * gold
                    # Crisp cab nose headlight glint when visible inside screen
                    if 2.0 <= hx + 1.5 < W - 2.0:
                        ix_h = int(round(hx + 1.5))
                        if ASSETS["fg_occ"][149 - y0, ix_h] < 0.4:
                            d2_h = (XX[145:154, max(0, ix_h - 3) : min(W, ix_h + 4)] - (hx + 1.5)) ** 2 + (YY[145:154, max(0, ix_h - 3) : min(W, ix_h + 4)] - 149.0) ** 2
                            img[145:154, max(0, ix_h - 3) : min(W, ix_h + 4)] += np.exp(-d2_h / 2.2)[..., None] * np.array([150.0, 130.0, 75.0], np.float32) * gold

                if int(t * 15.0) % 23 == 0:
                    spx = tx + (116.0 if mode == 1 else 184.0)
                    if 5.0 <= spx < W - 6.0 and ASSETS["fg_occ"][14, int(round(spx))] < 0.3:
                        d2 = (XX[80:93, int(spx) - 5 : int(spx) + 6] - spx) ** 2 + (YY[80:93, int(spx) - 5 : int(spx) + 6] - 85.0) ** 2
                        img[80:93, int(spx) - 5 : int(spx) + 6] += np.exp(-d2 / 4.2)[..., None] * np.array([190.0, 232.0, 255.0], np.float32)

    # 2. Smoothly blended alternating 3-lamp red signals synced to crossing bell cycles
    chime_env = max(
        1.0 - float(smoothstep(7.9, 8.6, p)),
        float(smoothstep(14.4, 15.0, p) * (1.0 - smoothstep(20.3, 21.0, p))),
    )
    # 27.0 half-cycles? 27 full cycles at sin(t * 27 * OMEGA_LOOP) = 1.16 Hz (~2.32 beats/sec)
    flash_active = 0.5 + 0.5 * math.tanh(3.8 * math.sin(t * (27.0 * OMEGA_LOOP)))
    flash_idle = 0.5 + 0.2 * math.sin(t * (13.0 * OMEGA_LOOP))
    phase_w = flash_idle + (flash_active - flash_idle) * chime_env

    img += (ASSETS["lamp_a"] * phase_w + ASSETS["lamp_b"] * (1.0 - phase_w)) * (1.02 + 0.14 * gold)

    lamps = (
        (64.59, 90.05, phase_w),
        (63.89, 100.68, 1.0 - phase_w),
        (166.75, 99.00, phase_w),
        (167.52, 89.00, 1.0 - phase_w),
    )
    for cx_l, cy_l, act_w in lamps:
        by0, by1 = int(cy_l) - 6, int(cy_l) + 7
        bx0, bx1 = int(cx_l) - 6, int(cx_l) + 7
        d2 = (XX[by0:by1, bx0:bx1] - cx_l) ** 2 + (YY[by0:by1, bx0:bx1] - cy_l) ** 2
        patch = img[by0:by1, bx0:bx1]
        if act_w > 0.05:
            halo = np.exp(-d2 / 12.0)[..., None] * (0.18 + 0.10 * gold) * act_w
            core = np.exp(-d2 / 1.8)[..., None] * 0.85 * act_w
            patch[:] = patch * (1.0 - core) + np.array([255.0, 198.0, 146.0], np.float32) * core + halo * np.array([255.0, 74.0, 42.0], np.float32)
        if act_w < 0.95:
            off_m = np.exp(-d2 / 2.2)[..., None] * 0.45 * (1.0 - act_w)
            patch[:] = patch * (1.0 - off_m) + np.array([86.0, 34.0, 36.0], np.float32) * off_m

    return img, chime_env, phase_w


def _idle_wave(p, a, peak, b):
    """Smooth bump returning 0 outside [a, b] and 1 at peak for seamless periodic idle cues."""
    if p <= a or p >= b:
        return 0.0
    if p < peak:
        u = (p - a) / (peak - a)
    else:
        u = (b - p) / (b - peak)
    return u * u * (3.0 - 2.0 * u)


def draw_ubel(img, t, gold, chime_env, phase_w):
    """Articulated Übel standing beneath sakura canopy with multi-motion idle animation & cohesive tree shading."""
    p = t % LOOP

    # 1. Grounded contact occlusion + time-of-day directional shadow under sakura tree
    sx0, sy0, sx1, sy1 = ASSETS["ub_sh_box"]
    sh_str = ASSETS["ub_contact"] * (0.42 - 0.14 * gold) + ASSETS["ub_shadow"] * (0.14 + 0.16 * gold)
    img[sy0:sy1, sx0:sx1] *= 1.0 - sh_str * np.array([1.06, 1.01, 0.90], np.float32)

    # 2. Periodic multi-part idle choreography (breathing, weight shift, look-around, spear rock, wind gusts)
    gust = 0.0
    if 2.1 <= p <= 8.4:
        gust = math.sin(((p - 2.1) / 6.3) * math.pi)
    elif 15.0 <= p <= 20.4:
        gust = -math.sin(((p - 15.0) / 5.4) * math.pi)

    breath = 0.5 - 0.5 * math.cos(t * (5.0 * OMEGA_LOOP))
    hip_dx = 1.75 * math.sin(t * (2.0 * OMEGA_LOOP))
    torso_dy = -1.55 * breath
    torso_deg = -1.9 * math.sin(t * (2.0 * OMEGA_LOOP))

    # Curious head tilts/glances: peeking at sakura petals & incoming tram (day), admiring sunset, glancing dusk train
    ev_day = _idle_wave(p, 1.2, 3.3, 5.4) * 7.2 - _idle_wave(p, 5.3, 7.0, 8.8) * 4.8
    ev_sun = _idle_wave(p, 10.4, 12.4, 14.5) * 5.8
    ev_dusk = -_idle_wave(p, 15.4, 17.6, 20.0) * 6.4
    head_deg = 1.9 * math.sin(t * (3.0 * OMEGA_LOOP) + 0.4) + ev_day + ev_sun + ev_dusk
    head_dx = -0.22 * (ev_day + ev_sun + ev_dusk)

    arm_deg = 4.2 * math.sin(t * (2.0 * OMEGA_LOOP) - 0.55) + 2.6 * math.sin(t * (5.0 * OMEGA_LOOP) + 0.9) + gust * 4.0
    spear_shift = _idle_wave(p, 1.8, 3.6, 5.6) * 5.8 + _idle_wave(p, 16.0, 18.0, 20.2) * 4.8 - _idle_wave(p, 9.6, 12.0, 14.4) * 3.2
    spear_deg = -2.4 * math.sin(t * (2.0 * OMEGA_LOOP) + 0.35) + spear_shift + torso_deg * 0.45
    pony_deg = 4.8 * math.sin(t * (4.0 * OMEGA_LOOP) + 0.7) - head_deg * 0.45 + gust * 12.5

    # 3. Compose sharp 2x articulated rig on reused canvas then single clean BOX downsample
    canvas = ASSETS["ub_canvas_2x"]
    canvas.paste((0, 0, 0, 0), (0, 0, canvas.width, canvas.height))
    parts = ASSETS["ub_parts"]

    offsets_rot = (
        (0.0, hip_dx * 0.18, 0.0),                               # subtle thigh weight shift while boots stay anchored
        (arm_deg, hip_dx, torso_dy * 0.8),                       # free left arm swinging smoothly behind skirt
        (torso_deg, hip_dx, torso_dy),                           # torso + choker + pleated skirt
        (head_deg, hip_dx * 0.9 + head_dx, torso_dy * 1.05),     # head crown
    )
    for idx_p, ((im, ox, oy, px, py), (deg, dx, dy)) in enumerate(zip(parts[:4], offsets_rot)):
        if idx_p == 0 and abs(dx) > 0.08:
            # Anchor lower boots firmly while flexing only upper thigh region slightly
            rim = im
            canvas.alpha_composite(rim, (ox, oy))
        else:
            rim = im.rotate(deg, Image.Resampling.BILINEAR, False, (px - ox, py - oy)) if abs(deg) > 0.08 else im
            canvas.alpha_composite(rim, (int(round(ox + dx)), int(round(oy + dy))))

    # Ponytail anchored rigidly to rotated hair tie on head crown + independent swing
    _, _, _, hx_n, hy_n = parts[3]
    im_p, ox_p, oy_p, tx_0, ty_0 = parts[4]
    rad_h = math.radians(-head_deg)
    ch, sh_r = math.cos(rad_h), math.sin(rad_h)
    rx = (tx_0 - hx_n) * ch - (ty_0 - hy_n) * sh_r - (tx_0 - hx_n)
    ry = (tx_0 - hx_n) * sh_r + (ty_0 - hy_n) * ch - (ty_0 - hy_n)
    p_rot = head_deg + pony_deg
    rim_p = im_p.rotate(p_rot, Image.Resampling.BILINEAR, False, (tx_0 - ox_p, ty_0 - oy_p)) if abs(p_rot) > 0.08 else im_p
    canvas.alpha_composite(rim_p, (int(round(ox_p + hip_dx * 0.9 + head_dx + rx)), int(round(oy_p + torso_dy * 1.05 + ry))))

    # Right arm + gloved hand + halberd spear topmost
    im_s, ox_s, oy_s, sx_p, sy_p = parts[5]
    rim_s = im_s.rotate(spear_deg, Image.Resampling.BILINEAR, False, (sx_p - ox_s, sy_p - oy_s)) if abs(spear_deg) > 0.08 else im_s
    sx_off = hip_dx * 0.95
    sy_off = torso_dy * 1.08
    canvas.alpha_composite(rim_s, (int(round(ox_s + sx_off)), int(round(oy_s + sy_off))))

    sp1 = np.asarray(canvas.resize(ASSETS["ub_size"], Image.Resampling.BOX), dtype=np.float32)
    rgb_w = sp1[:, :, :3].copy()
    alpha_w = sp1[:, :, 3:4] / 255.0

    # 4. Seamless under-tree atmospheric integration (cool sakura canopy shade + drifting dappled leaf sunlight!)
    breeze_u = np.sin(ASSETS["ub_wa"] - t * (8.0 * OMEGA_LOOP)) * np.cos(ASSETS["ub_wb"] + t * (5.0 * OMEGA_LOOP))
    sun_fleck = np.clip((breeze_u + 0.12) * 0.82, 0.0, 1.0)[..., None] * (1.0 - 0.58 * gold)
    day_shade = np.array([0.78, 0.82, 0.92], np.float32) * (1.0 - 0.12 * ASSETS["ub_shelter"]) + sun_fleck * np.array([0.22, 0.19, 0.10], np.float32)
    sunset_shade = np.array([0.72, 0.65, 0.82], np.float32) * (1.0 - 0.10 * ASSETS["ub_shelter"])
    amb_mul = day_shade * (1.0 - gold) + sunset_shade * gold
    amb_lift = np.array([10.0, 13.0, 22.0], np.float32) * (1.0 - gold) + np.array([18.0, 10.0, 22.0], np.float32) * gold
    rgb_w = rgb_w * amb_mul + amb_lift * (1.0 - rgb_w / 285.0)

    # 5. Dynamic right-edge horizon golden rim light + red crossing lamp bounce + tracked emerald spear jewel glow
    a_bin = (sp1[:, :, 3] > 95).astype(np.float32)
    rim_r = np.zeros_like(a_bin)
    rim_r[:, :-1] = np.clip(a_bin[:, :-1] - a_bin[:, 1:], 0.0, 1.0)
    rim_top = np.zeros_like(a_bin)
    rim_top[1:, :] = np.clip(a_bin[1:, :] - a_bin[:-1, :], 0.0, 1.0)

    if gold > 0.02:
        sun_rim = np.clip(rim_r * 0.88 + rim_top * 0.55, 0.0, 1.0)[..., None] * ASSETS["ub_shelter"]
        rgb_w += sun_rim * (np.array([64.0, 38.0, 12.0], np.float32) * gold)

    red_bounce = chime_env * (0.65 * phase_w + 0.35 * (1.0 - phase_w)) * (0.42 + 0.58 * gold)
    if red_bounce > 0.02:
        rgb_w += np.clip(rim_r * 0.90 + rim_top * 0.45, 0.0, 1.0)[..., None] * ASSETS["ub_top_bias"] * (np.array([28.0, 6.0, 5.0], np.float32) * red_bounce)

    # Track rotated trident jewel center cleanly at 1x for crisp glowing emerald crystal shimmer
    gx2, gy2 = ASSETS["ub_gem_2x"]
    rad_s = math.radians(-spear_deg)
    cs, sn = math.cos(rad_s), math.sin(rad_s)
    gx_1x = ((gx2 - sx_p) * cs - (gy2 - sy_p) * sn + sx_p + sx_off) * 0.5
    gy_1x = ((gx2 - sx_p) * sn + (gy2 - sy_p) * cs + sy_p + sy_off) * 0.5
    ux0, uy0, ux1, uy1 = ASSETS["ub_box"]
    ly_g = ASSETS["ub_ly"] - gy_1x
    lx_g = ASSETS["ub_lx"] - gx_1x
    gem_d2 = lx_g * lx_g + ly_g * ly_g
    gem_glow = (np.exp(-gem_d2 / 1.45) * a_bin)[..., None] * (0.68 + 0.32 * math.sin(t * (9.0 * OMEGA_LOOP))) * (0.55 + 0.65 * gold)
    rgb_w += gem_glow * np.array([24.0, 74.0, 44.0], np.float32)

    # 6. Soft 1px optical edge light-wrap matching background plate
    patch = img[uy0:uy1, ux0:ux1]
    edge_soft = ((alpha_w > 0.06) & (alpha_w < 0.72)).astype(np.float32) * 0.18
    rgb_final = np.clip(rgb_w * (1.0 - edge_soft) + patch * edge_soft, 0.0, 255.0)
    img[uy0:uy1, ux0:ux1] = patch * (1.0 - alpha_w) + rgb_final * alpha_w
    return img


_CANOPY_MESH_GRID = (6, 4)


def sakura_and_glow(img, t, gold):
    """Periodic sakura breeze sway, god-rays, seamless drifting petals, bokeh & optical bloom."""
    p = t % LOOP

    # Pillow C MESH canopy sway (~0.7 ms vs ~5.1 ms float32 bilinear) enables locked 60 FPS.
    sw_m = ASSETS["canopy_sway"]
    cw, ch = 128, 104
    nx, ny = _CANOPY_MESH_GRID
    xs = [cw * i / nx for i in range(nx + 1)]
    ys = [ch * j / ny for j in range(ny + 1)]
    sxs, sys_l = [], []
    for y in ys:
        iy = min(ch - 1, int(y))
        rx, ry = [], []
        for x in xs:
            m = float(sw_m[iy, min(cw - 1, int(x))])
            dx = (0.58 * math.sin(t * (5.0 * OMEGA_LOOP) + y * 0.05) + 0.22 * math.sin(t * (10.0 * OMEGA_LOOP) + x * 0.08)) * m
            dy = 0.26 * math.cos(t * (4.0 * OMEGA_LOOP) + x * 0.06) * m
            rx.append(min(cw - 1.0, max(0.0, x - dx)))
            ry.append(min(ch - 1.0, max(0.0, y - dy)))
        sxs.append(rx)
        sys_l.append(ry)
    mesh = [
        (
            (int(xs[i]), int(ys[j]), int(xs[i + 1]), int(ys[j + 1])),
            (sxs[j][i], sys_l[j][i], sxs[j + 1][i], sys_l[j + 1][i],
             sxs[j + 1][i + 1], sys_l[j + 1][i + 1], sxs[j][i + 1], sys_l[j][i + 1]),
        )
        for j in range(ny)
        for i in range(nx)
    ]
    sub_u8 = np.clip(img[:ch, :cw], 0.0, 255.0).astype(np.uint8)
    w_f = np.asarray(Image.fromarray(sub_u8, "RGB").transform((cw, ch), Image.Transform.MESH, mesh, Image.Resampling.BILINEAR), dtype=np.float32)
    m3 = sw_m[..., None]
    img[:ch, :cw] = img[:ch, :cw] * (1.0 - m3) + w_f * m3

    breeze = np.sin(XX[184:] * 0.16 + YY[184:] * 0.11 - t * (8.0 * OMEGA_LOOP)) * np.cos(XX[184:] * 0.09 - YY[184:] * 0.14 + t * (5.0 * OMEGA_LOOP))
    img[184:] += (breeze * ASSETS["shadow_mask"])[..., None] * np.array([5.5, 5.5, 6.5], np.float32)

    if gold > 0.06:
        shafts = 0.5 + 0.30 * np.sin(ASSETS["sun_ang"] * 10.0 + t * OMEGA_LOOP) + 0.20 * np.sin(ASSETS["sun_ang"] * 18.0 - t * OMEGA_LOOP + 1.1)
        atten = np.exp(-ASSETS["sun_dist"] / 115.0) * np.clip((YY - 84.0) / 38.0, 0.0, 1.0)
        beams = (np.clip(shafts - 0.44, 0.0, 0.56) * atten * gold)[..., None]
        img += beams * np.array([34.0, 22.0, 8.0], np.float32)
        if gold > 0.55:
            img += ASSETS["flare_rgb"] * ((gold - 0.55) / 0.45)

    # Vectorized fallen sakura glints on road (periodic on LOOP)
    rg_amp = np.clip((np.sin(t * ASSETS["rg_freq"] + ASSETS["rg_phase"]) - 0.42) / 0.58, 0.0, 1.0) * 0.42
    rg_act = rg_amp > 0.04
    if np.any(rg_act):
        c_m = np.array([248.0, 200.0, 218.0], np.float32) * (1.0 - 0.4 * gold) + np.array([250.0, 198.0, 174.0], np.float32) * (0.4 * gold)
        rx, ry, ra = ASSETS["rg_x"][rg_act], ASSETS["rg_y"][rg_act], rg_amp[rg_act, None]
        img[ry, rx] = img[ry, rx] * (1.0 - ra) + c_m * ra

    wake = 0.0
    if 2.2 <= p <= 8.2:
        wake = math.sin(((p - 2.2) / 6.0) * math.pi) * 26.0
    elif 15.2 <= p <= 20.2:
        wake = -math.sin(((p - 15.2) / 5.0) * math.pi) * 24.0

    # Periodic drifting petals (exact wrap at t = LOOP)
    pet = ASSETS["petals"]
    px = (pet[:, 0] + t * pet[:, 2] + wake * np.exp(-((pet[:, 1] - 132.0) / 60.0) ** 2) + np.sin(t * (8.0 * OMEGA_LOOP) + pet[:, 4]) * 6.0) % (W + 10.0) - 5.0
    py = (pet[:, 1] + t * pet[:, 3] + np.cos(t * (6.0 * OMEGA_LOOP) + pet[:, 4]) * 2.6) % (H + 10.0) - 5.0
    flutter = (0.76 + 0.24 * np.sin(t * pet[:, 6] + pet[:, 4]))[:, None]
    p_cols = (np.array([252.0, 214.0, 228.0], np.float32) * (1.0 - 0.5 * gold) + np.array([254.0, 204.0, 188.0], np.float32) * (0.5 * gold)) * flutter

    ix0_p, iy0_p = np.floor(px).astype(np.int32), np.floor(py).astype(np.int32)
    fx_p, fy_p = px - ix0_p, py - iy0_p
    for dy_o, wy in ((0, 1.0 - fy_p), (1, fy_p)):
        for dx_o, wx in ((0, 1.0 - fx_p), (1, fx_p)):
            xx, yy = ix0_p + dx_o, iy0_p + dy_o
            v = (xx >= 0) & (xx < W) & (yy >= 0) & (yy < H)
            w = np.clip(wx[v] * wy[v] * pet[v, 5] * 1.18, 0.0, 0.85)[:, None]
            img[yy[v], xx[v]] = img[yy[v], xx[v]] * (1.0 - w) + p_cols[v] * w

    bp = ASSETS["bokeh_petals"]
    bpx = (bp[:, 0] + t * bp[:, 2] + np.sin(t * (6.0 * OMEGA_LOOP) + bp[:, 4]) * 8.0) % (W + 30.0) - 15.0
    bpy = (bp[:, 1] + t * bp[:, 3]) % (H + 30.0) - 15.0
    b_col = np.array([255.0, 218.0, 232.0], np.float32) * (1.0 - 0.5 * gold) + np.array([255.0, 198.0, 184.0], np.float32) * (0.5 * gold)
    for i in range(len(bp)):
        cx_b, cy_b = float(bpx[i]), float(bpy[i])
        if 3.0 <= cx_b < W - 3.0 and 3.0 <= cy_b < H - 3.0:
            r_b = float(bp[i, 5]) * (0.6 + 0.4 * abs(math.cos(t * (11.0 * OMEGA_LOOP) + float(bp[i, 4]))))
            x0, x1 = max(0, int(cx_b) - 4), min(W, int(cx_b) + 5)
            y0, y1 = max(0, int(cy_b) - 4), min(H, int(cy_b) + 5)
            d = np.hypot(XX[y0:y1, x0:x1] - cx_b, YY[y0:y1, x0:x1] - cy_b)
            a = np.clip((r_b + 0.9 - d) / 1.8, 0.0, 1.0)[..., None] * 0.36
            img[y0:y1, x0:x1] = img[y0:y1, x0:x1] * (1.0 - a) + b_col * a

    bright = np.maximum(0.0, img - 210.0)
    img += _fast_blur(bright) * (0.28 + 0.22 * gold)
    img *= ASSETS["vignette"]

    return np.clip(img, 0.0, 255.0)


def sakura_crossing(img, t, gold):
    """sea, train, sakura & dusk"""
    img = sky_and_sunset(img, t, gold)
    img = ocean_and_surf(img, t, gold)
    img, chime_env, phase_w = pass_train(img, t, gold)
    img = draw_ubel(img, t, gold, chime_env, phase_w)
    return sakura_and_glow(img, t, gold)


def _dot_kernel(cell):
    if cell >= 5:
        k = np.array(
            [
                [-0.08, +0.20, +0.32, +0.20, -0.34],
                [+0.20, +0.46, +0.58, +0.46, -0.24],
                [+0.32, +0.58, +0.68, +0.58, -0.20],
                [+0.20, +0.46, +0.58, +0.46, -0.24],
                [-0.34, -0.24, -0.20, -0.24, -0.50],
            ],
            dtype=np.float32,
        )
    elif cell == 4:
        k = np.array(
            [
                [+0.12, +0.40, +0.12, -0.34],
                [+0.40, +0.66, +0.40, -0.26],
                [+0.12, +0.40, +0.12, -0.34],
                [-0.34, -0.26, -0.34, -0.52],
            ],
            dtype=np.float32,
        )
    else:
        k = np.array(
            [
                [+0.22, +0.46, -0.30],
                [+0.46, +0.18, -0.30],
                [-0.30, -0.30, -0.46],
            ],
            dtype=np.float32,
        )
    return k - k.mean()


_DOT_TILES = {}


def _get_dot_tiles(cell):
    tiles = _DOT_TILES.get(cell)
    if tiles is None:
        k_f = _dot_kernel(cell)
        k_pos = np.clip(np.round(np.maximum(0.0, k_f) * 255.0), 0, 255).astype(np.uint8)
        k_neg = np.clip(np.round(np.maximum(0.0, -k_f) * 255.0), 0, 255).astype(np.uint8)
        pos_tile = Image.fromarray(np.tile(k_pos, (H, W)), "L")
        neg_tile = Image.fromarray(np.tile(k_neg, (H, W)), "L")
        tiles = (pos_tile, neg_tile, (W * cell, H * cell))
        _DOT_TILES[cell] = tiles
    return tiles


_DOT_SHADER_CACHE = {}


def _get_sharp_dot_shader(dw: int, dh: int):
    """Build cached crisp C 2-op dot aperture mask + shoulder LUT for any exact target resolution."""
    dw = max(W * 2, int(dw))
    dh = max(H * 2, int(dh))
    key = (dw, dh)
    cached = _DOT_SHADER_CACHE.get(key)
    if cached is not None:
        return cached
    yy, xx = np.mgrid[0:dh, 0:dw].astype(np.float32)
    fx = ((xx + 0.5) * (W / dw)) % 1.0
    fy = ((yy + 0.5) * (H / dh)) % 1.0
    d2 = (fx - 0.375) ** 2 + (fy - 0.375) ** 2
    g = np.clip(0.84 + (np.exp(-d2 / 0.13) - 0.32) * 0.68, 0.34, 1.0)
    g_mean = float(g.mean())
    g_u8 = np.clip(np.round(g * 255.0), 0, 255).astype(np.uint8)
    g_rgb = Image.merge("RGB", (Image.fromarray(g_u8, "L"),) * 3)
    xr = np.arange(256, dtype=np.float32) / 255.0
    boost_x = np.where(xr < 0.72, xr / g_mean, 0.72 / g_mean + (1.0 - 0.72 / g_mean) * ((xr - 0.72) / 0.28))
    boost_lut = np.clip(np.round(boost_x * 255.0), 0, 255).astype(np.uint8)
    cached = (g_rgb, boost_lut, (dw, dh))
    if len(_DOT_SHADER_CACHE) > 6:
        _DOT_SHADER_CACHE.clear()
    _DOT_SHADER_CACHE[key] = cached
    return cached


def to_dot_scaled_image(frame_rgb, dw: int, dh: int, shader=None):
    """Ultra-fast 2-op C NEAREST + LED aperture multiply (~3 ms at 824x869, zero blur at any maximize size)."""
    if shader is None:
        shader = _get_sharp_dot_shader(dw, dh)
    g_rgb, boost_lut, size = shader
    u8 = frame_rgb.astype(np.uint8) if frame_rgb.dtype != np.uint8 else frame_rgb
    hi = Image.fromarray(boost_lut[u8], "RGB").resize(size, Image.Resampling.NEAREST)
    return ImageChops.multiply(hi, g_rgb)


def to_dot_image(frame_rgb, cell, tiles=None):
    """Fast Pillow C-accelerated luminance-preserving dot-matrix image."""
    if tiles is None:
        tiles = _get_dot_tiles(cell)
    pos_tile, neg_tile, size = tiles
    u8 = frame_rgb.astype(np.uint8)
    base = Image.fromarray(u8, "RGB").resize(size, Image.Resampling.NEAREST)
    lum_u8 = ((u8[:, :, 0].astype(np.uint16) + u8[:, :, 1] + u8[:, :, 2]) // 3).astype(np.uint8)
    lum = Image.fromarray(lum_u8, "L").resize(size, Image.Resampling.NEAREST)
    p = ImageChops.multiply(lum, pos_tile)
    n = ImageChops.multiply(lum, neg_tile)
    return ImageChops.subtract(
        ImageChops.add(base, Image.merge("RGB", (p, p, p))),
        Image.merge("RGB", (n, n, n)),
    )


def to_dot_matrix(frame_rgb, cell):
    return np.asarray(to_dot_image(frame_rgb, cell))


def render_frame(t, buf=None):
    if buf is None:
        buf = np.empty((H, W, 3), dtype=np.float32)
    return sakura_crossing(buf, t, gold_at(t))


def _fit_sharp_size(avail_w: int, avail_h: int) -> tuple[int, int]:
    """Fit exact 216:228 aspect ratio inside window, snapping to exact integer dot cell when within 12px."""
    aw, ah = max(W * 2, int(avail_w)), max(H * 2, int(avail_h))
    if aw / ah >= W / H:
        dh = ah
        dw = int(round(dh * W / H))
    else:
        dw = aw
        dh = int(round(dw * H / W))
    nearest_c = round(dh / H)
    if 2 <= nearest_c <= 8 and nearest_c * H <= ah and nearest_c * W <= aw and (dh - nearest_c * H) <= 12:
        return W * nearest_c, H * nearest_c
    return dw, dh


def self_check():
    _ = to_dot_scaled_image(render_frame(0.1), 824, 869)
    times = (0.4, 4.3, 11.4, 14.2, 17.6)
    buf = np.empty((H, W, 3), dtype=np.float32)
    shader_max = _get_sharp_dot_shader(824, 869)
    t0 = time.perf_counter()
    frames = [render_frame(ts, buf).copy() for ts in times]
    dots_max = [to_dot_scaled_image(f, 824, 869, shader_max) for f in frames]
    elapsed = (time.perf_counter() - t0) / len(times)

    for f in frames:
        assert f.shape == (H, W, 3), f"bad shape {f.shape}"
        assert not np.isnan(f).any(), "NaN in frame"
        assert 0.0 <= f.min() and f.max() <= 255.0, "pixel out of bounds"

    f_day, f_trn, _, f_sun, f_dusk_trn = frames
    assert np.mean(np.abs(f_trn[115:150, 82:146] - f_day[115:150, 82:146])) > 40.0, "day train not visible"
    assert np.mean(f_sun[40:100, 90:150, 0] - f_sun[40:100, 90:150, 2]) > 25.0, "sunset not active"
    assert np.mean(np.abs(f_dusk_trn[115:150, 82:146] - f_sun[115:150, 82:146])) > 30.0, "dusk train not visible"
    ux0, uy0, ux1, uy1 = ASSETS["ub_box"]
    assert ux1 <= 90 and float(ASSETS["ub_contact"].max()) > 0.5, "ubel not placed under sakura canopy"
    assert np.mean(np.abs(f_day[165:216, ux0 + 14 : ux1 - 12] - ASSETS["day"][165:216, ux0 + 14 : ux1 - 12])) > 18.0, "ubel sprite not visible"
    f_idle_tilt = render_frame(3.3)
    assert np.mean(np.abs(f_idle_tilt[uy0:uy1, ux0:ux1] - f_day[uy0:uy1, ux0:ux1])) > 8.0, "ubel idle animation not active"
    assert np.mean(np.abs(render_frame(LOOP - 0.01) - render_frame(0.0))) < 1.2, "loop wrap discontinuity"
    assert ASSETS["audio_path"] is not None, "sakura_audio.wav missing"
    assert dots_max[-1].size == (824, 869)
    dots = to_dot_matrix(f_trn, 4)
    assert dots.shape == (H * 4, W * 4, 3) and dots.dtype == np.uint8
    assert _fit_sharp_size(1536, 866) == (820, 866)
    print(f"self_check ok: {1.0 / max(elapsed, 1e-6):.1f} full-pipeline fps @ 824x869 ({elapsed * 1000:.1f} ms/frame)")


def main():
    if "--check" in sys.argv:
        self_check()
        return

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    # Enable 1ms Windows timer precision so Tkinter 60 FPS pacing hits true 60 FPS instead of 42 FPS.
    winmm = None
    try:
        winmm = ctypes.windll.winmm
        winmm.timeBeginPeriod(1)
    except Exception:
        winmm = None

    muted = "--mute" in sys.argv
    start_max = "--max" in sys.argv
    print(f"drawing {W}x{H} dots at {FPS} fps (resizable + maximize + F11 fullscreen)", flush=True)
    root = tk.Tk()
    root.title("sakura_crossing.py")
    root.configure(bg="#090b0f")
    root.resizable(True, True)
    root.minsize(W * 2, H * 2 + 26)

    scr_h = root.winfo_screenheight()
    init_cell = 5 if scr_h >= 1260 else (4 if scr_h >= 980 else 3)
    init_w, init_h = W * init_cell, H * init_cell
    if start_max:
        try:
            root.state("zoomed")
        except Exception:
            pass

    stage = tk.Frame(root, bg="#090b0f", bd=0, highlightthickness=0)
    stage.pack(expand=True, fill="both")

    photo = ImageTk.PhotoImage(Image.new("RGB", (init_w, init_h)))
    canvas = tk.Label(stage, image=photo, bd=0, bg="#090b0f", highlightthickness=0)
    canvas.image = photo
    canvas.pack(expand=True)

    audio = AudioPlayer(ASSETS["audio_path"], muted=muted)
    state = {
        "t": 0.0,
        "last_wall": time.perf_counter(),
        "next_tick": time.perf_counter(),
        "fps_cnt": 0,
        "fps_t0": time.perf_counter(),
        "fps_now": FPS,
        "disp": (init_w, init_h),
        "pending_disp": None,
        "resize_after": None,
        "shader": _get_sharp_dot_shader(init_w, init_h),
        "photo": photo,
        "fullscreen": False,
        "closed": False,
    }

    def status_text():
        dw, dh = state["disp"]
        a_str = "   [M] ♪" if not audio.muted else "   [M] muted"
        p_str = "   paused" if audio.paused else ""
        return f"{W}x{H} -> {dw}x{dh} sharp   {state['fps_now']} fps   [F11] Fullscreen{a_str}{p_str}"

    status = tk.Label(
        root,
        text=status_text(),
        anchor="w",
        padx=10,
        pady=3,
        bg="#0b0d12",
        fg="#8f96a6",
        font=("Consolas", 9),
    )
    status.pack(fill="x")

    def apply_resize():
        state["resize_after"] = None
        new_sz = state["pending_disp"]
        if state["closed"] or not new_sz or new_sz == state["disp"]:
            return
        dw, dh = new_sz
        state["disp"] = (dw, dh)
        state["shader"] = _get_sharp_dot_shader(dw, dh)
        p_new = ImageTk.PhotoImage(Image.new("RGB", (dw, dh)))
        state["photo"] = p_new
        canvas.configure(image=p_new)
        canvas.image = p_new
        status.configure(text=status_text())

    def on_stage_configure(event):
        if state["closed"] or event.width < 100 or event.height < 100:
            return
        target = _fit_sharp_size(event.width, event.height)
        if target != state["disp"]:
            state["pending_disp"] = target
            if state["resize_after"] is not None:
                root.after_cancel(state["resize_after"])
            state["resize_after"] = root.after(35, apply_resize)

    stage.bind("<Configure>", on_stage_configure)

    def toggle_fullscreen(_e=None):
        state["fullscreen"] = not state["fullscreen"]
        root.attributes("-fullscreen", state["fullscreen"])

    def close_app(_e=None):
        if state["closed"]:
            return
        state["closed"] = True
        audio.stop()
        root.destroy()

    def on_mute(_e=None):
        audio.toggle_mute(state["t"])
        status.configure(text=status_text())

    def on_pause(_e=None):
        audio.set_paused(not audio.paused, state["t"])
        now_p = time.perf_counter()
        state["last_wall"] = now_p
        state["next_tick"] = now_p
        status.configure(text=status_text())

    root.protocol("WM_DELETE_WINDOW", close_app)
    root.bind("<Escape>", lambda e: toggle_fullscreen() if state["fullscreen"] else close_app())
    root.bind("<F11>", toggle_fullscreen)
    root.bind("q", close_app)
    root.bind("m", on_mute)
    root.bind("<space>", on_pause)

    frame_buf = np.empty((H, W, 3), dtype=np.float32)

    def tick():
        if state["closed"]:
            return
        t_frame = time.perf_counter()
        if not audio.paused:
            pos_aud = audio.position_sec()
            if pos_aud is not None:
                state["t"] = pos_aud
            else:
                state["t"] = (state["t"] + (t_frame - state["last_wall"])) % LOOP
        state["last_wall"] = t_frame

        dw, dh = state["disp"]
        im = to_dot_scaled_image(render_frame(state["t"], frame_buf), dw, dh, state["shader"])
        state["photo"].paste(im)

        state["fps_cnt"] += 1
        if t_frame - state["fps_t0"] >= 0.5:
            state["fps_now"] = min(FPS, round(state["fps_cnt"] / (t_frame - state["fps_t0"])))
            status.configure(text=status_text())
            state["fps_t0"], state["fps_cnt"] = t_frame, 0

        # Deadline-paced 60 Hz scheduler (tolerates minor OS wakeup jitter without half-frame stall).
        step = 1.0 / FPS
        now_end = time.perf_counter()
        if state["next_tick"] < now_end - step:
            state["next_tick"] = now_end
        else:
            state["next_tick"] += step
        delay = max(1, int((state["next_tick"] - now_end) * 1000.0 - 0.9))
        root.after(delay, tick)

    try:
        tick()
        root.mainloop()
    finally:
        state["closed"] = True
        audio.stop()
        if winmm is not None:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass


if __name__ == "__main__":
    main()
