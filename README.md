# Python Pixel & ASCII Art Engine

Real-time Python engine & interactive studio for turning **any image or video** into high-detail **Dot-Matrix LED**, **True-Color ASCII**, **Pixel Art**, and **Pixel-ASCII Hybrid** animations with loop-seamless **Cinematic FX** — using zero external binaries (no `ffmpeg` or `opencv` required on Windows).

## Features

- **4 High-Detail Render Modes** (with edge-preserving unsharp detail restoration):
  - `dot` — Luminance-preserving LED Dot-Matrix shader (60+ FPS via Pillow C pipeline)
  - `ascii` — Vectorized True-Color ASCII art with gamma-lifted monospace glyph atlas (`fine`, `classic`, `blocks`)
  - `pixel` — Crisp Pixel Art with smooth 4x4 ordered Bayer dithering & micro-pixel grid
  - `hybrid` — Photographic true-color cells fused with crisp luminous ASCII glyph relief
- **7 Loop-Seamless Cinematic Animation Presets**: `cinematic`, `sakura`, `sunset`, `rain`, `neon`, `retro`, `none`
  - 2.5D depth-weighted parallax & organic breeze motion for static images
  - Audio-reactive optical bloom, light rays, and particle energy synced to video audio beats
  - Optional 2.35:1 anamorphic **Cinema Bars** (`[B]` or `--letterbox`)
- **Native Windows Image & Video Decoder**:
  - Images: `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, animated `.gif`/`.webp` (EXIF-aware)
  - Videos: `.mp4`, `.mov`, `.avi`, `.wmv`, `.mkv` via built-in Windows Media Foundation + synced PCM audio playback via Windows MCI (non-blocking loader + interactive timeline scrubber)
- **Export**: 24-bit True-Color **Animated `.webp`**, optimized **Animated `.gif`**, crisp `.png`, and `.txt` ASCII art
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

**Keyboard Shortcuts**: `1`–`4` Style · `F` Cycle FX · `B` Cinema Bars · `Space` Pause/Resume · `M` Mute/Unmute · `O` Open File · `S` Save PNG · `G` Export WebP/GIF · `Q`/`Esc` Quit

### CLI Export (Headless)
```bash
python pixel_ascii_studio.py photo.jpg --mode hybrid --fx rain --cols 160 --letterbox --export out.webp --seconds 6
python pixel_ascii_studio.py video.mp4 --mode dot --fx sunset --cols 140 --export out.gif
python pixel_ascii_studio.py photo.jpg --mode ascii --ramp fine --cols 120 --export out.txt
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
