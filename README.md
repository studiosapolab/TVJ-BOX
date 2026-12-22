# TVJ-BOX

Turn cheap ARM **TV boxes & SBCs** running Linux into standalone **live VJ / GLSL shader stations** controlled from any browser on your local network.

Built on **Python + GStreamer + EGL / OpenGL ES 2.0**, with branchless **GLSL ES 1.00** shaders tuned to stay fast even on modest GPUs like Mali-400 (Lima).

---

## Screenshots

### VJ Web Control UI (`:8080`)
![TVJ-BOX Web UI](docs/images/vj-ui.png)

### Live 4-Corner Projection Mapping / Warp
![4-Corner Projection Warp](proj_warp.png)

### Shader Lab *(WIP)* (`:8090`)
![Shader Lab UI](docs/images/shader-lab-ui.png)

---

## Hardware Compatibility

| Hardware / Platform | Status | Notes |
|---------------------|--------|-------|
| **Rockchip RK3229 + Mali-400 (Lima)** *(MX9 4K reference box)* | ✅ **Tested** | Armbian mainline (kernel 6.18), `v4l2slh264dec` (`rkvdec`) + EGL/GLES2 zero-copy |
| **Other Rockchip** (RK3228, RK3318, RK3328, RK3399, RK3566, RK3588) | 🟡 **Expected to work / Untested** | Same GStreamer + V4L2/Lima/Panfrost stack |
| **Allwinner / Amlogic TV Boxes & SBCs** | 🟡 **Expected to work / Untested** | Works anywhere GStreamer + EGL/GLES2/X11 runs; auto-selects H.264 decoder |
| **Raspberry Pi / x86 Linux** | 🟡 **Expected to work / Untested** | GLSL ES 1.00 shaders run on virtually any OpenGL ES 2.0+ GPU |

> Contributions and test reports from other boards are very welcome!

---

## Features

### Rendering & Video Engine
- **GStreamer GPU pipeline** (`vj_gst_renderer.py`): `glvideomixer` + dynamic branchless **GLSL ES 1.00** uber-shader (`glshader`) + `glimagesink`.
- **Automatic H.264 decoder fallback:** `v4l2slh264dec` → `v4l2h264dec` → `avdec_h264` (override with `TVJ_H264_DECODER`).
- **Dual deck modes:** `smooth` (single-deck max fluidity) and `mix` (2-deck GPU crossfade with configurable duration).
- **4-corner projection mapping / homography warp** with interactive calibration mode (`projection_points`, `projection_calibration`).
- **Random clip start**, `contain`/`cover` fit, optional HDMI FPS overlay, and support for video + image formats (`.mp4`, `.mov`, `.mkv`, `.avi`, `.webm`, `.gif`, `.jpg`, `.png`, `.webp`, etc.).

### Audio-Reactive System
> **Hardware note:** Most TV boxes and SBCs don't have a built-in microphone, so audio-reactivity requires an external **USB mic**, **line-in**, or — **recommended** — a **USB webcam with an integrated mic** (which doubles as both your audio input and live video effect source).

- **Live ALSA audio capture** (`audio_source`: `auto | hw:C,D | demo | off`), with gain (`audio_gain`) and onset sensitivity (`beat_threshold`).
- **Real-time BPM & beat detection**, automatically falling back to **timed random mode** when no reliable beat is found (or run with the built-in `demo_bpm` clock).
- **Playback & beat sequencer modes:** `beat`, `timed`, and `full` with configurable intervals (`0`–`1024`) for `clip_beats`, `effect_beats`, `effect_duration_beats`, `seek_beats` (random cue jump), `repeat_beats` (loop back to cue point), and `effect_beat_action` (`random | toggle | cycle`).
- **Extras:** `reactive_amount` (`0..1`), beat zoom `punch`, and optional `strobe`.
- **Default per-effect audio mapping (`DEFAULT_EFFECT_AUDIO_MAP`):**

| Audio Source | Effects Mapped |
|--------------|----------------|
| `beat_pulse` | `mirror`, `invert` |
| `bass` | `kaleido`, `pixelate`, `glitch` |
| `mid` | `posterize`, `hue` |
| `high` | `edge`, `chroma` |
| `energy` | `saturate`, `glow`, `vignette`, `gradient` |

### Live Camera Input (USB Webcam & Phone Camera)
- **USB webcam** or **phone camera feed** over HTTPS (`:8443`, self-signed cert — no app required).
- **Display modes:** `off`, `overlay`, `pip`, `full`.
- **Blend modes:** `alpha`, `luma`, `thresh`, `xor`, `invert`, `diff` with live threshold and opacity (`camera_alpha`).
- **Audio-driven opacity** (`camera_reactive`) and live image controls: brightness, saturation, contrast, sharpness (V4L2 driver or software fallback).

### Real-Time Effects
- **VJ Server (13 effects + `none`):** `mirror`, `kaleido`, `posterize`, `invert`, `pixelate`, `edge` (classic/custom color), `glitch`, `hue`, `chroma`, `saturate`, `glow`, `vignette`, `gradient`.
- **Shader Lab *(WIP)* (`:8090`, 18 GLSL ES 1.00 effects):** standalone prototype (`crt_vhs`, `datamosh`, `dither`, `droste`, `edge_neon`, `halftone`, `hexpixel`, `kaleido_tiles`, `lens`, `particles`, `plasma`, `polygonize`, `slit_scan`, `thermal`, `tunnel`, `voronoi_cells`, `waves`, `passthrough`) with live uniform sliders and BPM (`30`–`240`) / `pulse_amount` (`0.0`–`2.0`).

### Built-in File Management, Media & Control
- **Browser upload** (`POST /api/upload`) with progress feedback and automatic queueing for background transcoding into `~/vj/media/clips/`.
- **Web UI clip management:** browse with lazy-loaded disk-cached `120×68` JPEG thumbnails (`GET /api/thumb`), live output preview (`GET /api/preview.jpg`), single **play / next / prev / shuffle / seek random**, **rescan**, and single or batch **delete** (`delete`, `delete_many`).
- **Media sources:** local `~/vj/media`, **USB hotplug rescan** (`/media/*`, `/run/media/*`, `/mnt/*`), and optional read-only Telegram bot media (`~/telegrammediabot/bot_media`).
- **Background FFmpeg transcoder** pinned to a configurable CPU core and `nice` level so uploads prepare without stalling live playback.
- **Web UI** on HTTP **`:8080`** and optional HTTPS **`:8443`** (for phone camera access).
- **Telegram command queue** support (`~/vj/vj_commands.jsonl`).
- **Wi-Fi fallback captive portal** (`mx9_wifi_fallback.py`) that spins up an AP if the box boots offline.

---

## Project Layout

| Path | Description |
|------|-------------|
| `vj_server.py` | Main web-controlled VJ server, ALSA beat engine, camera pipeline, transcoder, and API |
| `vj_gst_renderer.py` | GStreamer 2-deck GPU renderer, projection warp, uber-shader, and auto decoder selection |
| `shader-lab/` | *(WIP)* Standalone live Shader Lab web UI (`:8090`) and 18 GLSL ES 1.00 effects |
| `glsl/` | Core fragment shaders (`chroma`, `kaleido`, `mirror`, `posterize`) |
| `mx9_wifi_fallback.py` | Captive-portal Wi-Fi fallback hotspot |
| `gl_effects_test.sh` | CLI benchmark/test script for hardware-decoded video + GL effects |
| `docs/RK3229_INSTALL.md` | Armbian / Multitool / NAND flashing guide for the MX9 4K (RK3229) reference box |

---

## Quick Start

### 1. Shader Lab (standalone shader preview, port `8090`)
```bash
cd shader-lab
DISPLAY=:0 ./run.sh
```
Open `http://<box-ip>:8090` from any phone, tablet, or laptop on the same network.

Optional environment variables: `DISPLAY` (`:0`), `XAUTHORITY` (`$HOME/.Xauthority`), `XDG_RUNTIME_DIR` (`/tmp/runtime-$(id -un)`), `SHADER_LAB_PORT` (`8090`).

### 2. Full VJ Server
```bash
python3 vj_server.py
```
Open `http://<box-ip>:8080` (or `https://<box-ip>:8443` when using a phone camera).

Optional environment variables:
- `TVJ_GLSL_DIR` — override the shader directory (defaults to `./glsl` next to `vj_gst_renderer.py`)
- `TVJ_H264_DECODER` — force a specific GStreamer H.264 decoder (otherwise auto-detects `v4l2slh264dec` → `v4l2h264dec` → `avdec_h264`)

### Requirements (Linux target)
- Python 3, `numpy`, `opencv-python` (`cv2`)
- GStreamer 1.0 with `gi` bindings and GL plugins (`glupload`, `glcolorconvert`, `glshader`, `glvideomixer`, `glimagesink`)
- EGL / OpenGL ES 2.0 driver (e.g., Mesa **Lima** for Mali-400/450, **Panfrost** for newer Mali, etc.)
- X11 display running on `:0`
- Optional: `ffmpeg` (for background transcoding & thumbnails), ALSA capture device (webcam/USB mic or line-in), USB/phone webcam

---

## Roadmap / TODO
- [ ] **OSC control** (receive OSC messages to trigger clips, effects, BPM/beat sync, and parameters)
- [ ] **Multi-language UI (i18n)** (default UI is now English; Italian and community translations planned)
- [ ] Finish `shader-lab/` standalone UI and integrate additional shaders into `vj_server.py`
- [ ] Test & verify on non-RK3229 SBCs / TV boxes (Allwinner, Amlogic, Raspberry Pi, other Rockchip boards)

---

## Docs
- [docs/RK3229_INSTALL.md](docs/RK3229_INSTALL.md) — Reference installation & flashing guide for RK3229 / MX9 4K boxes
- [PROJECT_STATUS_AND_DIRECTION.md](PROJECT_STATUS_AND_DIRECTION.md) — Architecture notes (zero-copy `DMA_DRM` vs Pygame) and roadmap
- [shader-lab/README.md](shader-lab/README.md) — Shader Lab architecture and shader list
