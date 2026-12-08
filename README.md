# Python Pixel & ASCII Art Engine

![Pixel & ASCII Art Engine Showcase](assets/demo_showcase.webp)

Real-time Python engine & interactive studio for turning **any image, video, or live webcam feed** into high-detail **Dot-Matrix LED**, **2×2 Shape-Matched Dual-Tone ASCII**, **Crisp Pixel Art**, **2×2 Pixel-ASCII Hybrid**, and **2×4 HD Braille Art** animations with loop-seamless **Cinematic FX** — with native **H.264 + AAC `.mp4`**, **24-bit `.webp`**, **Interactive `.html`**, **`.gif`**, **`.png`**, **`.txt`**, and **24-bit True-Color Terminal Player** using zero external binaries on Windows (and automatic `ffmpeg` fallback on Linux/macOS).

## Highlights

- **5 High-Detail Render Modes** (all running **31–101 FPS** @ `cols=160` with 3×3 Clarity pass & ACES filmic bloom roll-off):
  - `dot` — Luminance-preserving LED Dot-Matrix shader (`80 FPS`)
  - `ascii` — **2×2 Shape-Matched Dual-Tone ASCII** with precomputed glyph quadrant matching & **Sobel Directional Edges** (`|`, `-`, `/`, `\`) (`37 FPS`)
  - `pixel` — Crisp Pixel Art with smooth 4×4 ordered Bayer dithering & micro-pixel grid (`101 FPS`)
  - `hybrid` — Luminance-preserving **2×2 Pixel-ASCII Hybrid** fusing photographic sub-cells with glowing ASCII relief (`52 FPS`)
  - `braille` — **2×4 Sub-Pixel HD Braille Art** (`8×` geometric detail per cell via crisp analytic dot bank & Unicode `U+2800..U+28FF`) (`31.9 FPS`)
- **6 Curated 1-Click Presets**: `Cinema Dot`, `Sharp Edge ASCII`, `HD Braille`, `Cyber Rain Hybrid`, `GameBoy DMG`, `Kodachrome Retro`
- **7 Loop-Seamless Cinematic FX**: `cinematic`, `sakura`, `sunset`, `rain`, `neon`, `retro`, `none`
  - Pillow C MESH **2.5D depth-weighted parallax & organic breeze** for static photos
  - **Audio-reactive** bloom, volumetric rays & particle pulse synced to video soundtracks
  - Live **Sharpness**, **FX Intensity**, **Bloom**, **Speed (`0.25x`–`2.0x`)**, **Motion-Adaptive Anti-Flicker**, and **2.35:1 Cinema Bars** (`[B]`)
- **6 Retro & Cinematic Color Palettes**: `original`, `gameboy`, `phosphor`, `amber`, `noir`, `cyber` (`[P]`)
- **Interactive Studio, Terminal & Batch Workflows**:
  - **Drag & Drop** from Windows Explorer + **Before/After Split-Screen Compare** (`[C]`)
  - **Live Webcam Mode** (`[W]` / `--webcam`) & **24-Bit ANSI Terminal Player** (`--terminal`)
  - **Sharp 480px `memmap` video decoding** + **SHA-256 cached `MfEngine.dll`** (`~2x` faster cold start) + **Batch Folder Export** (`--batch`)
  - Zero-server **Interactive `.html` Showcase**, streaming **H.264 + AAC `.mp4`**, **24-bit `.webp`**, **`.gif`**, `.png`, and `.txt`

## Setup

```bash
pip install -r requirements.txt
```

## Usage

### Interactive Studio GUI
```bash
python pixel_ascii_studio.py
python pixel_ascii_studio.py "path/to/photo_or_video.mp4" --preset "HD Braille"
python pixel_ascii_studio.py --webcam --mode hybrid --fx rain
```

**Keyboard Shortcuts**: `1`–`5` Style · `F` Cycle FX · `P` Cycle Palette · `E` Edge ASCII · `B` Cinema Bars · `C` Split Compare · `W` Webcam · `Space` Pause · `M` Mute · `O` Open · `S` PNG · `G` Export · `Q`/`Esc` Quit

### Live 24-Bit Terminal Player
```bash
python pixel_ascii_studio.py "photo_or_video.mp4" --terminal --mode dot --fx cinematic
python pixel_ascii_studio.py --webcam --terminal --mode braille
```

### CLI Export & Batch Folder Processing
```bash
# Streaming H.264 + AAC MP4 video (preserves original audio + crisp bitrate scaling)
python pixel_ascii_studio.py video.mp4 --preset "Cinema Dot" --export out.mp4

# Standalone interactive HTML player (zero server, includes pause/grid/ASCII-TXT viewer)
python pixel_ascii_studio.py photo.jpg --preset "HD Braille" --export showcase.html --seconds 6

# Batch process an entire folder of images & videos
python pixel_ascii_studio.py --batch ./input_media --out-dir ./exports --ext .webp --preset "Sharp Edge ASCII"
```

### Portable Windows `.exe` & Self-Checks
```powershell
.\build_exe.ps1
python pixel_ascii_studio.py --check
python sakura_crossing.py --check
```
