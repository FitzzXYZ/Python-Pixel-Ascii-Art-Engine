# Python Pixel & ASCII Art Engine

![Pixel & ASCII Art Engine Showcase](assets/demo_showcase.webp)

Real-time Python engine & interactive studio for turning **any image, video, or live webcam feed** into high-detail **Dot-Matrix LED**, **Directional Edge True-Color ASCII**, **Pixel Art**, and **Pixel-ASCII Hybrid** animations with loop-seamless **Cinematic FX** — with native **H.264 + AAC `.mp4`**, **24-bit `.webp`**, **`.gif`**, **`.png`**, and **`.txt`** export using zero external binaries on Windows (and automatic `ffmpeg` fallback on Linux/macOS).

## Highlights

- **4 High-Detail Render Modes** (with 3x3 edge-preserving unsharp detail restoration):
  - `dot` — Luminance-preserving LED Dot-Matrix shader (60+ FPS via Pillow C pipeline)
  - `ascii` — Vectorized True-Color ASCII with gamma-lifted monospace glyph atlas (`fine`, `classic`, `blocks`) + **Sobel Directional Edge ASCII** (`|`, `-`, `/`, `\`)
  - `pixel` — Crisp Pixel Art with smooth 4x4 ordered Bayer dithering & micro-pixel grid
  - `hybrid` — Photographic true-color cells fused with glowing directional ASCII relief
- **7 Loop-Seamless Cinematic FX Presets**: `cinematic`, `sakura`, `sunset`, `rain`, `neon`, `retro`, `none`
  - 2.5D depth-weighted parallax & organic breeze animation for still photos
  - Audio-reactive bloom, volumetric rays & particle pulse synced to video soundtracks
  - Live **FX Intensity**, **Bloom**, **Speed (`0.25x`–`2.0x`)**, and **2.35:1 Cinema Bars** (`[B]`)
- **6 Retro & Cinematic Color Palettes**: `original`, `gameboy`, `phosphor`, `amber`, `noir`, `cyber` (`[P]`)
- **Interactive Studio UX**:
  - **Drag & Drop** images or videos directly from Windows Explorer onto the window
  - **Before / After Split-Screen Compare** (`[C]` — click & drag divider right on the canvas)
  - **Live Webcam Mode** (`Webcam` button, `[W]`, or `--webcam` — native Windows Media Foundation capture, no OpenCV)
  - **Disk-backed `memmap` video streaming** (multi-minute videos with near-zero RAM & instant timeline scrubbing)
- **Zero-FFmpeg Export**: Streaming **H.264 + AAC `.mp4`** (16px macroblock-aligned with original video audio), **24-bit Animated `.webp`**, **Animated `.gif`**, `.png`, and `.txt`
- **Included Showcase**: `sakura_crossing.py` — standalone Kamakura railway crossing dot-matrix cinematic animation with synced audio

## Setup

```bash
pip install -r requirements.txt
```

## Usage

### Interactive Studio GUI
```bash
python pixel_ascii_studio.py
python pixel_ascii_studio.py "path/to/photo_or_video.mp4" --mode dot --fx cinematic --cols 160
python pixel_ascii_studio.py --webcam --mode hybrid --fx rain
```

**Keyboard Shortcuts**: `1`–`4` Style · `F` Cycle FX · `P` Cycle Palette · `E` Edge ASCII · `B` Cinema Bars · `C` Split Compare · `W` Live Webcam · `Space` Pause/Resume · `M` Mute · `O` Open · `S` PNG · `G` Export MP4/WebP/GIF · `Q`/`Esc` Quit

### CLI Export (Headless)
```bash
# H.264 + AAC MP4 video (with original audio if source is video)
python pixel_ascii_studio.py video.mp4 --mode dot --fx sunset --cols 160 --letterbox --export out.mp4

# 24-bit True-Color animated WebP from a still photo
python pixel_ascii_studio.py photo.jpg --mode hybrid --fx rain --cols 160 --letterbox --export out.webp --seconds 6

# Directional edge ASCII text art
python pixel_ascii_studio.py photo.jpg --mode ascii --ramp fine --cols 120 --export out.txt
```

### Build Portable Windows `.exe`
```powershell
.\build_exe.ps1
```
(Also built automatically via GitHub Actions in `.github/workflows/ci-and-release.yml` on tagged releases `v*` or manual dispatch.)

### Kamakura Crossing Demo & Self-Checks
```bash
python sakura_crossing.py
python pixel_ascii_studio.py --check
python sakura_crossing.py --check
```
