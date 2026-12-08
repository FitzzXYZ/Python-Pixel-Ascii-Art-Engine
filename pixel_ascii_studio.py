"""pixel_ascii_studio.py — Interactive & CLI Python Pixel / Dot-Matrix / ASCII Art Animation Studio."""

import argparse
import ctypes
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import numpy as np
from PIL import Image, ImageTk

from art_engine import (
    FX_PRESETS,
    MODES,
    apply_cinematic,
    export_gif,
    frame_to_ascii_text,
    render_art_frame,
    resize_grid,
)
from media_io import AudioPlayer, MediaClip, load_media, verify_wav

FPS_CAP = 30
COLS_CHOICES = (80, 120, 160, 200)
MODE_LABELS = {"dot": "Dot-Matrix", "ascii": "ASCII", "pixel": "Pixel", "hybrid": "Hybrid"}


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
                 cols: int = 160, muted: bool = False):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        self.root = tk.Tk()
        self.root.title("Pixel & ASCII Art Animation Studio")
        self.root.configure(bg="#090b0f")

        scr_w = self.root.winfo_screenwidth()
        scr_h = self.root.winfo_screenheight()
        self.max_px_w = max(560, min(1180, scr_w - 140))
        self.max_px_h = max(420, min(780, scr_h - 180))

        self.mode_var = tk.StringVar(value=mode if mode in MODES else "dot")
        self.fx_var = tk.StringVar(value=fx if fx in FX_PRESETS else "cinematic")
        self.cols_var = tk.IntVar(value=cols)

        self.clip: MediaClip | None = None
        self.audio = AudioPlayer(None, muted=muted)
        self.muted_pref = muted
        self.paused = False
        self.exporting = False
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
            self.open_path(initial_path)
        else:
            self._set_clip(_default_demo_clip())

    def _build_ui(self):
        bar = tk.Frame(self.root, bg="#11151d", padx=10, pady=6)
        bar.pack(fill="x")

        btn_cfg = dict(bg="#1f2735", fg="#e6ecf5", activebackground="#2f3b50", activeforeground="#ffffff",
                       relief="flat", bd=0, padx=10, pady=4, font=("Segoe UI", 9, "bold"), cursor="hand2")
        lbl_cfg = dict(bg="#11151d", fg="#94a0b8", font=("Segoe UI", 9))

        tk.Button(bar, text="Open Image / Video", command=self.pick_file, **btn_cfg).pack(side="left", padx=(0, 10))

        tk.Label(bar, text="Style:", **lbl_cfg).pack(side="left", padx=(2, 4))
        self._style_menu = tk.OptionMenu(bar, self.mode_var, *MODES, command=lambda _: self._on_param_change())
        self._style_menu.configure(bg="#1a212e", fg="#e6ecf5", highlightthickness=0, relief="flat", font=("Segoe UI", 9))
        self._style_menu["menu"].configure(bg="#1a212e", fg="#e6ecf5")
        self._style_menu.pack(side="left", padx=(0, 8))

        tk.Label(bar, text="Cinematic FX:", **lbl_cfg).pack(side="left", padx=(2, 4))
        self._fx_menu = tk.OptionMenu(bar, self.fx_var, *FX_PRESETS, command=lambda _: self._on_param_change())
        self._fx_menu.configure(bg="#1a212e", fg="#e6ecf5", highlightthickness=0, relief="flat", font=("Segoe UI", 9))
        self._fx_menu["menu"].configure(bg="#1a212e", fg="#e6ecf5")
        self._fx_menu.pack(side="left", padx=(0, 8))

        tk.Label(bar, text="Detail:", **lbl_cfg).pack(side="left", padx=(2, 4))
        self._cols_menu = tk.OptionMenu(bar, self.cols_var, *COLS_CHOICES, command=lambda _: self._on_param_change())
        self._cols_menu.configure(bg="#1a212e", fg="#e6ecf5", highlightthickness=0, relief="flat", font=("Segoe UI", 9))
        self._cols_menu["menu"].configure(bg="#1a212e", fg="#e6ecf5")
        self._cols_menu.pack(side="left", padx=(0, 12))

        tk.Button(bar, text="Export GIF", command=self.save_gif, **btn_cfg).pack(side="right", padx=(6, 0))
        tk.Button(bar, text="Export PNG", command=self.save_png, **btn_cfg).pack(side="right", padx=(6, 0))
        tk.Button(bar, text="Export TXT", command=self.save_txt, **btn_cfg).pack(side="right")

        self.canvas_wrap = tk.Frame(self.root, bg="#090b0f", padx=8, pady=6)
        self.canvas_wrap.pack(expand=True, fill="both")
        self.canvas = tk.Label(self.canvas_wrap, bg="#090b0f", bd=0, highlightthickness=0)
        self.canvas.pack(expand=True)

        self.status = tk.Label(
            self.root, text="Loading...", anchor="w", padx=10, pady=4,
            bg="#0d1017", fg="#9aa4b8", font=("Consolas", 9),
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
        self.root.bind("s", lambda _: self.save_png())
        self.root.bind("g", lambda _: self.save_gif())

    def _set_mode(self, m: str):
        self.mode_var.set(m)
        self._on_param_change()

    def _cycle_fx(self):
        cur = self.fx_var.get()
        nxt = FX_PRESETS[(FX_PRESETS.index(cur) + 1) % len(FX_PRESETS)]
        self.fx_var.set(nxt)
        self._on_param_change()

    def _on_param_change(self):
        self._update_status()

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
        name = os.path.basename(new_clip.source_path)
        self.root.title(f"Pixel & ASCII Art Studio — {name}")
        self._update_status()

    def open_path(self, path: str):
        self.status.configure(text=f"Decoding {os.path.basename(path)} ...")
        self.root.update_idletasks()
        try:
            clip = load_media(path)
            self._set_clip(clip)
        except Exception as exc:
            messagebox.showerror("Load Error", str(exc))
            if self.clip is None:
                self._set_clip(_default_demo_clip())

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
        self.last_wall = time.perf_counter()
        self._update_status()

    def toggle_mute(self):
        self.muted_pref = not self.audio.toggle_mute(self.t)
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
            txt = frame_to_ascii_text(self.clip.frame_at(self.t), cols=int(self.cols_var.get()))
            with open(out, "w", encoding="utf-8") as f:
                f.write(txt)
            self.status.configure(text=f"Saved ASCII TXT: {out}")

    def save_gif(self):
        if self.clip is None or self.exporting:
            return
        stem = os.path.splitext(os.path.basename(self.clip.source_path))[0]
        out = filedialog.asksaveasfilename(
            defaultextension=".gif",
            initialfile=f"{stem}_{self.mode_var.get()}_{self.fx_var.get()}.gif",
            filetypes=[("Animated GIF", "*.gif")],
        )
        if not out:
            return
        self.exporting = True
        clip, mode, cols, fx = self.clip, self.mode_var.get(), int(self.cols_var.get()), self.fx_var.get()

        def worker():
            try:
                def on_prog(done, total):
                    self.root.after(0, lambda: self.status.configure(text=f"Exporting GIF {done}/{total} frames ..."))
                _, cnt = export_gif(clip, out, mode=mode, cols=cols, fx=fx, progress_cb=on_prog)
                self.root.after(0, lambda: self.status.configure(text=f"Exported GIF ({cnt} frames): {out}"))
            except Exception as exc:
                self.root.after(0, lambda: messagebox.showerror("Export Error", str(exc)))
            finally:
                self.exporting = False

        threading.Thread(target=worker, daemon=True).start()

    def _update_status(self):
        if self.clip is None:
            return
        name = os.path.basename(self.clip.source_path)
        mode_lbl = MODE_LABELS.get(self.mode_var.get(), self.mode_var.get())
        aud = "♪" if (self.clip.audio_path and not self.audio.muted) else ("muted" if self.clip.audio_path else "no-audio")
        p_str = " [PAUSED]" if self.paused else ""
        self.status.configure(
            text=f"{name}  |  {self.grid_size[0]}x{self.grid_size[1]} {mode_lbl}  |  fx:{self.fx_var.get()}  |  {self.fps_now} fps  |  [1-4] Style  [F] FX  [Space] Pause  [M] {aud}{p_str}"
        )

    def _tick(self):
        t_now = time.perf_counter()
        if self.clip is not None:
            if not self.paused:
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

            self.fps_cnt += 1
            if t_now - self.fps_t0 >= 0.5:
                self.fps_now = min(FPS_CAP, round(self.fps_cnt / (t_now - self.fps_t0)))
                if not self.exporting:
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
        if ext == ".gif":
            _, cnt = export_gif(clip, out, mode=args.mode, cols=args.cols, fx=args.fx, seconds=args.seconds)
            print(f"Exported GIF ({cnt} frames): {out}")
        elif ext == ".txt":
            txt = frame_to_ascii_text(clip.frame_at(0.0), cols=args.cols)
            with open(out, "w", encoding="utf-8") as f:
                f.write(txt)
            print(f"Exported ASCII TXT: {out}")
        else:
            im, gs = render_art_frame(
                clip.frame_at(args.time), args.time,
                mode=args.mode, cols=args.cols, fx=args.fx,
                loop_sec=max(clip.duration, 1.0), is_still=clip.is_still,
            )
            im.save(out)
            print(f"Exported {gs[0]}x{gs[1]} ({im.size[0]}x{im.size[1]}px): {out}")
    finally:
        clip.close()


def self_check(sample_img: str | None = None, sample_vid: str | None = None):
    """Verify image & video decoding, all 4 modes, loop-seamless cinematic FX, and GIF/PNG/TXT export."""
    import tempfile

    clip_img = load_media(sample_img) if (sample_img and os.path.isfile(sample_img)) else _default_demo_clip()
    try:
        # 1. All 4 styles + speed + bright-white non-overflow check on image
        white_patch = np.full((32, 32, 3), 250, dtype=np.uint8)
        for m in MODES:
            t0 = time.perf_counter()
            im, gs = render_art_frame(clip_img.frame_at(1.2), 1.2, mode=m, cols=160, fx="cinematic", loop_sec=8.0, is_still=True)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            assert im.mode == "RGB" and im.size[0] >= 100 and im.size[1] >= 100, f"bad {m} image {im.size}"
            im_w, _ = render_art_frame(white_patch, 0.0, mode=m, cols=32, fx="none")
            w_arr = np.asarray(im_w, dtype=np.float32)
            assert float(w_arr.mean()) > 110.0 and float(np.ptp(w_arr.mean(axis=(0, 1)))) < 2.0, f"{m} white highlight defect!"
            print(f"  [img:{m:6s}] grid={gs[0]}x{gs[1]} out={im.size[0]}x{im.size[1]} ({dt_ms:.1f} ms)")

        # 2. All cinematic FX loop-seam continuity check on still image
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
        print("  [fx-loop] all 5 cinematic FX presets verified seamless (seam < 0.05)")

        # 3. GIF + TXT export verification
        with tempfile.TemporaryDirectory(prefix="pixcheck_") as td:
            gif_p = os.path.join(td, "test.gif")
            _, cnt = export_gif(clip_img, gif_p, mode="ascii", cols=100, fx="sakura", fps=10.0, seconds=1.5, max_px=480)
            assert os.path.getsize(gif_p) > 4096 and cnt >= 12, "invalid exported GIF"
            txt = frame_to_ascii_text(clip_img.frame_at(0.0), cols=80)
            assert len(txt.splitlines()) >= 16, "invalid ASCII text"
            print(f"  [export ] GIF ok ({cnt} frames, {os.path.getsize(gif_p) // 1024} KB), TXT ok ({len(txt.splitlines())} lines)")
    finally:
        clip_img.close()

    # 4. Real video + audio decode check if provided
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
                aud_info = f"{ch}ch {sr}Hz {adur:.1f}s"
            im_v, gs_v = render_art_frame(vclip.frame_at(1.0), 1.0, mode="dot", cols=160, fx="cinematic", loop_sec=vclip.duration)
            assert im_v.size[0] >= 200
            print(f"  [video  ] decoded {vclip.count} frames ({vclip.width}x{vclip.height} @ {vclip.fps:.1f}fps) in {dt:.2f}s, audio={aud_info}, render={gs_v[0]}x{gs_v[1]}")
        finally:
            vclip.close()

    print("self_check ok")


def main():
    p = argparse.ArgumentParser(description="Python Pixel / Dot-Matrix / ASCII Art Animation Studio (Image & Video)")
    p.add_argument("input", nargs="?", help="Path to image (.png/.jpg/.gif/.webp) or video (.mp4/.mov/.avi/.mkv)")
    p.add_argument("--mode", choices=MODES, default="dot", help="Render style: dot, ascii, pixel, hybrid")
    p.add_argument("--fx", choices=FX_PRESETS, default="cinematic", help="Cinematic animation FX preset")
    p.add_argument("--cols", type=int, default=160, help="Horizontal art grid resolution (default 160)")
    p.add_argument("--export", help="Headless export path (.gif, .png, or .txt)")
    p.add_argument("--seconds", type=float, default=None, help="GIF export duration in seconds")
    p.add_argument("--time", type=float, default=0.0, help="Timestamp in seconds for PNG export")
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
        muted=args.mute,
    ).run()


if __name__ == "__main__":
    main()
