# Python Pixel & ASCII Art Engine

Real-time Python engine & interactive studio for turning **any image or video** into high-detail **Dot-Matrix LED**, **True-Color ASCII**, **Pixel Art**, and **Pixel-ASCII Hybrid** animations with loop-seamless **Cinematic FX** — using zero external binaries (no `ffmpeg` or `opencv` required on Windows).

## Features

- **4 High-Detail Render Modes**:
  - `dot` — Luminance-preserving LED Dot-Matrix shader (60+ FPS via Pillow C pipeline)
  - `ascii` — Vectorized True-Color ASCII art using a pre-rasterized monospace glyph atlas
  - `pixel` — High-detail Pixel Art with gentle quantization, ordered dither & micro-grid
  - `hybrid` — Near-original pixel fidelity fused with luminous ASCII micro-texture
- **5 Seamless Cinematic Animation Presets**: `cinematic`, `sakura`, `sunset`, `neon`, `none` (adds parallax zoom/breeze motion to still photos, volumetric rays, optical bloom, lens flare & drifting bokeh particles)
- **Native Windows Image & Video Decoder**:
  - Images: `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, animated `.gif`/`.webp` (EXIF-aware)
  - Videos: `.mp4`, `.mov`, `.avi`, `.wmv`, `.mkv` via built-in Windows Media Foundation + synced PCM audio playback via Windows MCI
- **Export**: Looping animated `.gif`, crisp `.png` snapshot, and plain-text `.txt` ASCII art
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
```

**Keyboard Shortcuts**: `1`–`4` Style · `F` Cycle FX · `Space` Pause/Resume · `M` Mute/Unmute · `O` Open File · `S` Save PNG · `G` Export GIF · `Q`/`Esc` Quit

### CLI Export (Headless)
```bash
python pixel_ascii_studio.py photo.jpg --mode ascii --fx sakura --cols 160 --export out.gif --seconds 6
python pixel_ascii_studio.py video.mp4 --mode hybrid --fx sunset --cols 140 --export out.gif
python pixel_ascii_studio.py photo.jpg --mode ascii --cols 120 --export out.txt
```

### Kamakura Crossing Demo
```bash
python sakura_crossing.py
```

### Self-Check
```bash
python pixel_ascii_studio.py --check
python sakura_crossing.py --check
```
