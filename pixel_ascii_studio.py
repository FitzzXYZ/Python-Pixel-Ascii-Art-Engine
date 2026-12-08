"""pixel_ascii_studio.py — Interactive & CLI Python Pixel / Dot-Matrix / ASCII Art Animation Studio."""

import argparse
import ctypes
import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import numpy as np
from PIL import Image, ImageTk

from art_engine import (
    ASCII_RAMPS,
    FX_PRESETS,
    MODES,
    apply_cinematic,
    export_animation,
    frame_to_ascii_text,
    render_art_frame,
    resize_grid,
)
from media_io import AudioPlayer, MediaClip, load_media, verify_wav

FPS_CAP = 30
COLS_CHOICES = (80, 120, 160, 200, 240)
RAMP_CHOICES = tuple(ASCII_RAMPS.keys())
MODE_LABELS = {"dot": "Dot-Matrix", "ascii": "ASCII", "pixel": "Pixel", "hybrid": "Hybrid"}


def _fmt_time(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def _default_demo_clip() -> MediaClip:
    """Fallback synthetic animated sunset gradient when launched without a file."""
    w, h = 200, 140
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    yn = yy / (h - 1.0)
    sky = np.stack([
        55.0 + 195.0 * (yn ** 0.75),
        85.0 + 110.0 * np.sin(yn * np.pi),
        175.0 - 95.0 * yn,
    ], axis=-1)
    sun = np.exp(-(((xx - w * 0.5) / 24.0) ** 2 + ((yy - h * 0.58) / 22.0) ** 2))[..., None]
    sky += sun * np.array([140.0, 95.0, 30.0], np.float32)
    sea = yn > 0.62
    sky[sea] = sky[sea] * 0.55 + np.array([18.0, 48.0, 96.0], np.float32)
    arr = np.clip(sky, 0, 255).astype(np.uint8)[None, ...]
    return MediaClip(arr, fps=30.0, duration=8.0, is_still=True, source_path="(Demo — tekan O untuk buka Gambar/Video)", src_size=(w, h))


class PixelAsciiStudio:
    """Real-time Tkinter studio for image & video Pixel / Dot-Matrix / ASCII cinematic animations."""

    def __init__(self, initial_path: str | None = None, mode: str = "dot", fx: str = "cinematic",
                 cols: int = 160, ramp: str = "fine", letterbox: bool = False, muted: bool = False):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        self.root = tk.Tk()
        self.root.title("Pixel & ASCII Art Animation Studio")
        self.root.configure(bg="#090b0f")

        scr_w = self.root.winfo_screenwidth()
        scr_h = self.root.winfo_screenheight()
        self.max_px_w = max(560, min(1220, scr_w - 140))
        self.max_px_h = max(420, min(760, scr_h - 210))

        self.mode_var = tk.StringVar(value=mode if mode in MODES else "dot")
        self.fx_var = tk.StringVar(value=fx if fx in FX_PRESETS else "cinematic")
        self.cols_var = tk.IntVar(value=cols)
        self.ramp_var = tk.StringVar(value=ramp if ramp in RAMP_CHOICES else "fine")
        self.letterbox_var = tk.BooleanVar(value=letterbox)

        self.clip: MediaClip | None = None
        self.audio = AudioPlayer(None, muted=muted)
        self.muted_pref = muted
        self.paused = False
        self.loading = False
        self.exporting = False
        self.scrubbing = False
        self.t = 0.0
        self.last_wall = time.perf_counter()
        self.fps_cnt = 0
        self.fps_t0 = self.last_wall
        self.fps_now = FPS_CAP
        self.grid_size = (0, 0)
        self.photo = None
        self.photo_size = (0, 0)

        self._build_ui()
        self._bind_keys()

        if initial_path:
            self.open_path(initial_path, sync=True)
        else:
            self._set_clip(_default_demo_clip())

    def _build_ui(self):
        bar = tk.Frame(self.root, bg="#11151d", padx=10, pady=6)
        bar.pack(fill="x")

        btn_cfg = dict(bg="#1f2735", fg="#e6ecf5", activebackground="#2f3b50", activeforeground="#ffffff",
                       relief="flat", bd=0, padx=9, pady=4, font=("Segoe UI", 9, "bold"), cursor="hand2")
        lbl_cfg = dict(bg="#11151d", fg="#94a0b8", font=("Segoe UI", 9))

        tk.Button(bar, text="Open Media", command=self.pick_file, **btn_cfg).pack(side="left", padx=(0, 8))

        for label, var, choices in (
            ("Style:", self.mode_var, MODES),
            ("FX:", self.fx_var, FX_PRESETS),
            ("Detail:", self.cols_var, COLS_CHOICES),
            ("Ramp:", self.ramp_var, RAMP_CHOICES),
        ):
            tk.Label(bar, text=label, **lbl_cfg).pack(side="left", padx=(2, 3))
            om = tk.OptionMenu(bar, var, *choices, command=lambda _: self._update_status())
            om.configure(bg="#1a212e", fg="#e6ecf5", highlightthickness=0, relief="flat", font=("Segoe UI", 9))
            om["menu"].configure(bg="#1a212e", fg="#e6ecf5")
            om.pack(side="left", padx=(0, 6))

        tk.Checkbutton(
            bar, text="Cinema Bars", variable=self.letterbox_var, command=self._update_status,
            bg="#11151d", fg="#c9d3e6", selectcolor="#1a212e", activebackground="#11151d",
            activeforeground="#ffffff", font=("Segoe UI", 9),
        ).pack(side="left", padx=(2, 10))

        tk.Button(bar, text="Export WebP/GIF", command=self.save_animation, **btn_cfg).pack(side="right", padx=(6, 0))
        tk.Button(bar, text="PNG", command=self.save_png, **btn_cfg).pack(side="right", padx=(6, 0))
        tk.Button(bar, text="TXT", command=self.save_txt, **btn_cfg).pack(side="right")

        self.canvas_wrap = tk.Frame(self.root, bg="#090b0f", padx=8, pady=4)
        self.canvas_wrap.pack(expand=True, fill="both")
        self.canvas = tk.Label(self.canvas_wrap, bg="#090b0f", bd=0, highlightthickness=0)
        self.canvas.pack(expand=True)

        # Interactive playback transport + timeline scrubber.
        transport = tk.Frame(self.root, bg="#0f131b", padx=10, pady=3)
        transport.pack(fill="x")
        tbtn = dict(bg="#1a212e", fg="#e6ecf5", activebackground="#2b364a", activeforeground="#ffffff",
                    relief="flat", bd=0, padx=8, pady=2, font=("Segoe UI", 9, "bold"), cursor="hand2")
        self.play_btn = tk.Button(transport, text="⏸", command=self.toggle_pause, width=3, **tbtn)
        self.play_btn.pack(side="left", padx=(0, 5))
        self.mute_btn = tk.Button(transport, text="♪", command=self.toggle_mute, width=3, **tbtn)
        self.mute_btn.pack(side="left", padx=(0, 8))

        self.scrub_var = tk.DoubleVar(value=0.0)
        self.scrubber = tk.Scale(
            transport, from_=0.0, to=1000.0, orient="horizontal", showvalue=False,
            variable=self.scrub_var, bg="#0f131b", fg="#7aa2f7", troughcolor="#1e2533",
            highlightthickness=0, sliderrelief="flat", bd=0, activebackground="#a9c5ff",
        )
        self.scrubber.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.scrubber.bind("<ButtonPress-1>", self._on_scrub_start)
        self.scrubber.bind("<B1-Motion>", self._on_scrub_move)
        self.scrubber.bind("<ButtonRelease-1>", self._on_scrub_end)

        self.time_lbl = tk.Label(transport, text="00:00 / 00:00", bg="#0f131b", fg="#9aa4b8", font=("Consolas", 9))
        self.time_lbl.pack(side="right")

        self.status = tk.Label(
            self.root, text="Loading...", anchor="w", padx=10, pady=3,
            bg="#0b0d13", fg="#8b95aa", font=("Consolas", 9),
        )
        self.status.pack(fill="x")

    def _bind_keys(self):
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", lambda _: self.close())
        self.root.bind("q", lambda _: self.close())
        self.root.bind("<space>", lambda _: self.toggle_pause())
        self.root.bind("m", lambda _: self.toggle_mute())
        self.root.bind("o", lambda _: self.pick_file())
        self.root.bind("1", lambda _: self._set_mode("dot"))
        self.root.bind("2", lambda _: self._set_mode("ascii"))
        self.root.bind("3", lambda _: self._set_mode("pixel"))
        self.root.bind("4", lambda _: self._set_mode("hybrid"))
        self.root.bind("f", lambda _: self._cycle_fx())
        self.root.bind("b", lambda _: self._toggle_letterbox())
        self.root.bind("s", lambda _: self.save_png())
        self.root.bind("g", lambda _: self.save_animation())

    def _set_mode(self, m: str):
        self.mode_var.set(m)
        self._update_status()

    def _cycle_fx(self):
        cur = self.fx_var.get()
        self.fx_var.set(FX_PRESETS[(FX_PRESETS.index(cur) + 1) % len(FX_PRESETS)])
        self._update_status()

    def _toggle_letterbox(self):
        self.letterbox_var.set(not self.letterbox_var.get())
        self._update_status()

    def _on_scrub_start(self, _e=None):
        self.scrubbing = True

    def _on_scrub_move(self, _e=None):
        if self.clip is not None:
            self.t = (self.scrub_var.get() / 1000.0) * max(self.clip.duration, 1e-3)
            self.time_lbl.configure(text=f"{_fmt_time(self.t)} / {_fmt_time(self.clip.duration)}")

    def _on_scrub_end(self, _e=None):
        if self.clip is not None:
            self.t = (self.scrub_var.get() / 1000.0) * max(self.clip.duration, 1e-3)
            self.audio.seek(self.t)
            self.last_wall = time.perf_counter()
        self.scrubbing = False

    def _set_clip(self, new_clip: MediaClip):
        old = self.clip
        self.audio.stop()
        self.clip = new_clip
        if old is not None:
            old.close()
        self.t = 0.0
        self.last_wall = time.perf_counter()
        self.paused = False
        self.audio.load(new_clip.audio_path, new_clip.duration, muted=self.muted_pref)
        self.play_btn.configure(text="⏸")
        self._sync_mute_btn()
        name = os.path.basename(new_clip.source_path)
        self.root.title(f"Pixel & ASCII Art Studio — {name}")
        self._update_status()

    def _sync_mute_btn(self):
        has_aud = bool(self.clip and self.clip.audio_path)
        self.mute_btn.configure(text="♪" if (has_aud and not self.audio.muted) else "✕")

    def open_path(self, path: str, sync: bool = False):
        if self.loading:
            return
        if sync:
            try:
                self._set_clip(load_media(path))
            except Exception as exc:
                messagebox.showerror("Load Error", str(exc))
                if self.clip is None:
                    self._set_clip(_default_demo_clip())
            return

        self.loading = True
        self.status.configure(text=f"Decoding {os.path.basename(path)} ...")

        def worker():
            try:
                clip = load_media(path)
                self.root.after(0, lambda: self._finish_load(clip, None))
            except Exception as exc:
                self.root.after(0, lambda: self._finish_load(None, exc))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_load(self, clip: MediaClip | None, err: Exception | None):
        self.loading = False
        if err is not None:
            messagebox.showerror("Load Error", str(err))
            self._update_status()
            return
        if clip is not None:
            self._set_clip(clip)

    def pick_file(self):
        path = filedialog.askopenfilename(
            title="Pilih Gambar atau Video",
            filetypes=[
                ("Media Files", "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.mp4 *.mov *.avi *.wmv *.mkv *.m4v"),
                ("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"),
                ("Videos", "*.mp4 *.mov *.avi *.wmv *.mkv *.m4v"),
                ("All Files", "*.*"),
            ],
        )
        if path:
            self.open_path(path)

    def toggle_pause(self):
        self.paused = not self.paused
        self.audio.set_paused(self.paused)
        self.play_btn.configure(text="▶" if self.paused else "⏸")
        self.last_wall = time.perf_counter()
        self._update_status()

    def toggle_mute(self):
        self.muted_pref = not self.audio.toggle_mute(self.t)
        self._sync_mute_btn()
        self._update_status()

    def _current_image(self) -> Image.Image:
        im, gs = render_art_frame(
            self.clip.frame_at(self.t),
            self.t,
            mode=self.mode_var.get(),
            cols=int(self.cols_var.get()),
            fx=self.fx_var.get(),
            loop_sec=max(self.clip.duration, 1.0),
            is_still=self.clip.is_still,
            max_px_w=self.max_px_w,
            max_px_h=self.max_px_h,
            ramp=self.ramp_var.get(),
            energy=self.clip.energy_at(self.t),
            letterbox=bool(self.letterbox_var.get()),
        )
        self.grid_size = gs
        return im

    def save_png(self):
        if self.clip is None:
            return
        stem = os.path.splitext(os.path.basename(self.clip.source_path))[0]
        out = filedialog.asksaveasfilename(
            defaultextension=".png",
            initialfile=f"{stem}_{self.mode_var.get()}.png",
            filetypes=[("PNG Image", "*.png")],
        )
        if out:
            self._current_image().save(out)
            self.status.configure(text=f"Saved PNG: {out}")

    def save_txt(self):
        if self.clip is None:
            return
        stem = os.path.splitext(os.path.basename(self.clip.source_path))[0]
        out = filedialog.asksaveasfilename(
            defaultextension=".txt",
            initialfile=f"{stem}_ascii.txt",
            filetypes=[("ASCII Text", "*.txt")],
        )
        if out:
            txt = frame_to_ascii_text(self.clip.frame_at(self.t), cols=int(self.cols_var.get()), ramp=self.ramp_var.get())
            with open(out, "w", encoding="utf-8") as f:
                f.write(txt)
            self.status.configure(text=f"Saved ASCII TXT: {out}")

    def save_animation(self):
        if self.clip is None or self.exporting:
            return
        stem = os.path.splitext(os.path.basename(self.clip.source_path))[0]
        out = filedialog.asksaveasfilename(
            defaultextension=".webp",
            initialfile=f"{stem}_{self.mode_var.get()}_{self.fx_var.get()}.webp",
            filetypes=[("Animated WebP (24-bit True Color)", "*.webp"), ("Animated GIF", "*.gif")],
        )
        if not out:
            return
        self.exporting = True
        clip = self.clip
        opts = dict(
            mode=self.mode_var.get(), cols=int(self.cols_var.get()), fx=self.fx_var.get(),
            ramp=self.ramp_var.get(), letterbox=bool(self.letterbox_var.get()),
        )

        def worker():
            try:
                def on_prog(done, total):
                    self.root.after(0, lambda: self.status.configure(text=f"Exporting animation {done}/{total} frames ..."))
                _, cnt = export_animation(clip, out, progress_cb=on_prog, **opts)
                self.root.after(0, lambda: self.status.configure(text=f"Exported ({cnt} frames): {out}"))
            except Exception as exc:
                self.root.after(0, lambda: messagebox.showerror("Export Error", str(exc)))
            finally:
                self.exporting = False

        threading.Thread(target=worker, daemon=True).start()

    def _update_status(self):
        if self.clip is None or self.loading or self.exporting:
            return
        name = os.path.basename(self.clip.source_path)
        mode_lbl = MODE_LABELS.get(self.mode_var.get(), self.mode_var.get())
        aud = "♪" if (self.clip.audio_path and not self.audio.muted) else ("muted" if self.clip.audio_path else "no-audio")
        bar_s = " | 2.35:1" if self.letterbox_var.get() else ""
        p_str = " [PAUSED]" if self.paused else ""
        self.status.configure(
            text=f"{name}  |  {self.grid_size[0]}x{self.grid_size[1]} {mode_lbl}  |  fx:{self.fx_var.get()}{bar_s}  |  {self.fps_now} fps  |  [1-4] Style  [F] FX  [B] Bars  [M] {aud}{p_str}"
        )

    def _tick(self):
        t_now = time.perf_counter()
        if self.clip is not None:
            if not self.paused and not self.scrubbing:
                pos_a = self.audio.position_sec()
                if pos_a is not None:
                    self.t = pos_a
                else:
                    self.t = (self.t + (t_now - self.last_wall)) % max(self.clip.duration, 1e-3)
            self.last_wall = t_now

            im = self._current_image()
            if self.photo is None or self.photo_size != im.size:
                self.photo = ImageTk.PhotoImage(im)
                self.photo_size = im.size
                self.canvas.configure(image=self.photo)
                self.canvas.image = self.photo
            else:
                self.photo.paste(im)

            if not self.scrubbing:
                self.scrub_var.set((self.t / max(self.clip.duration, 1e-3)) * 1000.0)
                self.time_lbl.configure(text=f"{_fmt_time(self.t)} / {_fmt_time(self.clip.duration)}")

            self.fps_cnt += 1
            if t_now - self.fps_t0 >= 0.5:
                self.fps_now = min(FPS_CAP, round(self.fps_cnt / (t_now - self.fps_t0)))
                self._update_status()
                self.fps_t0, self.fps_cnt = t_now, 0

        spent_ms = (time.perf_counter() - t_now) * 1000.0
        self.root.after(max(1, int(round(1000.0 / FPS_CAP - spent_ms))), self._tick)

    def close(self):
        self.audio.stop()
        if self.clip is not None:
            self.clip.close()
        self.root.destroy()

    def run(self):
        try:
            self._tick()
            self.root.mainloop()
        finally:
            self.audio.stop()
            if self.clip is not None:
                self.clip.close()


def run_cli_export(args):
    clip = load_media(args.input)
    try:
        out = args.export
        ext = os.path.splitext(out)[1].lower()
        if ext in (".gif", ".webp"):
            _, cnt = export_animation(
                clip, out, mode=args.mode, cols=args.cols, fx=args.fx,
                seconds=args.seconds, ramp=args.ramp, letterbox=args.letterbox,
            )
            print(f"Exported {ext.upper()[1:]} ({cnt} frames): {out}")
        elif ext == ".txt":
            txt = frame_to_ascii_text(clip.frame_at(args.time), cols=args.cols, ramp=args.ramp)
            with open(out, "w", encoding="utf-8") as f:
                f.write(txt)
            print(f"Exported ASCII TXT: {out}")
        else:
            im, gs = render_art_frame(
                clip.frame_at(args.time), args.time,
                mode=args.mode, cols=args.cols, fx=args.fx,
                loop_sec=max(clip.duration, 1.0), is_still=clip.is_still,
                ramp=args.ramp, energy=clip.energy_at(args.time), letterbox=args.letterbox,
            )
            im.save(out)
            print(f"Exported {gs[0]}x{gs[1]} ({im.size[0]}x{im.size[1]}px): {out}")
    finally:
        clip.close()


def self_check(sample_img: str | None = None, sample_vid: str | None = None):
    """Verify image & video decoding, all 4 modes, all 7 loop-seamless FX, audio energy & WebP/GIF/TXT export."""
    import tempfile

    clip_img = load_media(sample_img) if (sample_img and os.path.isfile(sample_img)) else _default_demo_clip()
    try:
        white_patch = np.full((32, 32, 3), 250, dtype=np.uint8)
        for m in MODES:
            t0 = time.perf_counter()
            im, gs = render_art_frame(
                clip_img.frame_at(1.2), 1.2, mode=m, cols=160, fx="cinematic",
                loop_sec=8.0, is_still=True, letterbox=(m == "hybrid"),
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            assert im.mode == "RGB" and im.size[0] >= 100 and im.size[1] >= 100, f"bad {m} image {im.size}"
            im_w, _ = render_art_frame(white_patch, 0.0, mode=m, cols=32, fx="none")
            w_arr = np.asarray(im_w, dtype=np.float32)
            assert float(w_arr.mean()) > 120.0 and float(np.ptp(w_arr.mean(axis=(0, 1)))) < 2.0, f"{m} highlight defect!"
            print(f"  [img:{m:6s}] grid={gs[0]}x{gs[1]} out={im.size[0]}x{im.size[1]} ({dt_ms:.1f} ms)")

        base_grid = resize_grid(clip_img.frame_at(0.0), cols=120)
        for fx in FX_PRESETS:
            f0 = apply_cinematic(base_grid, 0.0, fx=fx, loop_sec=8.0, is_still=True)
            f_mid = apply_cinematic(base_grid, 4.0, fx=fx, loop_sec=8.0, is_still=True)
            f_end = apply_cinematic(base_grid, 8.0, fx=fx, loop_sec=8.0, is_still=True)
            seam = float(np.mean(np.abs(f_end.astype(np.float32) - f0.astype(np.float32))))
            assert seam < 0.05, f"FX {fx} loop seam jump={seam:.3f}"
            if fx != "none":
                motion = float(np.mean(np.abs(f_mid.astype(np.float32) - f0.astype(np.float32))))
                assert motion > 1.0, f"FX {fx} has no visible motion ({motion:.2f})"
        print(f"  [fx-loop] all {len(FX_PRESETS)} cinematic FX presets verified seamless (seam < 0.05)")

        with tempfile.TemporaryDirectory(prefix="pixcheck_") as td:
            webp_p = os.path.join(td, "test.webp")
            gif_p = os.path.join(td, "test.gif")
            _, cnt_w = export_animation(clip_img, webp_p, mode="hybrid", cols=110, fx="rain", fps=12.0, seconds=1.2, max_px=480, letterbox=True)
            _, cnt_g = export_animation(clip_img, gif_p, mode="ascii", cols=100, fx="sakura", fps=10.0, seconds=1.2, max_px=480)
            assert os.path.getsize(webp_p) > 4096 and cnt_w >= 12, "invalid exported WebP"
            assert os.path.getsize(gif_p) > 4096 and cnt_g >= 12, "invalid exported GIF"
            txt = frame_to_ascii_text(clip_img.frame_at(0.0), cols=80)
            assert len(txt.splitlines()) >= 16, "invalid ASCII text"
            print(f"  [export ] WebP ok ({cnt_w}f, {os.path.getsize(webp_p) // 1024} KB), GIF ok ({cnt_g}f, {os.path.getsize(gif_p) // 1024} KB), TXT ok")
    finally:
        clip_img.close()

    if sample_vid and os.path.isfile(sample_vid):
        t0 = time.perf_counter()
        vclip = load_media(sample_vid, max_dim=240, max_frames=300)
        dt = time.perf_counter() - t0
        try:
            assert vclip.count >= 10 and not vclip.is_still, "video decode returned too few frames"
            diff = float(np.mean(np.abs(vclip.frame_at(vclip.duration * 0.5).astype(np.float32) - vclip.frame_at(0.0).astype(np.float32))))
            assert diff > 1.0, "video frames look identical"
            aud_info = "none"
            if vclip.audio_path:
                ch, sr, adur = verify_wav(vclip.audio_path)
                assert ch >= 1 and sr >= 8000 and adur > 0.5, "invalid extracted WAV"
                assert vclip.audio_env is not None and float(vclip.audio_env.max()) > 0.1, "audio envelope missing"
                aud_info = f"{ch}ch {sr}Hz {adur:.1f}s env={len(vclip.audio_env)}"
            im_v, gs_v = render_art_frame(
                vclip.frame_at(1.0), 1.0, mode="dot", cols=160, fx="rain",
                loop_sec=vclip.duration, energy=vclip.energy_at(1.0),
            )
            assert im_v.size[0] >= 200
            print(f"  [video  ] decoded {vclip.count}f ({vclip.width}x{vclip.height} @ {vclip.fps:.1f}fps) in {dt:.2f}s, audio={aud_info}, render={gs_v[0]}x{gs_v[1]}")
        finally:
            vclip.close()

    print("self_check ok")


def main():
    p = argparse.ArgumentParser(description="Python Pixel / Dot-Matrix / ASCII Art Animation Studio (Image & Video)")
    p.add_argument("input", nargs="?", help="Path to image (.png/.jpg/.gif/.webp) or video (.mp4/.mov/.avi/.mkv)")
    p.add_argument("--mode", choices=MODES, default="dot", help="Render style: dot, ascii, pixel, hybrid")
    p.add_argument("--fx", choices=FX_PRESETS, default="cinematic", help="Cinematic animation FX preset")
    p.add_argument("--cols", type=int, default=160, help="Horizontal art grid resolution (default 160)")
    p.add_argument("--ramp", choices=RAMP_CHOICES, default="fine", help="ASCII character density ramp")
    p.add_argument("--letterbox", action="store_true", help="Add 2.35:1 cinema letterbox matte bars")
    p.add_argument("--export", help="Headless export path (.webp, .gif, .png, or .txt)")
    p.add_argument("--seconds", type=float, default=None, help="Animation export duration in seconds")
    p.add_argument("--time", type=float, default=0.0, help="Timestamp in seconds for PNG/TXT export")
    p.add_argument("--mute", action="store_true", help="Start with audio muted")
    p.add_argument("--check", action="store_true", help="Run self-check suite")
    p.add_argument("--check-video", help="Optional video path for --check")
    args = p.parse_args()

    if args.check:
        self_check(sample_img=args.input, sample_vid=args.check_video)
        return

    if args.export:
        if not args.input:
            p.error("--export requires an input image or video path")
        run_cli_export(args)
        return

    PixelAsciiStudio(
        initial_path=args.input,
        mode=args.mode,
        fx=args.fx,
        cols=args.cols,
        ramp=args.ramp,
        letterbox=args.letterbox,
        muted=args.mute,
    ).run()


if __name__ == "__main__":
    main()
