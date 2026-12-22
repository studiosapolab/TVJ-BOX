# TVJ-BOX

Turn cheap ARM **TV boxes & SBCs** running Linux into standalone **live VJ / GLSL shader stations** controlled from any browser on your local network.

Built on **Python + GStreamer + EGL / OpenGL ES 2.0**, with branchless **GLSL ES 1.00** shaders tuned to stay fast even on modest GPUs like Mali-400 (Lima).

---

## Hardware Compatibility

| Hardware / Platform | Status | Notes |
|---------------------|--------|-------|
| **Rockchip RK3229 + Mali-400 (Lima)** *(MX9 4K reference box)* | ✅ **Tested** | Armbian mainline (kernel 6.18), `v4l2slh264dec` (`rkvdec`) + EGL/GLES2 zero-copy |
| **Other Rockchip** (RK3228, RK3318, RK3328, RK3399, RK3566, RK3588) | 🟡 **Expected to work / Untested** | Same GStreamer + V4L2/Lima/Panfrost stack |
| **Allwinner / Amlogic TV Boxes & SBCs** | 🟡 **Expected to work / Untested** | Works anywhere GStreamer + EGL/GLES2/X11 runs; decoder pipeline may need tuning (`v4l2h264dec` / `avdec_h264`) |
| **Raspberry Pi / x86 Linux** | 🟡 **Expected to work / Untested** | GLSL ES 1.00 shaders run on virtually any OpenGL ES 2.0+ GPU |

> Contributions and test reports from other boards are very welcome!

---

## What's Included

| Component | Description |
|-----------|-------------|
| `vj_server.py` | Lightweight web-controlled VJ server (projection warp/homography, decks, live settings, effects) |
| `vj_gst_renderer.py` | GStreamer 2-deck GPU renderer using `glvideomixer` + dynamic GLSL ES 1.00 uber-shader (`glshader`) + `glimagesink` |
| `shader-lab/` | Standalone live **Shader Lab** web UI (`:8090`) with **18 GLSL ES 1.00 effects** (`crt_vhs`, `datamosh`, `dither`, `droste`, `edge_neon`, `halftone`, `hexpixel`, `kaleido_tiles`, `lens`, `particles`, `plasma`, `polygonize`, `slit_scan`, `thermal`, `tunnel`, `voronoi_cells`, `waves`, `passthrough`) |
| `glsl/` | Core fragment shaders (`chroma`, `kaleido`, `mirror`, `posterize`) |
| `mx9_wifi_fallback.py` | Captive-portal Wi-Fi fallback hotspot if the box boots offline |
| `gl_effects_test.sh` | Quick CLI benchmark/test script for hardware-decoded video + GL effects |
| `docs/RK3229_INSTALL.md` | Original Armbian / Multitool / NAND flashing guide for the MX9 4K (RK3229) reference box |

---

## Quick Start

### 1. Shader Lab (standalone shader preview, port `8090`)
```bash
cd shader-lab
DISPLAY=:0 ./run.sh
```
Open `http://<box-ip>:8090` from any phone, tablet, or laptop on the same network.

Environment variables (optional):
- `DISPLAY` (default `:0`)
- `XAUTHORITY` (default `$HOME/.Xauthority`)
- `XDG_RUNTIME_DIR` (default `/tmp/runtime-$(id -un)`)
- `SHADER_LAB_PORT` (default `8090`)

### 2. Full VJ Server
```bash
python3 vj_server.py
```
Optional environment variables:
- `TVJ_GLSL_DIR` — override the shader directory (defaults to `./glsl` next to `vj_gst_renderer.py`)
- `TVJ_H264_DECODER` — force a specific GStreamer H.264 decoder (otherwise auto-detects `v4l2slh264dec` → `v4l2h264dec` → `avdec_h264`)

### Requirements (on Linux target)
- Python 3
- GStreamer 1.0 with `gi` bindings, GL plugins (`glupload`, `glcolorconvert`, `glshader`, `glvideomixer`, `glimagesink`)
- EGL / OpenGL ES 2.0 driver (e.g., Mesa **Lima** for Mali-400/450, **Panfrost** for newer Mali, etc.)
- X11 display running on `:0`
- Hardware H.264 decoder (`v4l2slh264dec` on Rockchip stateless V4L2; other boards may use `v4l2h264dec` or software `avdec_h264`)

---

## Audio-Reactive System

`vj_server.py` includes live **ALSA audio capture** (using a **webcam mic**, USB mic, or line-in as sound input) with real-time **BPM & beat detection**, falling back automatically to **timed random mode** when no reliable beat is detected.

- **Live webcam input:** Supports a connected webcam as a live video feed for real-time effects (including audio-driven `camera_reactive` opacity)
- **Playback modes:** `beat` (clip/effect switching on bar counts), `timed`, and `full`
- **Modulation sources:** `beat_pulse`, `bass`, `mid`, `high`, and `energy`
- **Extra reactive controls:** configurable `reactive_amount` (`0..1`), beat zoom `punch`, `camera_reactive` opacity, and configurable beat/bar intervals (`0`–`1024`)
- **Default per-effect audio mapping (`DEFAULT_EFFECT_AUDIO_MAP`):**

| Audio Source | Effects Mapped |
|--------------|----------------|
| `beat_pulse` | `mirror`, `invert` |
| `bass` | `kaleido`, `pixelate`, `glitch` |
| `mid` | `posterize`, `hue` |
| `high` | `edge`, `chroma` |
| `energy` | `saturate`, `glow`, `vignette`, `gradient` |

`shader-lab` also supports manual/live **BPM (`30`–`240`)** and **`pulse_amount` (`0.0`–`2.0`)** modulation for standalone shader testing.

---

## Docs
- [docs/RK3229_INSTALL.md](docs/RK3229_INSTALL.md) — Reference installation & flashing guide for RK3229 / MX9 4K boxes
- [PROJECT_STATUS_AND_DIRECTION.md](PROJECT_STATUS_AND_DIRECTION.md) — Architecture notes (zero-copy `DMA_DRM` vs Pygame) and roadmap
- [shader-lab/README.md](shader-lab/README.md) — Shader Lab architecture and shader list
