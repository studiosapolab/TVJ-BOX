#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MX9 VJ Server - ultralight VJ for RK3229 (armhf, Buster, py3.7).
Display: pygame on :0 (HDMI). Control: web UI (:8080) + Telegram command queue file.
Audio analysis: ALSA capture (USB mic / webcam mic) with BPM/beat detection,
fallback to timed random mode when no reliable beat is found.
Media: ~/vj/media + USB mounts (hotplug rescan) + telegram bot_media (read-only).
Only stdlib + cv2 3.2 / pygame 1.9 / numpy 1.16 already on the box.
"""
from __future__ import annotations

import faulthandler
import glob
import hashlib
import html
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
import copy


BASE_DIR = os.path.expanduser("~/vj")
MEDIA_DIR = os.path.join(BASE_DIR, "media")
IMPORT_DIR = os.path.join(BASE_DIR, "incoming")
TRANSCODE_OUT_DIR = os.path.join(MEDIA_DIR, "clips")
TRANSCODE_LOG = os.path.join(BASE_DIR, "transcode_ffmpeg.log")
PHONE_FRAME_PATH = os.path.join(BASE_DIR, "phone_frame.jpg")
CERT_PATH = os.path.join(BASE_DIR, "cert.pem")
KEY_PATH = os.path.join(BASE_DIR, "key.pem")
BOT_MEDIA_DIR = os.path.expanduser("~/telegrammediabot/bot_media")
SETTINGS_PATH = os.path.join(BASE_DIR, "vj_settings.json")
STATE_PATH = os.path.join(BASE_DIR, "vj_state.json")
CMD_QUEUE_PATH = os.path.join(BASE_DIR, "vj_commands.jsonl")
PREVIEW_TMP = os.path.join(BASE_DIR, "preview.jpg")
THUMB_DIR = os.path.join(BASE_DIR, "thumbs")
_THUMB_LOCK = threading.Lock()


def get_or_make_thumb(path):
    """Genera/legge una thumbnail 120x68 JPEG in cache su disco (CPU 3, nice 15, ~3KB)."""
    if not path or not os.path.isfile(path):
        return None
    try:
        mt = int(os.path.getmtime(path))
    except OSError:
        return None
    key = hashlib.md5(("%s:%d" % (path, mt)).encode("utf-8", "ignore")).hexdigest()[:16] + ".jpg"
    tpath = os.path.join(THUMB_DIR, key)
    if os.path.isfile(tpath):
        try:
            with open(tpath, "rb") as f:
                return f.read()
        except OSError:
            pass
    with _THUMB_LOCK:
        if os.path.isfile(tpath):
            try:
                with open(tpath, "rb") as f:
                    return f.read()
            except OSError:
                pass
        os.makedirs(THUMB_DIR, exist_ok=True)
        tmp = tpath + ".tmp.jpg"
        ext = os.path.splitext(path)[1].lower()
        if ext in IMAGE_EXTS:
            img = cv2.imread(path, cv2.IMREAD_COLOR)
            if img is not None:
                thumb = cover_resize(img, 120, 68)
                ok, enc = cv2.imencode(".jpg", thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
                if ok:
                    with open(tmp, "wb") as f:
                        f.write(enc.tobytes())
                    os.replace(tmp, tpath)
                    return enc.tobytes()
            return None
        prefix = []
        if shutil.which("nice"):
            prefix += ["nice", "-n", "15"]
        if shutil.which("taskset"):
            prefix += ["taskset", "-c", "3"]
        best_tmp = None
        best_score = -1.0
        for ss in ("2", "5", "1", "0.5", "10", "0"):
            cand = tpath + ".cand.jpg"
            cmd = prefix + [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", ss, "-i", path, "-vframes", "1",
                "-vf", "scale=120:68:force_original_aspect_ratio=increase,crop=120:68",
                "-q:v", "6", cand,
            ]
            try:
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12)
                if os.path.isfile(cand) and os.path.getsize(cand) > 200:
                    img = cv2.imread(cand, cv2.IMREAD_COLOR)
                    if img is not None:
                        mean_v = float(img.mean())
                        max_v = int(img.max())
                        if mean_v > 22.0 and max_v > 45:
                            os.replace(cand, tpath)
                            if best_tmp and os.path.isfile(best_tmp):
                                try:
                                    os.remove(best_tmp)
                                except OSError:
                                    pass
                            with open(tpath, "rb") as f:
                                return f.read()
                        score = mean_v + max_v * 0.1
                        if score > best_score:
                            best_score = score
                            os.replace(cand, tmp)
                            best_tmp = tmp
                        else:
                            os.remove(cand)
            except Exception:
                try:
                    if os.path.isfile(cand):
                        os.remove(cand)
                except OSError:
                    pass
        if best_tmp and os.path.isfile(best_tmp):
            try:
                os.replace(best_tmp, tpath)
                with open(tpath, "rb") as f:
                    return f.read()
            except Exception:
                pass
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return None

VIDEO_EXTS = {
    ".mp4", ".mov", ".mkv", ".avi", ".webm", ".mpg", ".mpeg", ".m4v", ".gif",
    ".3gp", ".3g2", ".wmv", ".flv", ".ts", ".m2ts", ".mts", ".ogv", ".asf",
    ".vob", ".divx", ".f4v",
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
ALL_EXTS = VIDEO_EXTS | IMAGE_EXTS

EFFECTS = ["none", "mirror", "kaleido", "posterize", "invert", "pixelate",
           "edge", "glitch", "hue", "chroma", "saturate", "glow", "vignette", "gradient"]
SOFT_EFFECTS = ["none", "mirror", "hue", "posterize", "saturate", "glow", "vignette", "gradient"]
MODES = ["beat", "timed", "full"]


def normalize_mode(mode):
    """Return a supported playback mode, migrating the removed modes.

    ``shuffle`` was effectively the same timed/random playback, while
    ``ambient`` was a long, sequential playback mode; map them to the two
    closest supported behaviours instead of silently falling back to beat.
    """
    mode = str(mode or "beat")
    if mode == "shuffle":
        return "timed"
    if mode == "ambient":
        return "full"
    return mode if mode in MODES else "beat"

DEFAULT_EFFECT_AUDIO_MAP = {
    "none":      {"source": "none",       "base": 0.0,  "amount": 0.0},
    "mirror":    {"source": "beat_pulse", "base": 0.30, "amount": 0.70},
    "kaleido":   {"source": "bass",       "base": 0.25, "amount": 0.85},
    "posterize": {"source": "mid",        "base": 0.25, "amount": 0.75},
    "invert":    {"source": "beat_pulse", "base": 0.05, "amount": 0.95},
    "pixelate":  {"source": "bass",       "base": 0.20, "amount": 0.85},
    "edge":      {"source": "high",       "base": 0.20, "amount": 0.80},
    "glitch":    {"source": "bass",       "base": 0.15, "amount": 0.95},
    "hue":       {"source": "mid",        "base": 0.25, "amount": 0.80},
    "chroma":    {"source": "high",       "base": 0.20, "amount": 0.85},
    "saturate":  {"source": "energy",     "base": 0.30, "amount": 0.80},
    "glow":      {"source": "energy",     "base": 0.25, "amount": 0.75},
    "vignette":  {"source": "energy",     "base": 0.35, "amount": 0.65},
    "gradient":  {"source": "energy",     "base": 0.65, "amount": 0.35},
}

BEAT_INTERVALS = (0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)
DEFAULT_EFFECT_PARAMS = {
    "mirror": {"axis": "x"},
    "kaleido": {"sectors": 6},
    "posterize": {"levels": 6},
    "pixelate": {"blocks": 36},
    "edge": {"threshold": 18, "gain": 8, "blend": 85, "style": "classic", "color": "#39eaff"},
    "glitch": {"speed": 1.0},
    "chroma": {"shift": 1.0},
}


def normalize_effect_params(raw):
    """Merge effect controls with safe defaults and clamp persisted/API values."""
    src = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(DEFAULT_EFFECT_PARAMS)
    for fx, cfg in src.items():
        if fx not in out or not isinstance(cfg, dict):
            continue
        out[fx].update({k: v for k, v in cfg.items() if k in out[fx]})
    def safe_int(value, default, low, high):
        try:
            value = int(float(value))
        except (TypeError, ValueError, OverflowError):
            value = default
        return int(min(high, max(low, value)))
    def safe_float(value, default, low, high):
        try:
            value = float(value)
        except (TypeError, ValueError, OverflowError):
            value = default
        return float(min(high, max(low, value)))
    p = out["mirror"]
    if p.get("axis") not in ("x", "xy"):
        p["axis"] = "x"
    p = out["kaleido"]
    p["sectors"] = safe_int(p.get("sectors"), 6, 3, 12)
    p = out["posterize"]
    p["levels"] = safe_int(p.get("levels"), 6, 2, 16)
    p = out["pixelate"]
    p["blocks"] = safe_int(p.get("blocks"), 36, 8, 100)
    p = out["edge"]
    p["threshold"] = safe_int(p.get("threshold"), 18, 0, 80)
    p["gain"] = safe_int(p.get("gain"), 8, 1, 20)
    p["blend"] = safe_int(p.get("blend"), 85, 0, 100)
    if p.get("style") not in ("classic", "tint", "neon"):
        p["style"] = "classic"
    color = str(p.get("color", "#39eaff") or "#39eaff").lower()
    p["color"] = color if re.match(r"^#[0-9a-f]{6}$", color) else "#39eaff"
    p = out["glitch"]
    p["speed"] = safe_float(p.get("speed"), 1.0, 0.25, 3.0)
    p = out["chroma"]
    p["shift"] = safe_float(p.get("shift"), 1.0, 0.1, 2.0)
    return out


def normalize_projection_points(raw):
    defaults = [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return defaults
    points = []
    for point in raw:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            return defaults
        try:
            x, y = float(point[0]), float(point[1])
            if not math.isfinite(x) or not math.isfinite(y): return defaults
            points.append([round(min(1.0, max(0.0, x)), 4), round(min(1.0, max(0.0, y)), 4)])
        except (TypeError, ValueError, OverflowError):
            return defaults
    return points

DEFAULT_SETTINGS = {
    "mode": "beat",              # beat | timed | full
    "effect": "none",
    "auto_effect": True,
    "effect_mode": "auto",       # auto = random rotation | fixed = chosen effect | off = no effect
    "reactive": True,            # modulate effect intensity with audio pulse/level
    "reactive_amount": 0.7,      # 0..1 how strongly audio drives the effect
    "intensity": 0.7,            # 0..1 base intensity
    "clip_seconds": 15,          # timed mode / max per clip
    "bars_per_clip": 8,          # beat mode
    "effect_bars": 2,            # beat mode: change effect every N bars
    "image_seconds": 8,
    "canvas_w": 512,    # render size tuned for Mali-400; output scales to display
    "canvas_h": 288,
    "fit": "contain",   # show the whole frame; choose cover to crop-fill the canvas
    "projection_points": [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0]],
    "projection_calibration": False,
    "fps_cap": 30,
    "fullscreen": True,
    "source": "clips",           # clips | camera (synced with camera_mode)
    "camera_mode": "off",        # off | overlay | pip | full
    "camera_input": "usb",       # usb | phone
    "camera_blend": "alpha",     # alpha | luma | thresh | xor | invert | diff
    "camera_threshold": 0.35,    # 0..1 live threshold for luma/thresh/xor/invert/diff
    "camera_reactive": False,    # modulate camera opacity with audio bass/beat
    "camera_pip": False,
    "camera_alpha": 0.5,         # 0..1 fullscreen GPU overlay transparency of camera over video
    "camera_index": 0,
    "camera_brightness": 127,    # 0..255 driver V4L2 (default 127)
    "camera_saturation": 127,    # 0..255 driver V4L2 (default 127)
    "camera_contrast": 127,      # 0..255 (127 = neutro; applicato via software se il driver non lo espone)
    "camera_sharpness": 127,     # 0..255 (127 = neutro; applicato via software se il driver non lo espone)
    "punch": True,               # beat zoom punch
    "strobe": False,             # subtle flash on beat (off by default)
    "video_audio": False,        # VLC audio of the playing clip
    "audio_source": "auto",      # auto | hw:C,D | demo | off
    "audio_gain": 4.0,
    "beat_threshold": 2.0,       # onset sensitivity multiplier (1.0..4.0)
    "demo_bpm": 120,
    "clip_beats": 16,            # beat mode: switch clip every N beats (0 disables)
    "effect_beats": 8,           # beat mode: trigger effect every N beats (0 disables)
    "effect_duration_beats": 0,  # 0 = keep until next change; otherwise reset after N beats
    "seek_beats": 0,             # beat mode: choose a new random point every N beats (0 disables)
    "repeat_beats": 0,           # beat mode: return to that same point every N beats (0 disables)
    "effect_beat_action": "random",  # random | toggle | cycle
    "enabled_effects": [e for e in EFFECTS if e != "none"],
    "effect_audio_map": {},      # per-effect {source, base, amount} overrides
    "effect_params": copy.deepcopy(DEFAULT_EFFECT_PARAMS),
    "gradient_color": "#ff2288", # target color for black->color gradient map effect
    "web_port": 8080,
    "web_port_https": 8443,
    "https_enabled": True,
    "scan_bot_media": True,
    "paused": False,
    "direct_write": True,        # write frames directly into screen buffer (vs frombuffer+blit)
    "transcode_enabled": True,   # background transcoder on a dedicated CPU
    "transcode_cpu": 3,
    "transcode_nice": 10,
    "renderer": "gstreamer",     # Mali-400 EGL zero-copy GPU renderer
    "crossfade_mode": "smooth",  # smooth (single-deck max fluidity) | mix (2-deck glvideomixer)
    "crossfade_seconds": 1.2,    # GPU crossfade duration between clips (in mix mode)
    "show_fps": True,            # lightweight X11 FPS overlay on HDMI output
    "random_start": True,        # start newly loaded clips at a random timestamp
}


def log(*a):
    print("[%s]" % time.strftime("%H:%M:%S"), *a, flush=True)


def load_settings():
    cfg = copy.deepcopy(DEFAULT_SETTINGS)
    raw = {}
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
            cfg.update(raw)
    except Exception:
        pass
    cfg["mode"] = normalize_mode(cfg.get("mode"))
    if "camera_mode" not in raw:
        if cfg.get("source") == "camera":
            cfg["camera_mode"] = "full"
        elif float(cfg.get("camera_alpha", 0.0) or 0.0) > 0.02:
            cfg["camera_mode"] = "overlay"
        elif cfg.get("camera_pip"):
            cfg["camera_mode"] = "pip"
        else:
            cfg["camera_mode"] = "off"
    if cfg.get("camera_mode") not in ("off", "overlay", "pip", "full"):
        cfg["camera_mode"] = "off"
    if cfg.get("camera_input") not in ("usb", "phone"):
        cfg["camera_input"] = "usb"
    for _ck in ("camera_brightness", "camera_saturation", "camera_contrast", "camera_sharpness"):
        try:
            cfg[_ck] = int(min(255, max(0, int(float(cfg.get(_ck, 127))))))
        except (TypeError, ValueError, OverflowError):
            cfg[_ck] = 127
    cfg["effect_params"] = normalize_effect_params(cfg.get("effect_params"))
    cfg["projection_points"] = normalize_projection_points(cfg.get("projection_points"))
    for key, default in (("clip_beats", 16), ("effect_beats", 8)):
        try:
            value = int(cfg.get(key, default) or 0)
        except (TypeError, ValueError):
            value = default
        cfg[key] = value if value in BEAT_INTERVALS else default
    try:
        duration = int(cfg.get("effect_duration_beats", 0) or 0)
    except (TypeError, ValueError):
        duration = 0
    cfg["effect_duration_beats"] = duration if duration in BEAT_INTERVALS else 0
    for key in ("seek_beats", "repeat_beats"):
        try:
            value = int(cfg.get(key, 0) or 0)
        except (TypeError, ValueError):
            value = 0
        cfg[key] = value if value in BEAT_INTERVALS else 0
    return cfg


_SETTINGS_LOCK = threading.Lock()


def save_settings(cfg):
    with _SETTINGS_LOCK:
        try:
            tmp = SETTINGS_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
            os.replace(tmp, SETTINGS_PATH)
        except Exception as exc:
            log("save_settings failed:", exc)


# ---------------------------------------------------------------- audio agent
class BeatAgent(threading.Thread):
    """Reads raw PCM from an ALSA capture device and tracks beats predictively:
    - 50%-overlap STFT (win=512, hop=256 -> 62.5 Hz, 16 ms resolution)
    - 6-band log-spaced SuperFlux onset envelope (sub/kick/lowmid/mid/pres/high)
    - Clarity-weighted vectorized multi-band autocorrelation + binary comb (L, 2L, 4L)
    - 16-bin cyclic beat timbre template + predictive PLL with breakdown coasting
    """

    WIN_N = 512
    HOP_N = 256
    SAMPLE_RATE = 16000.0
    HIST_MAX = 1024
    TBINS = 16
    BAND_SLICES = ((1, 4), (4, 8), (8, 17), (17, 38), (38, 85), (85, 192))
    BAND_LABELS = ("sub", "kick", "lowmid", "mid", "pres", "high")
    BEAT_TIMBRE_W = np.array([1.7, 1.5, 1.2, 0.9, 0.75, 0.45], dtype=np.float32)

    def __init__(self, vj):
        super().__init__(daemon=True)
        self.vj = vj
        self.level = 0.0
        self.energy = 0.0
        self.bass = 0.0
        self.mid = 0.0
        self.high = 0.0
        self.bpm = 0.0
        self.confidence = 0.0
        self.beat_pulse = 0.0
        self.beat_phase = 0.0
        self.pll_locked = False
        self.last_phase_err_ms = 0.0
        self.beat_count = 0
        self.bar_count = 0
        self.last_beat_t = 0.0
        self.source_label = "none"
        self.devices_cache = []
        self.flux_hz = self.SAMPLE_RATE / self.HOP_N  # 62.5 Hz
        self._spec_buf = np.zeros((self.HIST_MAX, 6), dtype=np.float32)
        self._time_buf = np.zeros(self.HIST_MAX, dtype=np.float64)
        self._hist_pos = 0
        self._hist_len = 0
        self._band_w = np.full(6, 1.0 / 6.0, dtype=np.float32)
        self._v6_cur = np.zeros(6, dtype=np.float32)
        self._prev_v6 = np.zeros(6, dtype=np.float32)
        self._tmpl = np.zeros((self.TBINS, 6), dtype=np.float32)
        self.active_band = "spec6"
        self.flux_window = deque(maxlen=96)   # ~1.5s rolling onset baseline
        self.flux_sum = 0.0
        self.flux_sumsq = 0.0
        self._win = np.hanning(self.WIN_N).astype(np.float32)
        self._reset_tracker()
        self._stop = threading.Event()
        self._proc = None

    def _reset_tracker(self):
        self._spec_buf.fill(0.0)
        self._time_buf.fill(0.0)
        self._hist_pos = 0
        self._hist_len = 0
        self._band_w.fill(1.0 / 6.0)
        self._v6_cur.fill(0.0)
        self._prev_v6.fill(0.0)
        self._tmpl.fill(0.0)
        self._tmpl_hits = 0
        self._tmpl_align_streak = 0
        self._tmpl_align_bin = -1
        self.active_band = "spec6"
        self.flux_window.clear()
        self.flux_sum = 0.0
        self.flux_sumsq = 0.0
        self._prev_loge = None
        self._prev_logmag = None
        self._prev2_logmag = None
        self._prev_flux = 0.0
        self._prev2_flux = 0.0
        self._prev_kick = 0.0
        self._prev2_kick = 0.0
        self._prev_mono = None
        self._last_bpm_mono = 0.0
        self._last_onset_mono = 0.0
        self._last_strong_mono = 0.0
        self._last_beat_mono = 0.0
        self._period = 0.5
        self._phase = 0.0
        self.beat_phase = 0.0
        self.pll_locked = False
        self.last_phase_err_ms = 0.0
        self.onset_flux = 0.0
        self.onset_mean = 0.0
        self.onset_std = 0.0
        self.onset_thr = 0.08
        self.onset_hit_seq = 0
        self._auto_thr_mul = 2.0
        self._hit_times = deque(maxlen=64)
        self._last_thr_adj_mono = 0.0
        self._bpm_cands = deque(maxlen=6)
        self._bpm_jump_streak = 0
        self._bpm_jump_ref = 0.0
        self._big_err_streak = 0
        self._last_err_sign = 0
        self._phase_match = 0.0
        self._ac_conf = 0.0
        self._tempo_coh = 0.0
        self._env_win_cache = {}
        self._ring = np.zeros(self.WIN_N, dtype=np.float32)
        self._ring_primed = False
        self._last_fallback_onset_mono = 0.0

    def stop(self):
        self._stop.set()
        try:
            if self._proc:
                self._proc.kill()
        except Exception:
            pass

    # -- device discovery -------------------------------------------------
    @staticmethod
    def capture_devices():
        devs = []
        try:
            out = subprocess.check_output(
                ["arecord", "-l"], stderr=subprocess.STDOUT, timeout=5
            ).decode("utf-8", "ignore")
        except Exception:
            return devs
        for line in out.splitlines():
            m = re.search(r"card\s+(\d+):\s+(\S+)\s+\[([^\]]+)\].*device\s+(\d+):", line)
            if m:
                devs.append((int(m.group(1)), int(m.group(4)), m.group(2)))
        return devs

    def pick_device(self, preferred="auto"):
        devs = self.capture_devices()
        self.devices_cache = [{"id": "hw:%d,%d" % (c, d), "label": lbl} for (c, d, lbl) in devs]
        if not devs:
            return None
        if preferred and preferred.startswith("hw:"):
            for (c, d, lbl) in devs:
                if ("hw:%d,%d" % (c, d)) == preferred:
                    return (c, d, lbl)
        def rank(d):
            name = (d[2] or "").lower()
            if "usb" in name or "camera" in name or "webcam" in name or "eyetoy" in name or "namtai" in name:
                return 0
            if name == "analog":
                return 2
            return 1
        devs.sort(key=rank)
        return devs[0]

    # -- BPM estimation (vectorized 6-band clarity-weighted periodicity + timbre template)
    def estimate_bpm(self, mono_now=None):
        if mono_now is None:
            mono_now = time.monotonic()
        n_h = self._hist_len
        if n_h < 180:
            return
        if n_h < self.HIST_MAX:
            ts = self._time_buf[:n_h]
            W_all = self._spec_buf[:n_h]
        else:
            p = self._hist_pos
            ts = np.concatenate((self._time_buf[p:], self._time_buf[:p]))
            W_all = np.concatenate((self._spec_buf[p:], self._spec_buf[:p]), axis=0)
        idx0 = int(np.searchsorted(ts, mono_now - 12.5))
        n_env = n_h - idx0
        if n_env < 180:
            return
        W = W_all[idx0:]

        active_mask = np.mean(W > 0.008, axis=0) >= 0.05
        if not np.any(active_mask):
            self._ac_conf = 0.0
            if self.pll_locked and self._last_strong_mono > 0 and (mono_now - self._last_strong_mono) <= 10.0:
                self.confidence = max(0.32, self.confidence * 0.95)
            else:
                self.confidence *= 0.72
                if self.confidence < 0.22:
                    self.pll_locked = False
            return
        stds = np.std(W, axis=0)
        valid = active_mask & (stds > 1e-4)
        if not np.any(valid):
            return

        w_h = self._env_win_cache.get(n_env)
        if w_h is None:
            w_h = np.hanning(n_env).astype(np.float32)
            self._env_win_cache[n_env] = w_h
        Wv = W[:, valid]
        Wn = (Wv - np.mean(Wv, axis=0, keepdims=True)) * w_h[:, None]
        nfft = 1 << (2 * n_env - 1).bit_length()
        spec = np.fft.rfft(Wn, n=nfft, axis=0)
        ac_mat = np.fft.irfft(spec * np.conjugate(spec), n=nfft, axis=0)[:n_env, :]
        denom = ac_mat[0, :]
        ok_d = denom > 1e-9
        if not np.any(ok_d):
            return
        ac_mat = ac_mat[:, ok_d] / denom[None, ok_d]
        valid_idx = np.flatnonzero(valid)[ok_d]

        fs = float(self.flux_hz)
        lo = max(12, int(fs * 60.0 / 230.0))
        hi = min(n_env - 2, int(fs * 60.0 / 44.0))
        if hi <= lo + 2:
            return

        n_lag = hi - lo + 1
        nb = ac_mat.shape[1]
        comb_mat = np.zeros((n_lag, nb), dtype=np.float32)
        for i, L in enumerate(range(lo, hi + 1)):
            # Pure binary harmonic comb (L, 2L, 4L): strongly rewards the true quarter-note
            # and full/half-bar periodicity, avoiding 3/4 / 4/3 false locks.
            s = ac_mat[L, :].copy()
            ws = 1.0
            if 2 * L < n_env:
                s += 0.85 * ac_mat[2 * L, :]
                ws += 0.85
            if 4 * L < n_env:
                s += 0.45 * ac_mat[4 * L, :]
                ws += 0.45
            comb_mat[i, :] = s / ws

        # Clarity weighting: noisy/flat bands auto-mute; rhythmic bands fuse constructively
        peaks_b = np.max(comb_mat, axis=0)
        meds_b = np.median(comb_mat, axis=0)
        stds_b = np.std(comb_mat, axis=0) + 1e-6
        zs_b = np.maximum(0.0, (peaks_b - meds_b) / stds_b)
        clarity_b = np.clip((peaks_b - 0.14) / 0.34, 0.0, 1.0) * np.clip((zs_b - 1.0) / 2.2, 0.0, 1.0)
        weights_b = (clarity_b ** 2) + 1e-4
        weights_norm = weights_b / float(np.sum(weights_b))

        bw = np.zeros(6, dtype=np.float32)
        bw[valid_idx] = weights_norm
        self._band_w = 0.65 * self._band_w + 0.35 * bw
        top_b = int(np.argmax(self._band_w))
        self.active_band = self.BAND_LABELS[top_b] if float(self._band_w[top_b]) >= 0.45 else "spec6"

        comb = comb_mat @ weights_norm
        ac_fused = ac_mat @ weights_norm

        # Gentle log-Gaussian prior centered at 120 BPM: elastic across ~50-215 BPM
        # while avoiding casual double-time locks (e.g. 224 instead of 112 BPM).
        lags = np.arange(lo, hi + 1, dtype=np.float32)
        bpms = 60.0 * fs / lags
        oct_dist = np.log2(bpms / 120.0)
        tempo_prior = np.exp(-0.5 * (oct_dist / 0.65) ** 2) * 0.22 + 0.78

        # Continuity prior when already locked (suppresses fill/breakdown jumps)
        if self.pll_locked and self.bpm > 0:
            cur = float(self.bpm)
            rel_main = np.abs(np.log2(bpms / cur))
            rel_half = np.abs(np.log2(bpms / (0.5 * cur)))
            rel_dbl = np.abs(np.log2(bpms / (2.0 * cur)))
            cont = (
                1.0
                + 0.24 * np.exp(-0.5 * (rel_main / 0.06) ** 2)
                + 0.06 * np.exp(-0.5 * (rel_half / 0.06) ** 2)
                + 0.06 * np.exp(-0.5 * (rel_dbl / 0.06) ** 2)
            )
        else:
            cont = 1.0

        raw_scored = comb * tempo_prior
        scored = raw_scored * cont
        idx = int(np.argmax(scored))
        raw_idx = int(np.argmax(raw_scored))

        med = float(np.median(raw_scored))
        mad_std = float(np.std(raw_scored)) + 1e-6
        raw_peak = float(raw_scored[raw_idx])
        z = max(0.0, (raw_peak - med) / mad_std)
        best_cl = float(np.max(clarity_b))
        peak_score = float(np.clip((raw_peak - 0.14) / 0.34, 0.0, 1.0))
        prom_score = float(np.clip((z - 1.1) / 2.2, 0.0, 1.0))
        ac_conf = peak_score * (0.45 + 0.55 * prom_score)
        if best_cl < 0.15:
            ac_conf *= 0.25
        elif best_cl > 0.65 and ac_conf < 0.85 * best_cl:
            ac_conf = max(ac_conf, 0.85 * best_cl)
        self._ac_conf = ac_conf
        if ac_conf >= 0.30 and self._tempo_coh >= 0.45:
            self._last_strong_mono = mono_now
        holding_break = (
            self.pll_locked
            and self._last_strong_mono > 0
            and (mono_now - self._last_strong_mono) <= 10.0
        )

        cand_idx = raw_idx if (self.pll_locked and float(raw_scored[raw_idx]) > float(raw_scored[idx]) * 1.18) else idx

        # Parabolic sub-lag refinement for ~0.1-0.3 BPM resolution
        if 0 < cand_idx < len(comb) - 1:
            y0, y1, y2 = float(comb[cand_idx - 1]), float(comb[cand_idx]), float(comb[cand_idx + 1])
            denom_p = y0 - 2.0 * y1 + y2
            delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom_p)) if abs(denom_p) > 1e-9 else 0.0
        else:
            delta = 0.0
        lag_cur = float(lo + cand_idx + delta)
        bpm_cand = float(60.0 * fs / lag_cur)

        # Harmonic octave-down disambiguation: prevent 8th-note hi-hats / bass-light audio
        # from doubling ~105-120 BPM into ~210-234 BPM, while keeping true high-BPM kicks.
        if bpm_cand > 165.0:
            lag_half = 2.0 * lag_cur
            if lo <= lag_half <= hi:
                comb_cur = float(comb[cand_idx])
                comb_half = float(np.interp(lag_half - lo, np.arange(len(comb), dtype=np.float32), comb))
                ac_idx = np.arange(len(ac_fused), dtype=np.float32)
                ac_cur = float(np.interp(lag_cur, ac_idx, ac_fused))
                ac_half = float(np.interp(lag_half, ac_idx, ac_fused))
                bass_light = (self.active_band in ("pres", "high") or self.bass < 0.14)
                if (
                    (bass_light and comb_half >= 0.76 * comb_cur)
                    or (ac_half >= 1.02 * ac_cur and comb_half >= 0.80 * comb_cur)
                    or (bpm_cand > 208.0 and comb_half >= 0.72 * comb_cur)
                ):
                    bpm_cand *= 0.5

        # Wide octave fold only at extremes (50-215 BPM lock natively without a range setting)
        if not self.pll_locked:
            while bpm_cand > 215.0:
                bpm_cand /= 2.0
            while bpm_cand < 50.0:
                bpm_cand *= 2.0

        # Track temporal coherence of recent BPM candidates
        self._bpm_cands.append(bpm_cand)
        if len(self._bpm_cands) >= 2:
            arr = np.array(self._bpm_cands, dtype=np.float32)
            med_b = float(np.median(arr))
            close = np.sum(np.abs(arr - med_b) <= 0.04 * med_b)
            self._tempo_coh = float(close) / float(len(arr))
        else:
            self._tempo_coh = 0.3

        # Hysteresis + smooth tempo updates (avoid jitter and false jumps on fills)
        if self.bpm <= 0 or not self.pll_locked:
            if len(self._bpm_cands) >= 3 and self._tempo_coh >= 0.5:
                med_b = float(np.median(self._bpm_cands))
                self.bpm = med_b
                self._period = 60.0 / med_b
            else:
                self.bpm = bpm_cand if self.bpm <= 0 else (0.65 * self.bpm + 0.35 * bpm_cand)
                self._period = 60.0 / max(40.0, self.bpm)
            self._bpm_jump_streak = 0
        else:
            rel_diff = abs(bpm_cand - self.bpm) / max(1.0, self.bpm)
            if rel_diff <= 0.045:
                self._bpm_jump_streak = 0
                new_bpm = 0.78 * self.bpm + 0.22 * bpm_cand
                self.bpm = new_bpm
                self._period = 60.0 / new_bpm
            else:
                # Ignore pure half/double-time octave flips when already locked on the same groove,
                # EXCEPT allow stepping down (0.5x) from a suspiciously high >170 BPM lock.
                is_half = abs(bpm_cand - 0.5 * self.bpm) / max(1.0, 0.5 * self.bpm) <= 0.06
                is_dbl = abs(bpm_cand - 2.0 * self.bpm) / max(1.0, 2.0 * self.bpm) <= 0.06
                if is_dbl or (is_half and self.bpm <= 170.0):
                    self._bpm_jump_streak = 0
                else:
                    if self._bpm_jump_ref > 0 and abs(bpm_cand - self._bpm_jump_ref) / max(1.0, self._bpm_jump_ref) <= 0.045:
                        self._bpm_jump_streak += 1
                        self._bpm_jump_ref = 0.5 * (self._bpm_jump_ref + bpm_cand)
                    else:
                        self._bpm_jump_streak = 1
                        self._bpm_jump_ref = bpm_cand
                    # Hold steady through breaks/fills; require stronger sustained evidence
                    # while inside the hold window, or relax after 10 s without re-lock.
                    need_streak = 5 if holding_break else 3
                    need_ac = 0.45 if holding_break else 0.28
                    if self._bpm_jump_streak >= need_streak and ac_conf >= need_ac:
                        log("beat tracker re-lock: %.1f -> %.1f BPM (%s)" % (self.bpm, self._bpm_jump_ref, self.active_band))
                        self.bpm = self._bpm_jump_ref
                        self._period = 60.0 / self.bpm
                        self._bpm_jump_streak = 0
                        self._big_err_streak = 0
                        self._last_strong_mono = mono_now
                        self._tmpl.fill(0.0)
                        self._tmpl_hits = 0
                        self._tmpl_align_streak = 0
                        self._tmpl_align_bin = -1
                        if self._last_onset_mono > 0 and self._period > 0.2:
                            self._phase = ((mono_now - self._last_onset_mono) / self._period) % 1.0
                            self.last_phase_err_ms = 0.0

        # Combined confidence: smooth & tolerant during breaks/stops once locked,
        # while still staying near 0 on noise/speech before a real lock exists.
        if self._ac_conf < 0.18:
            raw_conf = self._ac_conf * 0.5
        else:
            raw_conf = float(np.clip(0.62 * self._ac_conf + 0.22 * self._tempo_coh + 0.16 * self._phase_match, 0.0, 1.0))
        if mono_now - self._last_onset_mono > 10.0 and self._last_onset_mono > 0:
            raw_conf *= 0.65
        if self.pll_locked and raw_conf < self.confidence:
            if holding_break:
                # Hold rhythm confidently through short stops, breaks, vocals & fills
                self.confidence = max(0.32, 0.93 * self.confidence + 0.07 * raw_conf)
            else:
                # After 10 s without re-lock, glide down smoothly to allow searching new BPMs
                self.confidence = 0.78 * self.confidence + 0.22 * raw_conf
        else:
            self.confidence = raw_conf
        if not self.pll_locked and self.confidence >= 0.40 and self._tempo_coh >= 0.5 and self._ac_conf >= 0.25:
            self.pll_locked = True
            self._last_strong_mono = mono_now
            if self._last_onset_mono > 0 and self._period > 0.2:
                self._phase = ((mono_now - self._last_onset_mono) / self._period) % 1.0
                self._big_err_streak = 0
                self.last_phase_err_ms = 0.0
        elif self.pll_locked and self.confidence < 0.22 and not holding_break:
            self.pll_locked = False

        # Cyclic beat-pattern template alignment:
        # If a stronger downbeat timbre consistently sits off-beat (e.g. bin 8 = phase 0.5),
        # rotate phase so bin 0 locks to the kick/downbeat rather than an 8th-note hat.
        if self.pll_locked and self._tmpl_hits >= 16:
            sal = self._tmpl @ self.BEAT_TIMBRE_W
            sal_s = 0.25 * np.roll(sal, 1) + 0.5 * sal + 0.25 * np.roll(sal, -1)
            best_bin = int(np.argmax(sal_s))
            cur_sal = float(sal_s[0])
            best_sal = float(sal_s[best_bin])
            cdist = min(best_bin, self.TBINS - best_bin)
            if cdist >= 4 and best_sal > 1.25 * max(1e-5, cur_sal):
                if (
                    self._tmpl_align_bin >= 0
                    and min(abs(best_bin - self._tmpl_align_bin), self.TBINS - abs(best_bin - self._tmpl_align_bin)) <= 1
                ):
                    self._tmpl_align_streak += 1
                else:
                    self._tmpl_align_bin = best_bin
                    self._tmpl_align_streak = 1
                if self._tmpl_align_streak >= 2:
                    shift = float(best_bin) / float(self.TBINS)
                    self._phase = (self._phase - shift) % 1.0
                    self._tmpl = np.roll(self._tmpl, -best_bin, axis=0)
                    self._tmpl_align_streak = 0
                    self._tmpl_align_bin = -1
                    self._big_err_streak = 0
            else:
                self._tmpl_align_streak = 0
                self._tmpl_align_bin = -1

    def _emit_beat(self, mono_now):
        self._last_beat_mono = mono_now
        self.last_beat_t = time.time()
        self.beat_count += 1
        self.bar_count = self.beat_count // 4
        self.vj.on_beat(self.beat_count)

    def _process_hop(self, hop_i16, mono_now, gain, thr_mul):
        """Process one 256-sample hop (16 ms at 16 kHz) through the ring buffer,
        SuperFlux extractor, comb-filter BPM estimator, and predictive PLL."""
        hop = hop_i16.astype(np.float32) * (1.0 / 32768.0)
        # Slide 512-sample analysis window by 256 samples (50% overlap)
        self._ring[:-self.HOP_N] = self._ring[self.HOP_N:]
        self._ring[-self.HOP_N:] = hop
        if not self._ring_primed:
            self._ring_primed = True
            self._prev_mono = mono_now
            return

        # DC removal protects against cheap USB mic offset (e.g. EyeToy Namtai)
        x = self._ring - float(np.mean(self._ring))
        rms = float(np.sqrt(np.mean(x * x))) * gain
        self.level = 0.88 * self.level + 0.12 * min(rms, 1.0)
        self.energy = min(1.0, self.level)

        # 512-pt real FFT (16 kHz -> 31.25 Hz/bin)
        mag = np.abs(np.fft.rfft(x * self._win))
        spec = mag * (gain * 0.045)
        # UI bands: 62.5-250 Hz, 312.5-1969 Hz, 2-7 kHz
        b_raw = min(1.0, float(np.mean(spec[2:9])) * 1.1)
        m_raw = min(1.0, float(np.mean(spec[10:64])) * 1.4)
        h_raw = min(1.0, float(np.mean(spec[64:225])) * 2.2)
        self.bass = b_raw if b_raw > self.bass else (0.88 * self.bass + 0.12 * b_raw)
        self.mid = m_raw if m_raw > self.mid else (0.89 * self.mid + 0.11 * m_raw)
        self.high = h_raw if h_raw > self.high else (0.89 * self.high + 0.11 * h_raw)

        # Log-compressed magnitude for gain-robust SuperFlux onset detection (0..6 kHz bins)
        logmag = np.log1p(mag[:192] * (gain * 0.12))
        loge = float(np.log1p(rms * 20.0))
        if self._prev_logmag is None or self._prev_loge is None:
            self._prev_logmag = logmag
            self._prev2_logmag = logmag
            self._prev_loge = loge
            self._prev_mono = mono_now
            return

        # SuperFlux reference: max of 3-bin neighborhood from 2 hops ago (suppresses vibrato)
        ref = self._prev2_logmag.copy()
        ref[1:-1] = np.maximum(np.maximum(ref[:-2], ref[1:-1]), ref[2:])
        diff = np.maximum(0.0, logmag - ref)
        # 6 log-spaced spectral-change bands computed directly from diff (zero extra hop FFT)
        v6 = self._v6_cur
        for bi, (a, b) in enumerate(self.BAND_SLICES):
            v6[bi] = float(np.mean(diff[a:b]))
        self._prev2_logmag = self._prev_logmag
        self._prev_logmag = logmag
        self._prev_loge = loge

        active_audio = self.level >= 0.045
        coasting = (
            self.pll_locked
            and self.bpm > 0
            and self._last_onset_mono > 0
            and (mono_now - self._last_onset_mono) <= 12.0
        )

        # Write pre-allocated circular history buffer (zero heap churn)
        hp = self._hist_pos
        self._time_buf[hp] = mono_now
        if active_audio:
            self._spec_buf[hp] = v6
        else:
            self._spec_buf[hp] = 0.0
        self._hist_pos = (hp + 1) % self.HIST_MAX
        if self._hist_len < self.HIST_MAX:
            self._hist_len += 1

        # Clarity-weighted onset scalar for PLL peak-picking
        cur_lock = float(np.dot(v6, self._band_w)) * 4.5
        if len(self.flux_window) == self.flux_window.maxlen:
            old_f = self.flux_window.popleft()
            self.flux_sum -= old_f
            self.flux_sumsq -= old_f * old_f
        gated_lock = cur_lock if active_audio else 0.0
        self.flux_window.append(gated_lock)
        self.flux_sum += gated_lock
        self.flux_sumsq += gated_lock * gated_lock

        dt = (mono_now - self._prev_mono) if self._prev_mono is not None else (1.0 / self.flux_hz)
        self._prev_mono = mono_now
        dt = max(0.0, min(0.12, dt))

        # Advance predictive beat oscillator phase continuously & update 16-bin timbre template
        if self.bpm > 0 and self._period > 0.2:
            self._phase += dt / self._period
            if self._phase >= 1.0:
                self._phase %= 1.0
                if active_audio or coasting:
                    self._emit_beat(mono_now)
            if active_audio and (not self.pll_locked or self._ac_conf >= 0.25):
                tb = int(self._phase * self.TBINS) % self.TBINS
                self._tmpl[tb] = 0.96 * self._tmpl[tb] + 0.04 * v6
                self._tmpl_hits += 1

        # Automatic semi-realtime onset threshold multiplier (self-tunes in [1.1, 3.4])
        if active_audio and (mono_now - self._last_thr_adj_mono) >= 1.0:
            self._last_thr_adj_mono = mono_now
            while self._hit_times and (mono_now - self._hit_times[0]) > 6.0:
                self._hit_times.popleft()
            hits_6s = len(self._hit_times)
            rate_hz = hits_6s / 6.0
            if self.bpm > 0 and self.confidence >= 0.30:
                bps = self.bpm / 60.0
                lo_hz = max(0.6, 0.9 * bps)
                hi_hz = min(4.5, 1.8 * bps)
            else:
                lo_hz, hi_hz = 1.0, 3.2
            if rate_hz < lo_hz:
                self._auto_thr_mul = max(1.1, self._auto_thr_mul - 0.12)
            elif rate_hz > hi_hz:
                self._auto_thr_mul = min(3.4, self._auto_thr_mul + 0.16)
        elif (not active_audio) and self._last_onset_mono > 0 and (mono_now - self._last_onset_mono) > 5.0:
            self._auto_thr_mul = 0.9 * self._auto_thr_mul + 0.1 * 2.0

        eff_thr_mul = self._auto_thr_mul

        # Keep decaying peak visible for diagnostics
        self.onset_flux = max(gated_lock, self.onset_flux * 0.86)
        if len(self.flux_window) >= 8:
            n_w = float(len(self.flux_window))
            m_w = self.flux_sum / n_w
            v_w = max(0.0, self.flux_sumsq / n_w - m_w * m_w)
            s_w = math.sqrt(v_w) + 1e-6
            self.onset_mean = m_w
            self.onset_std = s_w
            self.onset_thr = max(0.08, m_w + (0.65 * eff_thr_mul) * s_w)

        # Local peak-picking on prev hop (16 ms look-ahead confirms true transient peak)
        if active_audio and len(self.flux_window) >= 32:
            n_rec = float(len(self.flux_window))
            mean_f = self.flux_sum / n_rec
            var_f = max(0.0, self.flux_sumsq / n_rec - mean_f * mean_f)
            std_f = math.sqrt(var_f) + 1e-6
            # Adaptive threshold scaled for multi-band SuperFlux magnitudes
            thr = mean_f + (0.65 * eff_thr_mul) * std_f
            self.onset_mean = mean_f
            self.onset_std = std_f
            self.onset_thr = max(0.08, thr)
            is_peak = (
                self._prev_flux > thr
                and self._prev_flux > 0.06
                and self._prev_flux >= cur_lock
                and self._prev_flux > self._prev2_flux
            )
            if is_peak:
                self.onset_hit_seq += 1
                self._hit_times.append(mono_now)
                onset_t = mono_now - (1.0 / self.flux_hz)
                strength = min(1.0, max(0.25, (self._prev_flux - thr) / (thr + 1e-6)))
                if self.bpm > 0 and self.confidence >= 0.30 and self._period > 0.2:
                    # Compensate 1-hop peak-picking delay so err is measured at the actual onset time
                    phase_at_onset = (self._phase - (1.0 / self.flux_hz) / self._period) % 1.0
                    # Template timbre gate: ignore off-beat hits whose spectrum matches T[8] much more than T[0]
                    use_onset = True
                    if self.pll_locked and self._tmpl_hits >= 16 and 0.32 <= phase_at_onset <= 0.68:
                        vn = float(np.linalg.norm(self._prev_v6)) + 1e-6
                        t0 = self._tmpl[0]
                        t8 = self._tmpl[self.TBINS // 2]
                        sim0 = float(np.dot(self._prev_v6, t0)) / (vn * (float(np.linalg.norm(t0)) + 1e-6))
                        sim8 = float(np.dot(self._prev_v6, t8)) / (vn * (float(np.linalg.norm(t8)) + 1e-6))
                        if sim8 > sim0 * 1.10:
                            use_onset = False
                    if not use_onset:
                        self._prev2_flux = self._prev_flux
                        self._prev_flux = cur_lock
                        self._prev_v6[:] = v6
                        self.beat_phase = self._phase
                        self.beat_pulse = float(math.exp(-3.4 * self._phase)) if (active_audio or coasting) else 0.0
                        return
                    # err > 0: real beat arrived early -> advance phase / speed up slightly
                    # err < 0: real beat arrived late  -> slow phase / slow down slightly
                    err = -phase_at_onset
                    if err > 0.5:
                        err -= 1.0
                    elif err < -0.5:
                        err += 1.0
                    abs_err = abs(err)
                    self.last_phase_err_ms = 0.75 * self.last_phase_err_ms + 0.25 * (abs_err * self._period * 1000.0)
                    hit = 1.0 if abs_err <= 0.16 else 0.0
                    self._phase_match = 0.85 * self._phase_match + 0.15 * hit
                    self._last_onset_mono = onset_t

                    if abs_err <= 0.18:
                        self._big_err_streak = 0
                        kp = (0.24 if self.pll_locked else 0.34) * strength
                        ki = (0.016 if self.pll_locked else 0.028) * strength
                        new_phase = self._phase + kp * err
                        # Never pull phase below 0.0 after a just-fired beat (prevents double beat)
                        if new_phase < 0.0 and (mono_now - self._last_beat_mono) < 0.45 * self._period:
                            new_phase = 0.0
                        self._phase = new_phase % 1.0 if new_phase >= 0.0 else (new_phase + 1.0)
                        new_period = self._period * (1.0 - ki * err)
                        self._period = max(60.0 / 225.0, min(60.0 / 45.0, new_period))
                        self.bpm = 60.0 / self._period
                    elif abs_err <= 0.28:
                        # Possible swing/syncopation: gentle pull only
                        kp = 0.12 * strength
                        ki = 0.006 * strength
                        new_phase = self._phase + kp * err
                        if new_phase < 0.0 and (mono_now - self._last_beat_mono) < 0.45 * self._period:
                            new_phase = 0.0
                        self._phase = new_phase % 1.0 if new_phase >= 0.0 else (new_phase + 1.0)
                        new_period = self._period * (1.0 - ki * err)
                        self._period = max(60.0 / 225.0, min(60.0 / 45.0, new_period))
                        self.bpm = 60.0 / self._period
                    else:
                        # Strong off-phase onset (ignore isolated hi-hat syncopation;
                        # re-sync only after 3 consistent off-phase onsets)
                        sgn = 1 if err >= 0 else -1
                        if sgn == self._last_err_sign:
                            self._big_err_streak += 1
                        else:
                            self._big_err_streak = 1
                            self._last_err_sign = sgn
                        if self._big_err_streak >= 3 and (mono_now - self._last_beat_mono) > 0.45 * self._period:
                            self._phase = 0.0
                            self._big_err_streak = 0
                            self._emit_beat(mono_now)
                else:
                    # Not locked yet: reactive onset fallback so meters & beats stay alive
                    self._last_onset_mono = onset_t
                    if onset_t - self._last_fallback_onset_mono > 0.26:
                        self._last_fallback_onset_mono = onset_t
                        self._phase = 0.0
                        self._emit_beat(mono_now)

        self._prev2_flux = self._prev_flux
        self._prev_flux = cur_lock
        self._prev_v6[:] = v6

        # Smooth coast decay in silence / breakdowns (holds rhythm up to 12 s)
        if not active_audio:
            if coasting:
                self.confidence = max(0.32, self.confidence * 0.999)
            else:
                self.confidence = max(0.0, self.confidence * 0.985)
                if self.confidence < 0.22:
                    self.pll_locked = False

        self.beat_phase = self._phase
        if self.bpm > 0 and self.confidence >= 0.25 and (active_audio or coasting):
            self.beat_pulse = float(math.exp(-3.4 * self._phase))
        elif active_audio and self._last_beat_mono > 0 and (mono_now - self._last_beat_mono) < 0.35:
            self.beat_pulse = float(math.exp(-5.0 * (mono_now - self._last_beat_mono)))
        else:
            self.beat_pulse = 0.0

        # Update tempo tracker every 1.0 s when steadily locked, 0.75 s while acquiring
        bpm_interval = 1.0 if (self.pll_locked and self._ac_conf >= 0.65) else 0.75
        if mono_now - self._last_bpm_mono >= bpm_interval:
            self._last_bpm_mono = mono_now
            self.estimate_bpm(mono_now=mono_now)

    def beat_phase_pulse(self):
        if self.bpm <= 0 or self.confidence < 0.25:
            return 0.0
        return float(math.exp(-3.4 * self._phase))

    # -- main loop ----------------------------------------------------------
    def run(self):
        self.flux_hz = self.SAMPLE_RATE / self.HOP_N
        last_demo_beat_idx = -1
        while not self._stop.is_set():
            cfg = self.vj.settings
            mode_src = str(cfg.get("audio_source", "auto") or "auto")
            if mode_src == "demo":
                self.source_label = "demo"
                self.confidence = 1.0
                self.pll_locked = True
                self.last_phase_err_ms = 0.0
                bpm = float(min(220.0, max(40.0, float(cfg.get("demo_bpm", 120) or 120))))
                self.bpm = bpm
                now = time.monotonic()
                period = 60.0 / bpm
                beat_idx = int(now / period)
                phase = (now % period) / period
                self._phase = phase
                self.beat_phase = phase
                pulse = float(math.exp(-3.4 * phase))
                self.beat_pulse = pulse
                self.bass = min(1.0, pulse * 0.95)
                self.mid = min(1.0, 0.25 + 0.55 * abs(float(np.sin(now * 2.7))))
                self.high = min(1.0, 0.15 + 0.60 * abs(float(np.sin(now * 6.3 + 0.7))))
                self.level = min(1.0, 0.35 + 0.65 * pulse)
                self.energy = self.level
                if beat_idx != last_demo_beat_idx:
                    last_demo_beat_idx = beat_idx
                    self._emit_beat(now)
                time.sleep(0.016)
                continue
            if mode_src == "off":
                self.source_label = "off"
                self.confidence = 0.0
                self.pll_locked = False
                self.beat_pulse = 0.0
                self.beat_phase = 0.0
                self.level = 0.0
                self.energy = 0.0
                self.bass = 0.0
                self.mid = 0.0
                self.high = 0.0
                time.sleep(0.25)
                continue
            dev = self.pick_device(preferred=mode_src)
            if dev is None:
                self.source_label = "no-capture-device"
                self.confidence = 0.0
                self.pll_locked = False
                self.bass = self.mid = self.high = self.energy = self.level = 0.0
                time.sleep(2.0)
                continue
            card, device, label = dev
            self.source_label = "hw:%d,%d (%s)" % (card, device, label)
            cmd = ["arecord", "-q", "-D", "hw:%d,%d" % (card, device),
                   "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw", "-"]
            log("audio capture:", " ".join(cmd))
            self._reset_tracker()
            try:
                self._proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except Exception as exc:
                log("arecord spawn failed:", exc)
                time.sleep(2.0)
                continue
            try:
                stream = self._proc.stdout
                hop_bytes = self.HOP_N * 2
                while not self._stop.is_set() and self._proc.poll() is None:
                    # React immediately if user switches audio_source in Web UI
                    if str(self.vj.settings.get("audio_source", "auto") or "auto") != mode_src:
                        break
                    raw = stream.read(hop_bytes)
                    if not raw or len(raw) < hop_bytes:
                        break
                    gain = float(self.vj.settings.get("audio_gain", 4.0) or 1.0)
                    thr_mul = float(self.vj.settings.get("beat_threshold", 2.0) or 2.0)
                    hop_i16 = np.frombuffer(raw[:hop_bytes], dtype="<i2")
                    self._process_hop(hop_i16, time.monotonic(), gain, thr_mul)
            except Exception as exc:
                log("audio loop error:", exc)
            finally:
                try:
                    if self._proc:
                        self._proc.kill()
                except Exception:
                    pass
                self._proc = None
            if not self._stop.is_set():
                time.sleep(0.5)


# ---------------------------------------------------------------- transcoder
def _parse_fps(raw):
    try:
        s = str(raw or "").strip()
        if not s or s in ("0/0", "N/A"):
            return 0.0
        if "/" in s:
            a, b = s.split("/", 1)
            den = float(b)
            return float(a) / den if den > 0 else 0.0
        return float(s)
    except Exception:
        return 0.0


def _probe_fps(path):
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=avg_frame_rate,r_frame_rate",
             "-of", "json", path],
            timeout=8, stderr=subprocess.DEVNULL,
        ).decode("utf-8", "ignore")
        sts = (json.loads(out or "{}").get("streams") or [])
        if not sts:
            return 0.0
        return max(_parse_fps(sts[0].get("avg_frame_rate")), _parse_fps(sts[0].get("r_frame_rate")))
    except Exception:
        return 0.0


def _mp4_needs_transcode(path):
    """Return True if an uploaded MP4 is too heavy or incompatible for smooth
    RK3229 GPU playback (vertical/4K, High@L4+, >4.5 Mbps, >30 fps, non-4:2:0,
    10-bit HDR, HEVC/VP9/AV1, anamorphic SAR, width not multiple of 64, or
    rotated metadata)."""
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries",
             "format=bit_rate:stream=codec_name,level,pix_fmt,width,height,bit_rate,sample_aspect_ratio,r_frame_rate,avg_frame_rate:stream_tags=rotate:stream_side_data=rotation",
             "-of", "json", path],
            timeout=10, stderr=subprocess.DEVNULL,
        ).decode("utf-8", "ignore")
        info = json.loads(out or "{}")
        streams = info.get("streams") or []
        if not streams:
            return True
        st = streams[0]
        fmt = info.get("format") or {}
        codec = str(st.get("codec_name") or "").lower()
        pix = str(st.get("pix_fmt") or "").lower()
        w = int(st.get("width") or 0)
        h = int(st.get("height") or 0)
        lvl = int(st.get("level") or 0)
        br = int(st.get("bit_rate") or fmt.get("bit_rate") or 0)
        sar = str(st.get("sample_aspect_ratio") or "").strip()
        fps = max(_parse_fps(st.get("avg_frame_rate")), _parse_fps(st.get("r_frame_rate")))
        rot = int((st.get("tags") or {}).get("rotate") or 0)
        if rot % 360 != 0:
            return True
        for sd in (st.get("side_data_list") or []):
            r = int(round(float(sd.get("rotation") or 0)))
            if r % 360 != 0:
                return True
        if sar and sar not in ("1:1", "0:1", "N/A"):
            return True
        if codec != "h264" or pix not in ("yuv420p", "yuvj420p"):
            return True
        if w <= 0 or h <= 0 or w > 640 or h > 360 or (w % 64 != 0):
            return True
        if lvl > 31 or br > 4500000 or fps > 31.0:
            return True
        return False
    except Exception as exc:
        log("mp4 probe failed (queueing transcode):", os.path.basename(path), exc)
        return True


def _wifi_portal_active():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.35)
    try:
        s.connect(("10.42.0.1", 80))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _render_wifi_page():
    ssid = "-"
    ip_txt = "-"
    fb_state = "sconosciuto"
    try:
        out = subprocess.check_output(["iw", "dev", "wlan0", "link"], timeout=4, stderr=subprocess.DEVNULL).decode("utf-8", "ignore")
        m = re.search(r"SSID:\s*(.+)", out)
        if m:
            ssid = m.group(1).strip()
        elif "Not connected" in out:
            ssid = "non connesso"
    except Exception:
        pass
    try:
        ip_txt = subprocess.check_output(["hostname", "-I"], timeout=3, stderr=subprocess.DEVNULL).decode("utf-8", "ignore").strip() or "-"
    except Exception:
        pass
    try:
        fb_state = subprocess.check_output(["systemctl", "is-active", "mx9-wifi-fallback.service"], timeout=3, stderr=subprocess.DEVNULL).decode("utf-8", "ignore").strip() or "inactive"
    except subprocess.CalledProcessError as exc:
        fb_state = (exc.output or b"").decode("utf-8", "ignore").strip() or "inactive"
    except Exception:
        pass
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MX9 VJ — Configurazione Wi-Fi</title>
<style>
*{{box-sizing:border-box}}
body{{background:#0b0c10;color:#eef1f6;font:14px/1.45 system-ui,sans-serif;margin:0;padding:18px;display:flex;justify-content:center}}
.card{{background:#14161d;border:1px solid #262a36;border-left:4px solid #818cf8;border-radius:12px;padding:18px;width:100%;max-width:460px}}
h1{{margin:0 0 8px;font-size:19px;color:#818cf8}}
p{{margin:0 0 12px;color:#98a1b5;font-size:13px}}
.kv{{background:#0e1015;border:1px solid #262a36;border-radius:8px;padding:10px 12px;margin:10px 0;font-size:13px;display:grid;gap:6px}}
.kv b{{color:#eef1f6}}
a.btn{{display:block;text-align:center;text-decoration:none;border-radius:8px;padding:11px 12px;font-weight:700;margin-top:10px}}
.main{{background:#00e5a0;color:#05140d}}
.sec{{background:#1f2431;color:#eef1f6;border:1px solid #303748;font-weight:600}}
code{{background:#0e1015;border:1px solid #262a36;padding:1px 5px;border-radius:5px;color:#cbd5e1;font-size:12px}}
</style></head><body><div class="card">
<h1>Configurazione Wi-Fi &amp; Hotspot</h1>
<div class="kv">
  <div>Rete attiva (wlan0): <b>{html.escape(ssid)}</b></div>
  <div>Indirizzo IP: <b>{html.escape(ip_txt)}</b></div>
  <div>Servizio hotspot fallback: <b>{html.escape(fb_state)}</b></div>
</div>
<p>Il portale di cambio Wi-Fi su <code>http://10.42.0.1/</code> si attiva automaticamente quando la box non trova reti salvate con internet e crea l'hotspot <b>MX9-VJ-Setup</b> (password <code>mx9vjsetup</code>).</p>
<p>Se nessun dispositivo è connesso all'hotspot e nessuno conferma «Rimani sull'hotspot», la box riprova automaticamente le reti salvate ogni 3 minuti.</p>
<a class="btn main" href="http://10.42.0.1/">Apri Portale Hotspot (http://10.42.0.1/)</a>
<a class="btn sec" href="/">← Torna al VJ</a>
</div></body></html>"""


class TranscodeThread(threading.Thread):
    """Background transcoder: converts new files in IMPORT_DIR to the lightweight
    preset (H264 640x360 native fps) pinned to ONE dedicated CPU (default cpu3)
    with nice/ionice, so playback/analysis on the other cores is not disturbed."""

    def __init__(self, vj):
        super().__init__(daemon=True)
        self.vj = vj
        self.current = None
        self.progress = 0
        self.done = 0
        self.queue_count = 0
        self.error = ""
        self._stop = threading.Event()
        self._proc = None
        self._dur_cache = {}

    def stop(self):
        self._stop.set()
        try:
            if self._proc:
                self._proc.terminate()
        except Exception:
            pass

    def _duration(self, path):
        if path in self._dur_cache:
            return self._dur_cache[path]
        dur = 0.0
        try:
            out = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", path],
                timeout=15).decode("utf-8", "ignore").strip()
            dur = float(out)
        except Exception:
            pass
        self._dur_cache[path] = dur
        return dur

    def _needed(self):
        needed = []
        try:
            names = sorted(os.listdir(IMPORT_DIR))
        except OSError:
            return needed
        for fn in names:
            if fn.startswith(".") or fn.endswith(".uploading"):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext not in VIDEO_EXTS:
                continue
            src = os.path.join(IMPORT_DIR, fn)
            if not os.path.isfile(src):
                continue
            out = os.path.join(TRANSCODE_OUT_DIR,
                               os.path.splitext(fn)[0] + ".mp4")
            try:
                if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(src):
                    continue
            except OSError:
                pass
            needed.append((src, out))
        return needed

    def _build_cmd(self, src, out_tmp):
        cpu = str(int(self.vj.settings.get("transcode_cpu", 3)))
        nicev = str(int(self.vj.settings.get("transcode_nice", 10)))
        cmd = []
        if shutil.which("nice"):
            cmd += ["nice", "-n", nicev]
        if shutil.which("ionice"):
            cmd += ["ionice", "-c2", "-n7"]
        if shutil.which("taskset"):
            cmd += ["taskset", "-c", cpu]
        cmd += ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "info", "-y", "-i", src,
                "-map", "0:v:0", "-sn", "-dn", "-max_muxing_queue_size", "1024",
                "-threads", "1",
                "-vf", "scale='if(gt(sar,0),iw*sar,iw)':ih,scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2:black,setsar=1"]
        if _probe_fps(src) > 30.5:
            cmd += ["-r", "30"]
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                "-g", "60", "-keyint_min", "30",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", out_tmp]
        return cmd

    def _progress_from_log(self, dur):
        try:
            with open(TRANSCODE_LOG, "r", encoding="utf-8", errors="ignore") as f:
                tail = f.read()[-65536:]
        except Exception:
            return 0
        m = None
        for m in re.finditer(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", tail):
            pass
        if not m or dur <= 0:
            return 0
        t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        return int(min(100, max(0, 100.0 * t / dur)))

    def run(self):
        os.makedirs(TRANSCODE_OUT_DIR, exist_ok=True)
        while not self._stop.is_set():
            if not self.vj.settings.get("transcode_enabled", True):
                self.current = None
                self._stop.wait(3.0)
                continue
            try:
                needed = self._needed()
            except Exception as exc:
                log("transcoder scan error:", exc)
                self._stop.wait(5.0)
                continue
            self.queue_count = len(needed)
            if not needed:
                self.current = None
                self.progress = 0
                self._stop.wait(5.0)
                continue
            src, out = needed[0]
            self.current = os.path.basename(src)
            self.progress = 0
            self.error = ""
            dur = self._duration(src)
            out_tmp = out + ".tmp.mp4"
            cmd = self._build_cmd(src, out_tmp)
            log("transcode (cpu%s nice):" % self.vj.settings.get("transcode_cpu", 3),
                os.path.basename(src), "->", os.path.basename(out))
            try:
                with open(TRANSCODE_LOG, "wb") as logf:
                    self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                                  stderr=logf)
                    while self._proc.poll() is None and not self._stop.is_set():
                        if dur > 0:
                            self.progress = self._progress_from_log(dur)
                        time.sleep(2.0)
                    rc = self._proc.wait()
                self._proc = None
            except Exception as exc:
                self.error = str(exc)
                log("transcode spawn failed:", exc)
                self._stop.wait(5.0)
                continue
            if self._stop.is_set():
                self.current = None
                return
            if rc == 0 and os.path.isfile(out_tmp) and os.path.getsize(out_tmp) > 0:
                try:
                    os.replace(out_tmp, out)
                    self.done += 1
                    log("transcoded:", os.path.basename(out))
                    # Delete original in incoming/ only after verified output replace
                    try:
                        imp_root = os.path.realpath(IMPORT_DIR)
                        src_rp = os.path.realpath(src)
                        if (src_rp != os.path.realpath(out)
                                and src_rp.startswith(imp_root + os.sep)
                                and os.path.isfile(src_rp)
                                and os.path.isfile(out)
                                and os.path.getsize(out) > 0):
                            os.remove(src_rp)
                            log("removed original:", os.path.basename(src))
                    except OSError as rm_exc:
                        log("remove original failed:", os.path.basename(src), rm_exc)
                    self.vj.rescan(force=True)
                except Exception as exc:
                    self.error = str(exc)
                    log("transcode rename failed:", exc)
            else:
                self.error = "ffmpeg rc=%s" % rc
                log("transcode FAILED rc=%s %s" % (rc, self.current))
                try:
                    os.remove(out_tmp)
                except OSError:
                    pass
                self._stop.wait(5.0)
            self.current = None
            self.progress = 0
            self._stop.wait(1.0)


# ---------------------------------------------------------------- camera
class CameraThread(threading.Thread):
    CAM_W = 224
    CAM_H = 126

    def __init__(self, index=0):
        super().__init__(daemon=True)
        self.index = index
        self.frame = None
        self._usb_rgba = None
        self._phone_rgba = None
        self._phone_ts = 0.0
        self.available = False
        self._stop = threading.Event()
        self._active = threading.Event()
        self._lock = threading.Lock()
        self._cap = None
        self._controls = {"brightness": 127, "saturation": 127, "contrast": 127, "sharpness": 127}

    def set_controls(self, controls):
        """Imposta i controlli webcam (driver V4L2 dove disponibile) a caldo."""
        if not isinstance(controls, dict):
            return
        for k in ("brightness", "saturation", "contrast", "sharpness"):
            if k in controls:
                try:
                    self._controls[k] = int(min(255, max(0, int(float(controls[k])))))
                except (TypeError, ValueError, OverflowError):
                    pass
        cap = self._cap
        if cap is not None:
            self._apply_controls_to(cap)

    def _apply_controls_to(self, cap):
        props = (("brightness", cv2.CAP_PROP_BRIGHTNESS), ("saturation", cv2.CAP_PROP_SATURATION),
                 ("contrast", cv2.CAP_PROP_CONTRAST), ("sharpness", cv2.CAP_PROP_SHARPNESS))
        for key, prop in props:
            try:
                cap.set(prop, float(self._controls.get(key, 127)))
            except Exception:
                pass

    def _apply_software(self, fr):
        """Contrasto/nitidezza software: il driver gspca della EyeToy non li espone."""
        try:
            alpha = float(self._controls.get("contrast", 127)) / 127.0
            if abs(alpha - 1.0) > 0.01:
                fr = cv2.convertScaleAbs(fr, alpha=float(min(2.5, max(0.1, alpha))), beta=0)
            samt = (float(self._controls.get("sharpness", 127)) - 127.0) / 127.0
            if abs(samt) > 0.02:
                blur = cv2.GaussianBlur(fr, (0, 0), 2)
                fr = cv2.addWeighted(fr, 1.0 + samt * 1.5, blur, -samt * 1.5, 0)
        except Exception:
            pass
        return fr

    def set_active(self, on):
        if on:
            self._active.set()
        else:
            self._active.clear()

    def stop(self):
        self._stop.set()
        self._active.clear()

    @classmethod
    def _to_rgba_bytes(cls, bgr):
        if bgr is None or bgr.size == 0:
            return None
        if bgr.shape[1] != cls.CAM_W or bgr.shape[0] != cls.CAM_H:
            bgr = cv2.resize(bgr, (cls.CAM_W, cls.CAM_H), interpolation=cv2.INTER_NEAREST)
        rgba = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGBA)
        return np.ascontiguousarray(rgba).tobytes()

    def _candidate_indices(self):
        bad = ("rkvdec", "vpu", "rga", "enc", "dec")
        out = []
        for i in range(16):
            try:
                nm = open("/sys/class/video4linux/video%d/name" % i).read().strip().lower()
            except Exception:
                continue
            if any(b in nm for b in bad):
                continue
            out.append(i)
        return out

    def run(self):
        while not self._stop.is_set():
            if not self._active.is_set():
                self.available = False
                self._stop.wait(0.25)
                continue
            cap = None
            first = None
            for idx in self._candidate_indices():
                try:
                    c = cv2.VideoCapture(idx, cv2.CAP_V4L2)
                except Exception:
                    continue
                if not c.isOpened():
                    try:
                        c.release()
                    except Exception:
                        pass
                    continue
                # Request native 320x240@30 (EyeToy/gspca fastest discrete JPEG mode) + buffer=1
                c.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
                c.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
                c.set(cv2.CAP_PROP_FPS, 30)
                try:
                    c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                self._apply_controls_to(c)
                ok, fr = c.read()
                if not ok or fr is None:
                    try:
                        c.release()
                    except Exception:
                        pass
                    continue
                cap = c
                first = fr
                self.index = idx
                break
            if cap is None:
                self.available = False
                self._stop.wait(2.5)
                continue
            self.available = True
            self._cap = cap
            log("camera open: /dev/video%d" % self.index)
            if first is not None:
                first = self._apply_software(first)
                rgba_b = self._to_rgba_bytes(first)
                with self._lock:
                    self.frame = first
                    self._usb_rgba = rgba_b
            while not self._stop.is_set() and self._active.is_set():
                ok, fr = cap.read()
                if not ok or fr is None:
                    break
                fr = self._apply_software(fr)
                rgba_b = self._to_rgba_bytes(fr)
                with self._lock:
                    self.frame = fr
                    self._usb_rgba = rgba_b
            self._cap = None
            try:
                cap.release()
            except Exception:
                pass
            with self._lock:
                self.frame = None
                self._usb_rgba = None
            self.available = False
            log("camera closed (idle)")
            self._stop.wait(0.3)

    def set_phone_frame(self, jpeg_bytes):
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return False
        rgba_b = self._to_rgba_bytes(img)
        if rgba_b is None:
            return False
        with self._lock:
            self._phone_rgba = rgba_b
            self._phone_ts = time.time()
        return True

    def clear_phone_frame(self):
        with self._lock:
            self._phone_rgba = None
            self._phone_ts = 0.0

    def phone_fresh(self):
        return (time.time() - self._phone_ts) < 10.0 and self._phone_rgba is not None

    def get_rgba(self, preferred="usb"):
        with self._lock:
            p_ok = (time.time() - self._phone_ts) < 10.0 and self._phone_rgba is not None
            if preferred == "phone":
                if p_ok:
                    return self._phone_rgba
                return self._usb_rgba
            if self._usb_rgba is not None:
                return self._usb_rgba
            if p_ok:
                return self._phone_rgba
            return None

    def get(self):
        with self._lock:
            if self.frame is not None:
                return self.frame.copy()
        return None


# ---------------------------------------------------------------- effects
def apply_effect(frame, effect, intensity, t_sec, beat_count, pulse=0.0):
    if effect == "none" or frame is None:
        return frame
    inten = float(min(1.2, max(0.0, intensity)))
    try:
        if effect == "mirror":
            flipped = cv2.flip(frame, 1)
            if inten > 0.25 and (beat_count % 2 == 1):
                flipped = cv2.flip(flipped, 0)
            sym = cv2.addWeighted(frame, 0.5, flipped, 0.5, 0)
            a = min(1.0, inten)
            return cv2.addWeighted(frame, 1.0 - a, sym, a, 0)
        if effect == "glow":
            blur = cv2.GaussianBlur(frame, (0, 0), 2.5 + 8.0 * inten)
            bright = cv2.subtract(blur, (115, 115, 115))
            f = frame.astype(np.float32) / 255.0
            b = np.clip(bright.astype(np.float32) / 255.0 * min(2.0, 0.5 + inten), 0.0, 1.0)
            return np.clip((1.0 - (1.0 - f) * (1.0 - b)) * 255.0, 0, 255).astype(np.uint8)
        if effect == "invert":
            if inten > 0.2 and pulse > 0.55:
                return frame  # blink off on the beat
            return 255 - frame
        if effect == "posterize":
            levels = int(round(max(2, int(8 - inten * 5)) + pulse * inten * 4))
            levels = max(2, min(16, levels))
            step = 256 // levels
            lut = (np.arange(256, dtype=np.int32) // step * step).astype(np.uint8)
            return cv2.LUT(frame, lut)
        if effect == "pixelate":
            h, w = frame.shape[:2]
            k = max(4, int((14 * inten + 4) * (0.6 + 0.9 * pulse * inten)))
            small = cv2.resize(frame, (max(8, w // k), max(8, h // k)),
                               interpolation=cv2.INTER_AREA)
            return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
        if effect == "kaleido":
            # built at quarter resolution then upscaled: ~4x cheaper, look unchanged
            h, w = frame.shape[:2]
            src = frame
            zoom = 1.0 + 0.30 * pulse * inten
            if zoom > 1.01:
                cw_, ch_ = int(w / zoom), int(h / zoom)
                x0_, y0_ = (w - cw_) // 2, (h - ch_) // 2
                src = frame[y0_:y0_ + ch_, x0_:x0_ + cw_]
            q = cv2.resize(src, (max(2, w // 4), max(2, h // 4)),
                           interpolation=cv2.INTER_AREA)
            tile = cv2.hconcat([q, cv2.flip(q, 1)])
            full = cv2.vconcat([tile, cv2.flip(tile, 0)])
            return cv2.resize(full, (w, h), interpolation=cv2.INTER_AREA)
        if effect == "edge":
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            low = int(max(20, 70 - 40 * pulse * inten))
            ed = cv2.Canny(gray, low, low * 3)
            ed3 = cv2.cvtColor(ed, cv2.COLOR_GRAY2BGR)
            wgt = 0.85 * (0.45 + 0.75 * pulse * inten + 0.3 * inten)
            return cv2.addWeighted(frame, 0.45, ed3, min(wgt, 1.5), 0)
        if effect == "hue":
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            shift = int((t_sec * 18 * (0.3 + inten) + pulse * 70 * inten) % 180)
            hsv[:, :, 0] = (hsv[:, :, 0].astype(np.int32) + shift) % 180
            return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        if effect == "chroma":
            b, g, r = cv2.split(frame)
            s = max(1, int(4 * inten + 18 * pulse * inten))
            r = np.roll(r, s, axis=1)
            b = np.roll(b, -s, axis=1)
            return cv2.merge([b, g, r])
        if effect == "glitch":
            out = frame.copy()
            h = frame.shape[0]
            rng = np.random.RandomState(beat_count * 2654435761 % (2 ** 31))
            amp = 0.25 + pulse * inten
            n = max(1, int(12 * inten * amp))
            for _ in range(n):
                y0 = int(rng.randint(0, max(1, h - 8)))
                hh = int(rng.randint(2, 20))
                off = int(rng.randint(-int(70 * amp) - 1, int(70 * amp) + 2))
                out[y0:y0 + hh] = np.roll(frame[y0:y0 + hh], off, axis=1)
            return out
    except Exception as exc:
        log("effect %s failed: %s" % (effect, exc))
    return frame


def cover_resize(frame, tw, th):
    """Resize+center-crop frame to exactly (tw, th)."""
    if frame is None:
        return None
    h, w = frame.shape[:2]
    if w == tw and h == th:
        return frame.copy()
    if w == 0 or h == 0:
        return None
    scale = max(tw / float(w), th / float(h))
    nw = max(tw, int(round(w * scale)))
    nh = max(th, int(round(h * scale)))
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
    x0 = max(0, (nw - tw) // 2)
    y0 = max(0, (nh - th) // 2)
    return resized[y0:y0 + th, x0:x0 + tw].copy()


def contain_resize(frame, tw, th):
    """Fit whole frame inside (tw, th) preserving aspect, black bars."""
    if frame is None:
        return None
    h, w = frame.shape[:2]
    if w == 0 or h == 0:
        return None
    scale = min(tw / float(w), th / float(h))
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((th, tw, 3), dtype=np.uint8)
    x0, y0 = (tw - nw) // 2, (th - nh) // 2
    canvas[y0:y0 + nh, x0:x0 + nw] = resized
    return canvas


def fit_frame(frame, tw, th, mode):
    if mode == "contain":
        return contain_resize(frame, tw, th)
    return cover_resize(frame, tw, th)


# ---------------------------------------------------------------- media scan
def usb_roots():
    roots = []
    pats = ["/media/nicola/*", "/media/*/*", "/run/media/nicola/*",
            "/mnt/*", "/media/*"]
    for pat in pats:
        for p in glob.glob(pat):
            if os.path.isdir(p) and p not in roots:
                # prefer mountpoints / non-empty dirs
                try:
                    if os.path.ismount(p) or os.listdir(p):
                        roots.append(p)
                except Exception:
                    pass
    return roots


def scan_media():
    items = []  # dicts: path, kind, root label
    seen = set()

    def walk(root, label, max_depth=4):
        if not root or not os.path.isdir(root):
            return
        base_depth = root.rstrip("/").count("/")
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            if dirpath.count("/") - base_depth > max_depth:
                dirnames[:] = []
                continue
            for fn in sorted(filenames):
                ext = os.path.splitext(fn)[1].lower()
                if ext not in ALL_EXTS or fn.startswith(".") or fn.endswith(".tmp.mp4"):
                    continue
                p = os.path.join(dirpath, fn)
                rp = os.path.realpath(p)
                if rp in seen:
                    continue
                seen.add(rp)
                kind = "image" if ext in IMAGE_EXTS else "video"
                try:
                    st = os.stat(rp)
                    sz = int(st.st_size)
                    mt = int(st.st_mtime)
                except OSError:
                    sz = 0
                    mt = 0
                items.append({"path": rp, "kind": kind, "root": label, "size": sz, "mtime": mt})

    walk(MEDIA_DIR, "internal")
    for r in usb_roots():
        walk(r, "usb:" + os.path.basename(r.rstrip("/")))
    return items


# ---------------------------------------------------------------- X11 FPS overlay
class X11FpsOverlay(object):
    """Leggerissima finestra X11 borderless (override_redirect) in alto a sinistra per mostrare gli FPS.
    Non tocca la pipeline GStreamer zero-copy (nessuna copia GPU->CPU)."""

    def __init__(self):
        self._x11 = None
        self._dpy = None
        self._win = None
        self._gc = None
        self._visible = False
        self._disabled = False
        self._last_text = ""

    def _init_x11(self):
        if self._dpy is not None or self._disabled:
            return self._dpy is not None
        try:
            import ctypes
            x11 = ctypes.CDLL("libX11.so.6")
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
            x11.XDefaultScreen.restype = ctypes.c_int
            x11.XRootWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            x11.XRootWindow.restype = ctypes.c_ulong
            x11.XBlackPixel.argtypes = [ctypes.c_void_p, ctypes.c_int]
            x11.XBlackPixel.restype = ctypes.c_ulong
            x11.XWhitePixel.argtypes = [ctypes.c_void_p, ctypes.c_int]
            x11.XWhitePixel.restype = ctypes.c_ulong
            x11.XCreateSimpleWindow.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
                ctypes.c_uint, ctypes.c_ulong, ctypes.c_ulong,
            ]
            x11.XCreateSimpleWindow.restype = ctypes.c_ulong
            x11.XCreateGC.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
            x11.XCreateGC.restype = ctypes.c_void_p
            x11.XSetForeground.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
            x11.XSetBackground.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
            x11.XClearWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XDrawString.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
                ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
            ]
            x11.XMapRaised.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XUnmapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            x11.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XFreeGC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

            class XSetWindowAttributes(ctypes.Structure):
                _fields_ = [
                    ("background_pixmap", ctypes.c_ulong),
                    ("background_pixel", ctypes.c_ulong),
                    ("border_pixmap", ctypes.c_ulong),
                    ("border_pixel", ctypes.c_ulong),
                    ("bit_gravity", ctypes.c_int),
                    ("win_gravity", ctypes.c_int),
                    ("backing_store", ctypes.c_int),
                    ("backing_planes", ctypes.c_ulong),
                    ("backing_pixel", ctypes.c_ulong),
                    ("save_under", ctypes.c_int),
                    ("event_mask", ctypes.c_long),
                    ("do_not_propagate_mask", ctypes.c_long),
                    ("override_redirect", ctypes.c_int),
                    ("colormap", ctypes.c_ulong),
                    ("cursor", ctypes.c_ulong),
                ]

            x11.XChangeWindowAttributes.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.POINTER(XSetWindowAttributes)
            ]

            disp_name = os.environ.get("DISPLAY", ":0").encode("utf-8")
            dpy = x11.XOpenDisplay(disp_name)
            if not dpy:
                return False
            scr = x11.XDefaultScreen(dpy)
            root = x11.XRootWindow(dpy, scr)
            bg = x11.XBlackPixel(dpy, scr)
            fg = 0x00FF88  # bright green on 24/32-bit TrueColor
            win = x11.XCreateSimpleWindow(dpy, root, 64, 48, 108, 26, 1, fg, bg)
            attrs = XSetWindowAttributes()
            attrs.override_redirect = 1
            x11.XChangeWindowAttributes(dpy, win, 1 << 9, ctypes.byref(attrs))
            gc = x11.XCreateGC(dpy, win, 0, None)
            x11.XSetForeground(dpy, gc, fg)
            x11.XSetBackground(dpy, gc, bg)
            x11.XFlush(dpy)

            self._x11 = x11
            self._dpy = dpy
            self._win = win
            self._gc = gc
            self._visible = False
            log("X11FpsOverlay initialized")
            try:
                xf = ctypes.CDLL("libXfixes.so.3")
                xf.XFixesHideCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                xf.XFixesHideCursor(dpy, root)
                x11.XFlush(dpy)
                log("X11 cursor hidden")
            except Exception as exc:
                log("X11 cursor hide unavailable:", exc)
            return True
        except Exception as exc:
            log("X11FpsOverlay unavailable:", exc)
            self._disabled = True
            return False

    def update(self, fps, show):
        if self._disabled:
            return
        if not show:
            if self._visible and self._dpy:
                try:
                    self._x11.XUnmapWindow(self._dpy, self._win)
                    self._x11.XFlush(self._dpy)
                except Exception:
                    pass
                self._visible = False
                self._last_text = ""
            return
        if not self._init_x11():
            return
        try:
            txt = ("FPS: %4.1f" % float(fps)).encode("ascii", "ignore")
            need_draw = (txt != self._last_text)
            if not self._visible:
                self._x11.XMapRaised(self._dpy, self._win)
                self._visible = True
                need_draw = True
            if need_draw:
                self._x11.XClearWindow(self._dpy, self._win)
                self._x11.XDrawString(self._dpy, self._win, self._gc, 12, 18, txt, len(txt))
                self._last_text = txt
                self._x11.XFlush(self._dpy)
        except Exception as exc:
            log("X11FpsOverlay draw error:", exc)
            self._disabled = True

    def close(self):
        if self._dpy and self._x11:
            try:
                if self._gc:
                    self._x11.XFreeGC(self._dpy, self._gc)
                if self._win:
                    self._x11.XDestroyWindow(self._dpy, self._win)
                self._x11.XCloseDisplay(self._dpy)
            except Exception:
                pass
        self._dpy = None
        self._win = None
        self._gc = None
        self._visible = False


# ---------------------------------------------------------------- VJ engine
class VJ(object):
    def __init__(self):
        self.settings = load_settings()
        self.lock = threading.RLock()
        self.running = True
        self.paused = bool(self.settings.get("paused", False))
        self.media = []
        self.playlist = []
        self.cur = -1
        self.cur_item = None
        self.cap = None
        self.still = None
        self.clip_started = time.time()
        self.effect = self.settings.get("effect", "none")
        self._saved_effect = self.effect if self.effect != "none" else "mirror"
        self._fx_off_at_beat = 0
        self.fps = 0.0
        self.fallback_reason = ""
        self.beat = BeatAgent(self)
        self.transcoder = TranscodeThread(self)
        self.camera = CameraThread(int(self.settings.get("camera_index", 0) or 0))
        self.vlc_player = None
        self.vlc_instance = None
        self.gst = None
        self.fps_overlay = None
        self._want_seek_random = False
        self._want_repeat_point = False
        self._want_clip_cmd = None
        self._gst_mode = False
        self._gst_bad = set()
        self._gst_shaders = set()
        self.preview_jpg = None
        self.preview_ts = 0.0
        self._cmd_offset = 0
        self._cmd_inode = None
        try:
            _st = os.stat(CMD_QUEUE_PATH)
            self._cmd_offset = _st.st_size
            self._cmd_inode = _st.st_ino
        except OSError:
            pass
        self._last_scan = 0.0
        self._last_state = 0.0
        self._last_preview = 0.0
        self._bar_in_clip = 0
        self._bars_since_effect = 0
        self._beats_in_clip = 0
        self._beats_since_seek = 0
        self._beats_since_repeat = 0
        self._pending = deque()

    # ---------- media / clip handling
    def rescan(self, force=False):
        now = time.time()
        interval = 10.0 if self._gst_mode else 3.0
        if not force and now - self._last_scan < interval:
            return
        self._last_scan = now
        items = scan_media()
        if self.settings.get("scan_bot_media", True):
            seen = {it["path"] for it in items}
            for dirpath, _dn, fns in os.walk(BOT_MEDIA_DIR):
                for fn in fns:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext in ("mp4", "mov", "webm", "gif") or ext in IMAGE_EXTS:
                        if fn.endswith(".mediaid") or fn.startswith("."):
                            continue
                        p = os.path.realpath(os.path.join(dirpath, fn))
                        if p not in seen and os.path.isfile(p):
                            kind = "image" if ext in ".jpg.jpeg.png.bmp.webp".split(".") and ext not in (".mp4",) else "video"
                            if os.path.splitext(p)[1].lower() in IMAGE_EXTS:
                                kind = "image"
                            items.append({"path": p, "kind": kind, "root": "bot"})
                            seen.add(p)
        paths = [it["path"] for it in items]
        old_cur_path = self.cur_item["path"] if self.cur_item else None
        self.media = items
        self.playlist = list(range(len(items)))
        np.random.RandomState(int(now) % (2 ** 31)).shuffle(self.playlist)
        if old_cur_path and old_cur_path in paths:
            self.cur = paths.index(old_cur_path)
            # keep playlist position consistent: rebuild order with cur first-ish
            if self.cur in self.playlist:
                self.playlist.remove(self.cur)
                self.playlist.insert(0, self.cur)
        elif self.cur >= len(items):
            self.cur = -1
        log("scan: %d items (internal=%d usb=%d bot=%d)" % (
            len(items),
            sum(1 for i in items if i["root"] == "internal"),
            sum(1 for i in items if i["root"].startswith("usb")),
            sum(1 for i in items if i["root"] == "bot")))

    def _close_cap(self):
        try:
            if self.cap is not None:
                self.cap.release()
        except Exception:
            pass
        self.cap = None
        self.still = None
        self._vlc_stop()

    def _vlc_stop(self):
        try:
            if self.vlc_player is not None:
                self.vlc_player.stop()
        except Exception:
            pass

    def _vlc_play(self, path):
        if not self.settings.get("video_audio"):
            return
        try:
            import vlc
            if self.vlc_instance is None:
                self.vlc_instance = vlc.Instance("--no-video", "--aout=pulse,alsa", "--quiet")
            if self.vlc_player is None:
                self.vlc_player = self.vlc_instance.media_player_new()
            media = self.vlc_instance.media_new(path)
            self.vlc_player.set_media(media)
            self.vlc_player.play()
        except Exception as exc:
            log("vlc play failed:", exc)

    def _gst_effect(self):
        if self.effect_mode() == "off":
            return "none"
        if self._gst_shaders and self.effect not in self._gst_shaders:
            return "none"
        return self.effect

    def open_current(self, random_start=None):
        self._close_cap()
        self.clip_started = time.time()
        self._bar_in_clip = 0
        self._bars_since_effect = 0
        self._beats_in_clip = 0
        self._beats_since_seek = 0
        self._beats_since_repeat = 0
        if not self.media or self.cur < 0 or self.cur >= len(self.media):
            self.cur_item = None
            return False
        item = self.media[self.cur]
        if self._gst_mode:
            if item["kind"] != "video" or item["path"] in self._gst_bad or not item["path"].lower().endswith(".mp4"):
                # Il deck GST e' H.264/MP4-only (qtdemux+h264parse+rkvdec): altri codec
                # (MJPEG/AVI/HEVC...) restano in attesa senza frame -> freeze del mixer.
                if item["kind"] == "video":
                    self._gst_bad.add(item["path"])
                self.cur_item = None
                return False
            self.cur_item = item
            rand_st = bool(self.settings.get("random_start", False)) if random_start is None else bool(random_start)
            if normalize_mode(self.settings.get("mode")) == "full":
                # Video intero: every clip (including a manual next) starts at zero.
                rand_st = False
            elif (normalize_mode(self.settings.get("mode")) == "beat"
                  and (int(self.settings.get("seek_beats", 0) or 0) > 0
                       or int(self.settings.get("repeat_beats", 0) or 0) > 0)):
                # The repeat/point feature needs a random anchor point. Let the
                # renderer's pending-random-seek establish (and store) it, so it
                # also happens before a mix crossfade is allowed to start.
                rand_st = True
            ok = self.gst.switch_to(
                item["path"],
                effect=self._gst_effect(),
                intensity=float(self.settings.get("intensity", 0.7)),
                crossfade_seconds=float(self.settings.get("crossfade_seconds", 1.2) or 0.0),
                random_start=rand_st,
            )
            if not ok:
                self._gst_bad.add(item["path"])
                self.cur_item = None
                return False
            self._vlc_play(item["path"])
            log("now (gst):", os.path.basename(item["path"]), "[%s]" % item["root"])
            return True
        self.cur_item = item
        if item["kind"] == "image":
            img = cv2.imread(item["path"], cv2.IMREAD_COLOR)
            if img is None:
                log("cannot read image:", item["path"])
                return False
            self.still = img
        else:
            cap = cv2.VideoCapture(item["path"])
            if not cap.isOpened():
                log("cannot open video:", item["path"])
                try:
                    cap.release()
                except Exception:
                    pass
                return False
            self.cap = cap
            self._vlc_play(item["path"])
        log("now:", os.path.basename(item["path"]), "[%s]" % item["root"])
        return True

    def next_clip(self, step=1):
        if not self.media:
            self.cur_item = None
            return
        if not self.playlist:
            self.playlist = list(range(len(self.media)))
        # position of cur in playlist order
        try:
            pos = self.playlist.index(self.cur)
        except ValueError:
            pos = -1
        for _ in range(len(self.playlist) + 1):
            pos = (pos + step) % len(self.playlist)
            nxt = self.playlist[pos]
            self.cur = nxt
            if self.open_current():
                return
        self.cur_item = None

    def random_clip(self, random_start=None):
        if not self.media:
            return
        cur_idx = self.cur
        for _ in range(len(self.media) + 4):
            nxt = int(np.random.randint(0, len(self.media)))
            if len(self.media) > 1 and nxt == cur_idx:
                continue
            self.cur = nxt
            if self.open_current(random_start=random_start):
                return
        # fallback if only 1 playable clip exists
        self.open_current(random_start=random_start)

    def play_query(self, q):
        q = (q or "").lower()
        for i, it in enumerate(self.media):
            if q in os.path.basename(it["path"]).lower():
                self.cur = i
                self.open_current()
                return True
        return False

    def _enabled_fx_pool(self):
        en = self.settings.get("enabled_effects")
        if isinstance(en, list):
            return [e for e in en if e in EFFECTS and e != "none"]
        return [e for e in EFFECTS if e != "none"]

    def random_effect(self):
        pool = self._enabled_fx_pool()
        if not pool:
            self.effect = "none"
            return
        if len(pool) > 1 and self.effect in pool:
            pool = [e for e in pool if e != self.effect]
        self.effect = pool[int(np.random.randint(0, len(pool)))]
        if self.effect != "none":
            self._saved_effect = self.effect

    def get_effect_mapping(self, fx):
        base_map = DEFAULT_EFFECT_AUDIO_MAP.get(fx, {"source": "beat_pulse", "base": 0.25, "amount": 0.75})
        user_maps = self.settings.get("effect_audio_map") or {}
        override = user_maps.get(fx) if isinstance(user_maps, dict) else None
        out = dict(base_map)
        if isinstance(override, dict):
            if override.get("source") in ("beat_pulse", "bass", "mid", "high", "energy", "none"):
                out["source"] = override["source"]
            if "base" in override:
                try:
                    out["base"] = float(min(1.0, max(0.0, float(override["base"]))))
                except Exception:
                    pass
            if "amount" in override:
                try:
                    out["amount"] = float(min(1.2, max(0.0, float(override["amount"]))))
                except Exception:
                    pass
        return out

    def compute_effect_intensity(self, fx):
        m = self.get_effect_mapping(fx)
        base = float(m["base"])
        if not self.settings.get("reactive", True) or m["source"] == "none":
            return float(min(1.2, max(0.0, base)))
        src = m["source"]
        if src == "bass":
            val = float(self.beat.bass)
        elif src == "mid":
            val = float(self.beat.mid)
        elif src == "high":
            val = float(self.beat.high)
        elif src == "energy":
            val = float(self.beat.energy)
        else:
            val = float(self.beat.beat_pulse)
        return float(min(1.2, max(0.0, base + float(m["amount"]) * val)))

    # ---------- beats / modes
    def effect_mode(self):
        m = str(self.settings.get("effect_mode", "") or "")
        if m in ("auto", "fixed", "off"):
            return m
        return "auto" if self.settings.get("auto_effect", True) else "fixed"

    def effective_mode(self):
        mode = normalize_mode(self.settings.get("mode", "beat"))
        if mode != "beat":
            self.fallback_reason = ""
            return mode
        reasoning = ""
        if self.beat.source_label in ("off", "none"):
            reasoning = "audio off"
        elif self.beat.bpm <= 0 or self.beat.confidence < 0.35:
            reasoning = "bpm non affidabile (conf %.2f)" % self.beat.confidence
        elif time.time() - self.beat.last_beat_t > 8.0 and self.beat.last_beat_t > 0:
            reasoning = "nessun beat da >8s"
        self.fallback_reason = reasoning
        return "timed" if reasoning else "beat"

    def on_bar(self):
        with self.lock:
            self._pending.append(("bar", 0))

    def on_beat(self, beat_num):
        with self.lock:
            self._pending.append(("beat", int(beat_num)))

    def handle_bars(self):
        moved = False
        while self._pending:
            ev = self._pending.popleft()
            kind, num = ev if isinstance(ev, tuple) else (ev, 0)
            moved = True
            mode = self.effective_mode()
            if kind == "beat" and mode == "beat":
                # Spegni effetto al termine della durata in beat (se impostata)
                if self._fx_off_at_beat > 0 and num >= self._fx_off_at_beat:
                    self._fx_off_at_beat = 0
                    self.effect = "none"
                eb = int(self.settings.get("effect_beats", 8) or 0)
                ed = int(self.settings.get("effect_duration_beats", 0) or 0)
                fxm = self.effect_mode()
                if eb > 0 and num > 0 and (num % eb == 0) and fxm != "off":
                    act = str(self.settings.get("effect_beat_action", "random") or "random")
                    pool = self._enabled_fx_pool()
                    if act == "toggle":
                        if not pool:
                            self.effect = "none"
                        elif self.effect == "none":
                            self.effect = self._saved_effect if self._saved_effect in pool else pool[0]
                        else:
                            self._saved_effect = self.effect
                            self.effect = "none"
                    elif act == "cycle" and fxm == "auto":
                        if pool:
                            idx = pool.index(self.effect) if self.effect in pool else -1
                            self.effect = pool[(idx + 1) % len(pool)]
                            self._saved_effect = self.effect
                        else:
                            self.effect = "none"
                    elif fxm == "auto":
                        self.random_effect()
                    elif fxm == "fixed" and ed > 0:
                        self.effect = self._saved_effect if self._saved_effect in pool else (pool[0] if pool else "none")
                    if ed > 0 and self.effect != "none":
                        self._fx_off_at_beat = num + ed
                # Independent beat counters, reset by open_current():
                # - clip_beats: beats in this clip before changing clip;
                # - seek_beats: beats at this anchor before choosing a NEW point;
                # - repeat_beats: beats before returning to the SAME anchor point.
                # Priority on a shared beat: clip > new point > repeat. The new
                # point choice also resets the repeat counter in the main loop.
                self._beats_in_clip = getattr(self, "_beats_in_clip", 0) + 1
                self._beats_since_seek = getattr(self, "_beats_since_seek", 0) + 1
                self._beats_since_repeat = getattr(self, "_beats_since_repeat", 0) + 1
                cb = int(self.settings.get("clip_beats", 16) or 0)
                sb = int(self.settings.get("seek_beats", 0) or 0)
                rb = int(self.settings.get("repeat_beats", 0) or 0)
                clip_due = cb > 0 and self._beats_in_clip >= cb
                point_due = sb > 0 and self._beats_since_seek >= sb
                repeat_due = rb > 0 and self._beats_since_repeat >= rb
                if self.settings.get("source") != "camera":
                    if clip_due:
                        self.random_clip(random_start=bool(self.settings.get("random_start", True)))
                    elif point_due:
                        self._beats_since_seek = 0
                        self._beats_since_repeat = 0
                        self._want_seek_random = True
                    elif repeat_due:
                        self._beats_since_repeat = 0
                        self._want_repeat_point = True
            elif kind == "bar" and mode == "beat":
                # legacy fallback if on_bar called directly
                self._bar_in_clip += 1
        return moved

    # ---------- commands
    def apply_cmd(self, cmd):
        if not isinstance(cmd, dict):
            return {"ok": False, "error": "bad cmd"}
        action = str(cmd.get("action", "")).strip().lower()
        val = cmd.get("value", cmd.get("query", cmd.get("name", cmd.get("path", ""))))
        with self.lock:
            s = self.settings
            if action == "next":
                self._want_clip_cmd = ("next", 1)
            elif action == "prev":
                self._want_clip_cmd = ("next", -1)
            elif action == "play":
                if isinstance(val, int):
                    if 0 <= val < len(self.media):
                        self._want_clip_cmd = ("play", val)
                    else:
                        return {"ok": False, "error": "index out of range"}
                else:
                    q = (str(val) or "").lower()
                    found = None
                    for i, it in enumerate(self.media):
                        if q in os.path.basename(it["path"]).lower():
                            found = i
                            break
                    if found is None:
                        return {"ok": False, "error": "not found: %s" % val}
                    self._want_clip_cmd = ("play", found)
            elif action == "pause":
                self.paused = True
            elif action == "resume":
                self.paused = False
            elif action == "toggle_pause":
                self.paused = not self.paused
            elif action == "mode":
                if str(val) in MODES:
                    s["mode"] = str(val)
                    save_settings(s)
                else:
                    return {"ok": False, "error": "bad mode"}
            elif action == "effect_mode":
                v = str(val).lower()
                if v not in ("auto", "fixed", "off"):
                    return {"ok": False, "error": "bad effect_mode"}
                s["effect_mode"] = v
                s["auto_effect"] = (v == "auto")
                if v == "off":
                    self.effect = "none"
                    s["effect"] = "none"
                if v == "auto":
                    self.random_effect()
                save_settings(s)
            elif action == "effect":
                v = str(val).lower()
                if v == "off":
                    s["effect_mode"] = "off"
                    s["auto_effect"] = False
                    self.effect = "none"
                elif v == "auto":
                    s["effect_mode"] = "auto"
                    s["auto_effect"] = True
                    self.random_effect()
                elif v == "cycle":
                    i = EFFECTS.index(self.effect) if self.effect in EFFECTS else 0
                    self.effect = EFFECTS[(i + 1) % len(EFFECTS)]
                    s["effect_mode"] = "fixed"
                    s["auto_effect"] = False
                elif v == "random":
                    self.random_effect()
                    s["effect_mode"] = "fixed"
                    s["auto_effect"] = False
                elif v in EFFECTS:
                    self.effect = v
                    if v != "none":
                        self._saved_effect = v
                    s["effect_mode"] = "fixed"
                    s["auto_effect"] = False
                else:
                    return {"ok": False, "error": "bad effect"}
                s["effect"] = self.effect
                save_settings(s)
            elif action == "source":
                v = str(val).lower()
                if v in ("clips", "camera"):
                    s["source"] = v
                    s["camera_mode"] = "full" if v == "camera" else "off"
                    s["camera_pip"] = False
                    save_settings(s)
                else:
                    return {"ok": False, "error": "bad source"}
            elif action == "pip":
                new_pip = bool(val) if isinstance(val, bool) else (s.get("camera_mode") != "pip")
                s["camera_pip"] = new_pip
                s["camera_mode"] = "pip" if new_pip else "off"
                s["source"] = "clips"
                save_settings(s)
            elif action == "shuffle":
                np.random.shuffle(self.playlist)
            elif action == "seek_random":
                self._want_seek_random = True
            elif action == "rescan":
                self.rescan(force=True)
            elif action == "delete":
                return self._cmd_delete(str(val))
            elif action == "delete_many":
                return self._cmd_delete_many(val if isinstance(val, list) else [])
            elif action == "settings":
                if isinstance(val, dict):
                    self.update_settings(val)
            else:
                return {"ok": False, "error": "unknown action %r" % action}
        return {"ok": True}

    def _delete_one(self, path):
        rp = os.path.realpath(os.path.expanduser(str(path)))
        allowed = [os.path.realpath(MEDIA_DIR)] + [os.path.realpath(r) for r in usb_roots()]
        if not any(rp == r or rp.startswith(r + os.sep) for r in allowed):
            return {"ok": False, "error": "path outside allowed roots"}
        if not os.path.isfile(rp):
            return {"ok": False, "error": "not a file"}
        stem = os.path.splitext(os.path.basename(rp))[0]
        try:
            mt = int(os.path.getmtime(rp))
            thumb_key = hashlib.md5(("%s:%d" % (rp, mt)).encode("utf-8", "ignore")).hexdigest()[:16] + ".jpg"
            thumb_path = os.path.join(THUMB_DIR, thumb_key)
        except OSError:
            thumb_path = None
        if self.cur_item and self.cur_item["path"] == rp:
            self._close_cap()
            self.cur_item = None
            self.cur = -1
        try:
            os.remove(rp)
            log("deleted:", rp)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        # Rimuove anche eventuali sorgenti omonimi in IMPORT_DIR (incoming/) per evitare ritrascodifica
        if os.path.isdir(IMPORT_DIR):
            try:
                for fn in os.listdir(IMPORT_DIR):
                    if fn.startswith("."):
                        continue
                    if os.path.splitext(fn)[0] == stem:
                        sp = os.path.join(IMPORT_DIR, fn)
                        if os.path.isfile(sp):
                            os.remove(sp)
                            log("deleted incoming source:", sp)
            except Exception as exc:
                log("delete incoming source warning:", exc)
        # Rimuove la thumbnail in cache
        if thumb_path and os.path.isfile(thumb_path):
            try:
                os.remove(thumb_path)
            except OSError:
                pass
        return {"ok": True}

    def _cmd_delete(self, path):
        res = self._delete_one(path)
        if not res.get("ok"):
            return res
        self.rescan(force=True)
        if self.media and self.cur_item is None:
            self.next_clip(1)
        return {"ok": True}

    def _cmd_delete_many(self, paths):
        seen = set()
        deleted = 0
        errors = []
        for p in paths:
            ps = str(p)
            if not ps or ps in seen:
                continue
            seen.add(ps)
            res = self._delete_one(ps)
            if res.get("ok"):
                deleted += 1
            else:
                errors.append("%s: %s" % (os.path.basename(ps), res.get("error", "err")))
        if deleted > 0:
            self.rescan(force=True)
            if self.media and self.cur_item is None:
                self.next_clip(1)
        if deleted == 0 and errors:
            return {"ok": False, "error": errors[0], "deleted": 0, "errors": errors}
        return {"ok": True, "deleted": deleted, "errors": errors}

    def update_settings(self, vals):
        s = self.settings
        num_keys = {"intensity", "clip_seconds", "seek_beats", "repeat_beats", "bars_per_clip", "effect_bars",
                    "clip_beats", "effect_beats", "effect_duration_beats", "beat_threshold", "camera_alpha", "camera_threshold",
                    "image_seconds", "canvas_w", "canvas_h", "fps_cap",
                    "audio_gain", "demo_bpm", "camera_index", "web_port", "web_port_https",
                    "camera_brightness", "camera_saturation", "camera_contrast", "camera_sharpness",
                    "transcode_cpu", "transcode_nice", "reactive_amount", "crossfade_seconds"}
        bool_keys = {"auto_effect", "camera_pip", "camera_reactive", "projection_calibration", "punch", "strobe",
                     "video_audio", "scan_bot_media", "fullscreen",
                     "transcode_enabled", "https_enabled", "reactive", "direct_write",
                     "show_fps", "random_start"}
        str_keys = {"mode", "effect", "source", "audio_source", "fit", "effect_mode", "effect_beat_action", "crossfade_mode", "camera_mode", "camera_input", "camera_blend", "gradient_color"}
        float_keys = {"intensity", "audio_gain", "crossfade_seconds", "reactive_amount", "beat_threshold", "camera_alpha", "camera_threshold"}
        with self.lock:
            for k, v in vals.items():
                if k == "enabled_effects" and isinstance(v, list):
                    s["enabled_effects"] = [str(e) for e in v if str(e) in EFFECTS and str(e) != "none"]
                elif k == "effect_audio_map" and isinstance(v, dict):
                    cur_map = dict(s.get("effect_audio_map") or {})
                    for fx_name, fx_cfg in v.items():
                        if fx_name in EFFECTS and isinstance(fx_cfg, dict):
                            merged = dict(self.get_effect_mapping(fx_name))
                            if fx_cfg.get("source") in ("beat_pulse", "bass", "mid", "high", "energy", "none"):
                                merged["source"] = fx_cfg["source"]
                            if "base" in fx_cfg:
                                try:
                                    merged["base"] = round(float(min(1.0, max(0.0, float(fx_cfg["base"])))), 2)
                                except Exception:
                                    pass
                            if "amount" in fx_cfg:
                                try:
                                    merged["amount"] = round(float(min(1.2, max(0.0, float(fx_cfg["amount"])))), 2)
                                except Exception:
                                    pass
                            cur_map[fx_name] = merged
                    s["effect_audio_map"] = cur_map
                elif k == "effect_params" and isinstance(v, dict):
                    cur_params = normalize_effect_params(s.get("effect_params"))
                    for fx_name, fx_cfg in v.items():
                        if fx_name in cur_params and isinstance(fx_cfg, dict):
                            cur_params[fx_name].update(fx_cfg)
                    s["effect_params"] = normalize_effect_params(cur_params)
                elif k == "projection_points":
                    s["projection_points"] = normalize_projection_points(v)
                elif k in num_keys:
                    try:
                        s[k] = float(v) if k in float_keys else int(float(v))
                    except Exception:
                        pass
                elif k in bool_keys:
                    s[k] = bool(v)
                elif k in str_keys:
                    s[k] = str(v)
            s["mode"] = normalize_mode(s.get("mode"))
            s["clip_seconds"] = int(min(9999, max(3, int(s.get("clip_seconds", 15) or 15))))
            if int(s.get("seek_beats", 0) or 0) not in BEAT_INTERVALS:
                s["seek_beats"] = 0
            if int(s.get("repeat_beats", 0) or 0) not in BEAT_INTERVALS:
                s["repeat_beats"] = 0
            if "mode" in vals and s.get("mode") == "beat" and s.get("source") != "camera" \
                    and (int(s.get("seek_beats", 0) or 0) > 0
                         or int(s.get("repeat_beats", 0) or 0) > 0):
                # Establish the anchor now; open_current() does the same for
                # clips opened later. Point expiry then replaces it.
                self._beats_since_seek = 0
                self._beats_since_repeat = 0
                self._want_seek_random = True
                self._want_repeat_point = False
            if s.get("effect") in EFFECTS:
                self.effect = s["effect"]
            if s.get("camera_mode") not in ("off", "overlay", "pip", "full"):
                s["camera_mode"] = "off"
            if s.get("camera_input") not in ("usb", "phone"):
                s["camera_input"] = "usb"
            if s.get("camera_blend") not in ("alpha", "luma", "thresh", "xor", "invert", "diff"):
                s["camera_blend"] = "alpha"
            if "camera_mode" in vals:
                cm = s["camera_mode"]
                s["source"] = "camera" if cm == "full" else "clips"
                s["camera_pip"] = (cm == "pip")
                if cm == "overlay" and float(s.get("camera_alpha", 0.0) or 0.0) < 0.05:
                    s["camera_alpha"] = 0.5
            elif "source" in vals:
                s["camera_mode"] = "full" if s.get("source") == "camera" else "off"
                s["camera_pip"] = False
            elif "camera_pip" in vals:
                s["camera_mode"] = "pip" if s.get("camera_pip") else "off"
                s["source"] = "clips"
            if s.get("source") not in ("clips", "camera"):
                s["source"] = "clips"
            asrc = str(s.get("audio_source", "auto") or "auto")
            if asrc not in ("auto", "demo", "off") and not asrc.startswith("hw:"):
                s["audio_source"] = "auto"
            if s.get("effect_beat_action") not in ("random", "toggle", "cycle"):
                s["effect_beat_action"] = "random"
            if s.get("crossfade_mode") not in ("smooth", "mix"):
                s["crossfade_mode"] = "smooth"
            if int(s.get("clip_beats", 16) or 0) not in BEAT_INTERVALS:
                s["clip_beats"] = 16
            if int(s.get("effect_beats", 8) or 0) not in BEAT_INTERVALS:
                s["effect_beats"] = 8
            if int(s.get("effect_duration_beats", 0) or 0) not in BEAT_INTERVALS:
                s["effect_duration_beats"] = 0
            s["effect_params"] = normalize_effect_params(s.get("effect_params"))
            s["beat_threshold"] = round(float(min(4.5, max(0.5, s.get("beat_threshold", 2.0) or 2.0))), 2)
            s["audio_gain"] = round(float(min(16.0, max(0.05, s.get("audio_gain", 4.0) if s.get("audio_gain") is not None else 4.0))), 3)
            s["camera_alpha"] = round(float(min(1.0, max(0.0, s.get("camera_alpha", 0.5) or 0.0))), 2)
            s["camera_threshold"] = round(float(min(1.0, max(0.0, s.get("camera_threshold", 0.35) if s.get("camera_threshold") is not None else 0.35))), 2)
            for _ck in ("camera_brightness", "camera_saturation", "camera_contrast", "camera_sharpness"):
                try:
                    s[_ck] = int(min(255, max(0, int(float(s.get(_ck, 127))))))
                except (TypeError, ValueError, OverflowError):
                    s[_ck] = 127
            if s.get("fit") not in ("cover", "contain"):
                s["fit"] = "cover"
            gc_val = str(s.get("gradient_color", "#ff2288") or "#ff2288").strip().lower()
            if not re.match(r"^#[0-9a-f]{6}$", gc_val):
                gc_val = "#ff2288"
            s["gradient_color"] = gc_val
            if s.get("effect_mode") not in ("auto", "fixed", "off"):
                s["effect_mode"] = "auto" if s.get("auto_effect", True) else "fixed"
            if s.get("effect_mode") == "off":
                self.effect = "none"
                s["effect"] = "none"
            elif s.get("effect") in EFFECTS:
                self.effect = s.get("effect")
            s["reactive_amount"] = float(min(1.0, max(0.0, s.get("reactive_amount", 0.7) or 0)))
            s["intensity"] = float(min(1.0, max(0.0, s.get("intensity", 0.7))))
            s["crossfade_seconds"] = float(min(5.0, max(0.0, s.get("crossfade_seconds", 1.2) or 0.0)))
        save_settings(s)
        if any(k in vals for k in ("camera_brightness", "camera_saturation", "camera_contrast", "camera_sharpness")) and getattr(self, "camera", None) is not None:
            try:
                self.camera.set_controls({
                    "brightness": s.get("camera_brightness", 127),
                    "saturation": s.get("camera_saturation", 127),
                    "contrast": s.get("camera_contrast", 127),
                    "sharpness": s.get("camera_sharpness", 127),
                })
            except Exception as exc:
                log("camera controls update warning:", exc)
        if "effect_params" in vals and getattr(self, "gst", None) is not None:
            try:
                self.gst.set_effect_params(s["effect_params"])
            except Exception as exc:
                log("effect params update warning:", exc)
        if "projection_points" in vals and getattr(self, "gst", None) is not None:
            try:
                self.gst.set_projection_points(s["projection_points"])
            except Exception as exc:
                log("projection update warning:", exc)
        if "projection_calibration" in vals and getattr(self, "gst", None) is not None:
            try:
                self.gst.set_calibration_mode(s.get("projection_calibration", False))
            except Exception as exc:
                log("projection grid warning:", exc)
        if "fit" in vals and getattr(self, "gst", None) is not None:
            try:
                self.gst.set_fit_mode(s.get("fit", "contain"))
            except Exception as exc:
                log("video fit update warning:", exc)

    def poll_cmd_queue(self):
        try:
            st = os.stat(CMD_QUEUE_PATH)
        except OSError:
            return
        if self._cmd_inode != st.st_ino or st.st_size < self._cmd_offset:
            self._cmd_inode = st.st_ino
            self._cmd_offset = 0
        if st.st_size == self._cmd_offset:
            return
        try:
            with open(CMD_QUEUE_PATH, "r", encoding="utf-8") as f:
                f.seek(self._cmd_offset)
                lines = f.readlines()
                self._cmd_offset = f.tell()
        except Exception:
            return
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except Exception:
                continue
            r = self.apply_cmd(cmd)
            log("queue cmd:", cmd, "->", r)
        # commands consumed: truncate so restarts don't replay history
        try:
            with open(CMD_QUEUE_PATH, "w", encoding="utf-8"):
                pass
            _st = os.stat(CMD_QUEUE_PATH)
            self._cmd_inode = _st.st_ino
            self._cmd_offset = 0
        except OSError:
            pass

    # ---------- frame production
    def base_frame(self, tw, th, t_sec):
        src = self.settings.get("source", "clips")
        fit = self.settings.get("fit", "cover")
        if src == "camera":
            fr = self.camera.get()
            if fr is not None:
                return fit_frame(fr, tw, th, fit)
            # fall through to clips / testcard
        if self.cur_item is None:
            return self.testcard(tw, th, t_sec)
        if self.cur_item["kind"] == "image":
            if self.still is None:
                return self.testcard(tw, th, t_sec)
            if fit == "contain":
                return contain_resize(self.still, tw, th)
            # slow zoom-in by 12% over its duration
            dur = max(1.0, float(self.settings.get("image_seconds", 8) or 8))
            prog = min(1.0, (t_sec - self.clip_started) / dur)
            zoom = 1.0 + 0.12 * prog
            h, w = self.still.shape[:2]
            cw, ch = int(w / zoom), int(h / zoom)
            x0 = max(0, (w - cw) // 2)
            y0 = max(0, (h - ch) // 2)
            crop = self.still[y0:y0 + ch, x0:x0 + cw]
            return cover_resize(crop, tw, th)
        if self.cap is not None:
            ok, fr = self.cap.read()
            if not ok or fr is None:
                return None  # EOF signal
            return fit_frame(fr, tw, th, fit)
        return self.testcard(tw, th, t_sec)

    def testcard(self, tw, th, t_sec):
        img = np.zeros((th, tw, 3), dtype=np.uint8)
        img[:] = (32, 32, 48)
        bands = [(200, 40, 40), (40, 200, 40), (40, 40, 220), (220, 200, 40)]
        for i, c in enumerate(bands):
            x0 = int(tw * (i / 4.0))
            x1 = int(tw * ((i + 1) / 4.0))
            img[:, x0:x1] = c
        cv2.putText(img, "VJ SERVER - nessun media / camera non disponibile",
                    (20, th // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        cv2.putText(img, time.strftime("%H:%M:%S"),
                    (20, th // 2 + 34), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 1)
        return img

    def overlay_pip(self, frame):
        if not self.settings.get("camera_pip"):
            return frame
        cam = self.camera.get()
        if cam is None:
            return frame
        h, w = frame.shape[:2]
        pw, ph = w // 4, h // 4
        pip = cover_resize(cam, pw, ph)
        x0, y0 = w - pw - 10, h - ph - 10
        frame[y0:y0 + ph, x0:x0 + pw] = pip
        cv2.rectangle(frame, (x0, y0), (x0 + pw, y0 + ph), (255, 255, 255), 2)
        return frame

    def audio_snapshot(self):
        bc = int(self.beat.beat_count)
        return {
            "bpm": round(float(self.beat.bpm), 1),
            "confidence": round(float(self.beat.confidence), 2),
            "level": round(float(self.beat.level), 3),
            "energy": round(float(self.beat.energy), 3),
            "bass": round(float(self.beat.bass), 3),
            "mid": round(float(self.beat.mid), 3),
            "high": round(float(self.beat.high), 3),
            "beat_pulse": round(float(self.beat.beat_pulse), 2),
            "beat_phase": round(float(self.beat.beat_phase), 3),
            "beat_locked": bool(self.beat.pll_locked),
            "beat_err_ms": round(float(self.beat.last_phase_err_ms), 1),
            "beat_band": str(getattr(self.beat, "active_band", "mix")),
            "onset_flux": round(float(self.beat.onset_flux), 4),
            "onset_mean": round(float(self.beat.onset_mean), 4),
            "onset_std": round(float(self.beat.onset_std), 4),
            "onset_thr": round(float(self.beat.onset_thr), 4),
            "onset_hit_seq": int(self.beat.onset_hit_seq),
            "beat_count": bc,
            "beat_in_32": ((bc - 1) % 32 + 1) if bc > 0 else 0,
            "bar_count": int(self.beat.bar_count),
            "source": self.beat.source_label,
            "fps": round(float(self.fps), 1),
            "effect": self.effect,
            "clip": (os.path.basename(self.cur_item["path"]) if self.cur_item else None),
            "mode_effective": self.effective_mode(),
            "fallback_reason": self.fallback_reason,
            "paused": self.paused,
        }

    # ---------- state snapshot
    def snapshot(self):
        with self.lock:
            eff_maps = {e: self.get_effect_mapping(e) for e in EFFECTS}
            bc = int(self.beat.beat_count)
            # CMA free from /proc/meminfo (static method on renderer class)
            try:
                from vj_gst_renderer import GStreamerRenderer
                cma_free = GStreamerRenderer._cma_free_kb()
            except Exception:
                cma_free = None
            return {
                "ts": time.time(),
                "mode_setting": self.settings.get("mode"),
                "mode_effective": self.effective_mode(),
                "fallback_reason": self.fallback_reason,
                "effect": self.effect,
                "effect_mode": self.effect_mode(),
                "effect_maps": eff_maps,
                "paused": self.paused,
                "source": self.settings.get("source"),
                "audio_source": self.beat.source_label,
                "audio_devices": list(self.beat.devices_cache),
                "bpm": round(float(self.beat.bpm), 1),
                "confidence": round(float(self.beat.confidence), 2),
                "level": round(float(self.beat.level), 3),
                "energy": round(float(self.beat.energy), 3),
                "bass": round(float(self.beat.bass), 3),
                "mid": round(float(self.beat.mid), 3),
                "high": round(float(self.beat.high), 3),
                "beat_pulse": round(float(self.beat.beat_pulse), 2),
                "beat_count": bc,
                "beat_in_32": ((bc - 1) % 32 + 1) if bc > 0 else 0,
                "bar_count": int(self.beat.bar_count),
                "fps": round(float(self.fps), 1),
                "show_fps": bool(self.settings.get("show_fps", True)),
                "renderer": "gstreamer",
                "cma_free_kb": cma_free,
                "camera_available": bool(self.camera.available or self.camera.phone_fresh()),
                "usb_camera": bool(self.camera.available),
                "phone_fresh": bool(self.camera.phone_fresh()),
                "transcode": {
                    "enabled": bool(self.settings.get("transcode_enabled", True)),
                    "current": self.transcoder.current,
                    "progress": int(self.transcoder.progress),
                    "done": int(self.transcoder.done),
                    "queue": int(self.transcoder.queue_count),
                    "cpu": self.settings.get("transcode_cpu", 3),
                    "error": self.transcoder.error,
                },
                "clip": (os.path.basename(self.cur_item["path"]) if self.cur_item else None),
                "clip_root": (self.cur_item["root"] if self.cur_item else None),
                "index": int(self.cur),
                "count": len(self.media),
                "media": [{"name": os.path.basename(m["path"]), "kind": m["kind"],
                           "root": m["root"], "path": m["path"],
                           "size": int(m.get("size") or 0),
                           "mtime": int(m.get("mtime") or 0)} for m in self.media[:300]],
                "settings": dict(self.settings),
                "effects": EFFECTS,
                "modes": MODES,
            }

    def write_state(self):
        try:
            tmp = STATE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.snapshot(), f)
            os.replace(tmp, STATE_PATH)
        except Exception:
            pass

    def _fit_canvas(self, sw, sh):
        """Canvas geometry. Fullscreen = whole screen (best-fit: frames are
        contain/cover-fitted into it). Windowed = screen aspect capped by
        canvas_w/canvas_h (the fps-friendly small window)."""
        maxw = int(self.settings.get("canvas_w", 640) or 640)
        maxh = int(self.settings.get("canvas_h", 480) or 480)
        if sw <= 0 or sh <= 0:
            return maxw, maxh
        s = min(1.0, maxw / float(sw), maxh / float(sh))
        cw = max(2, int(sw * s) // 2 * 2)
        ch = max(2, int(sh * s) // 2 * 2)
        return cw, ch

    # ---------- main loop
    def run(self):
        return self.run_gst()

    def _cam_push_loop(self):
        """Dedicated 20 Hz camera pusher thread decoupled from main-loop SD I/O (rescan/write_state)."""
        while self.running:
            gst = self.gst
            if gst is not None and getattr(gst, "_camera_mode", None) is not None:
                ci = str(self.settings.get("camera_input", "usb") or "usb")
                rgba = self.camera.get_rgba(preferred=ci)
                if rgba is not None:
                    try:
                        gst.push_camera_frame(rgba)
                    except Exception:
                        pass
                time.sleep(0.05)
            else:
                time.sleep(0.12)

    def run_gst(self):
        import sys
        if BASE_DIR not in sys.path:
            sys.path.insert(0, BASE_DIR)
        from vj_gst_renderer import GStreamerRenderer, EFFECT_SHADERS

        os.makedirs(MEDIA_DIR, exist_ok=True)
        self.gst = GStreamerRenderer(self.settings)
        self.fps_overlay = X11FpsOverlay()
        self.fps_overlay._init_x11()
        self._gst_mode = True
        self._gst_bad = set()
        self._gst_shaders = set(EFFECT_SHADERS.keys())
        self.preview_jpg = None

        self.rescan(force=True)
        if not self.beat.is_alive():
            self.beat.start()
        if not self.transcoder.is_alive():
            self.transcoder.start()
        self._cam_push_thread = threading.Thread(target=self._cam_push_loop, daemon=True)
        self._cam_push_thread.start()
        self.camera.set_controls({
            "brightness": self.settings.get("camera_brightness", 127),
            "saturation": self.settings.get("camera_saturation", 127),
            "contrast": self.settings.get("camera_contrast", 127),
            "sharpness": self.settings.get("camera_sharpness", 127),
        })
        if (self.settings.get("camera_mode", "off") != "off" and self.settings.get("camera_input", "usb") == "usb"):
            self.camera.set_active(True)
            if not self.camera.is_alive():
                self.camera.start()

        if self.media:
            self.next_clip(1)

        if self.cur_item is None:
            log("gst: nessun video riproducibile al momento, in attesa di media...")

        log("renderer=gstreamer (Mali-400 EGL zero-copy + glvideomixer crossfade) mode=%s" % self.settings.get("mode"))
        self._loop_beat_mono = time.monotonic()
        self._wd_fps = 1.0
        self._wd_phase = "start"
        wd_start = time.monotonic()
        def _dump_wd_diag(reason):
            try:
                g = self.gst
                g_phase = getattr(g, "_phase", "?") if g is not None else "none"
                g_file = os.path.basename(getattr(g, "current_file", "") or "") if g is not None else ""
                g_fx = getattr(g, "current_effect", "?") if g is not None else ""
                dm = g._dmabuf_count() if g is not None else -1
                cma = g._cma_free_kb() if g is not None else None
                log(
                    f"[HARD-WATCHDOG] {reason} phase={self._wd_phase} gst={g_phase} "
                    f"clip={g_file} fx={g_fx} fps={self._wd_fps:.1f} dmabuf={dm} cma_kb={cma} -> os._exit(1)"
                )
            except Exception as _we:
                log(f"[HARD-WATCHDOG] {reason} (diag err: {_we}) -> os._exit(1)")
            try:
                sys.stdout.flush()
                sys.stderr.write(f"\n=== HARD-WATCHDOG TRACEBACK ({reason}) ===\n")
                faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
                sys.stderr.flush()
            except Exception:
                pass
            os._exit(1)
        def _hard_watchdog():
            zero_since = None
            while self.running:
                time.sleep(2.0)
                now_m = time.monotonic()
                if now_m - wd_start < 20.0:
                    zero_since = None
                    continue
                if now_m - self._loop_beat_mono > 12.0:
                    _dump_wd_diag("main loop stalled >12s (deadlock)")
                if not self.paused and self.media and self.settings.get("source") != "camera":
                    if self._wd_fps <= 0.1:
                        if zero_since is None:
                            zero_since = now_m
                        elif now_m - zero_since > 12.0:
                            _dump_wd_diag("0 FPS for >12s")
                    else:
                        zero_since = None
                else:
                    zero_since = None
        threading.Thread(target=_hard_watchdog, daemon=True).start()
        last_int_t = 0.0
        last_osd_t = 0.0
        last_cam_push = 0.0
        zero_fps_since = None
        while self.running:
            self._loop_beat_mono = time.monotonic()
            self._wd_phase = "cmd"
            self.poll_cmd_queue()
            self._wd_phase = "rescan"
            self.rescan()
            self._wd_phase = "bars"
            self.handle_bars()
            if self._want_clip_cmd is not None:
                self._wd_phase = "clip_cmd"
                with self.lock:
                    _ccmd = self._want_clip_cmd
                    self._want_clip_cmd = None
                if _ccmd[0] == "next":
                    self.next_clip(_ccmd[1])
                elif _ccmd[0] == "play":
                    if 0 <= _ccmd[1] < len(self.media):
                        self.cur = _ccmd[1]
                        self.open_current()
            if self._want_seek_random:
                # New point wins over a queued repeat on the same beat.
                self._wd_phase = "seek_new"
                self._want_seek_random = False
                self._want_repeat_point = False
                self._beats_since_seek = 0
                self._beats_since_repeat = 0
                self.gst.seek_new_random()
            elif self._want_repeat_point:
                self._wd_phase = "seek_repeat"
                self._want_repeat_point = False
                self._beats_since_repeat = 0
                self.gst.seek_repeat_random()

            if self.media and self.cur_item is None and self.settings.get("source") != "camera":
                self._wd_phase = "initial_clip"
                self.next_clip(1)
                if self.cur_item is None:
                    self._gst_bad.clear()
                    time.sleep(1.0)
                    continue

            # In mix mode, keep the current deck alive at EOS while waiting for
            # the next beat/timer transition; otherwise EOS removes its last
            # frame before the replacement decoder is ready. Full mode is the
            # exception: EOS must surface here so it can choose the next clip.
            _mode_now = self.effective_mode()
            self.gst.loop = (_mode_now == "timed"
                             or (self.settings.get("crossfade_mode") == "mix"
                                 and _mode_now != "full"))
            self._wd_phase = "poll"
            ev = self.gst.poll()
            if ev == "error":
                self._wd_phase = "ev_error"
                if self.cur_item:
                    self._gst_bad.add(self.cur_item["path"])
                self.next_clip(1)
            elif ev == "eos":
                self._wd_phase = "ev_eos"
                if self.effective_mode() == "full":
                    self.random_clip(random_start=False)
                else:
                    self.next_clip(1)

            # Camera telefono/webcam nel renderer GPU: overlay trasparente, PiP o schermo intero (on-demand)
            _cm_cfg = str(self.settings.get("camera_mode", "off") or "off")
            _cam_mode = _cm_cfg if _cm_cfg in ("overlay", "pip", "full") else None
            _cam_input = str(self.settings.get("camera_input", "usb") or "usb")
            _cam_blend = str(self.settings.get("camera_blend", "alpha") or "alpha")
            _cam_thresh = float(self.settings.get("camera_threshold", 0.35) if self.settings.get("camera_threshold") is not None else 0.35)
            _cam_alpha = float(self.settings.get("camera_alpha", 0.5) or 0.5)
            if _cam_mode == "overlay":
                if self.settings.get("camera_reactive"):
                    _cp = max(float(self.beat.bass), float(self.beat.beat_pulse))
                    _eff_alpha = min(1.0, max(0.05, _cam_alpha * (0.20 + 1.15 * _cp)))
                else:
                    _eff_alpha = _cam_alpha
            else:
                _eff_alpha = 1.0
            _need_usb = bool(_cam_mode and _cam_input == "usb")
            self.camera.set_active(_need_usb)
            if _need_usb and not self.camera.is_alive():
                self.camera.start()
            now = time.time()
            if _cam_mode:
                _rgba = self.camera.get_rgba(preferred=_cam_input)
                if _rgba is not None:
                    if getattr(self.gst, "pipeline", None) is None and self.media:
                        self.next_clip(1)
                    try:
                        if getattr(self.gst, "mixer", None) is None:
                            # Il deck camera richiede la pipeline persistente (mix/glvideomixer):
                            # in smooth (single-deck) il mixer non esiste -> forza mix e ricrea la pipeline
                            log("camera: passaggio a pipeline persistente (mix) per il deck camera")
                            self.settings["crossfade_mode"] = "mix"
                            save_settings(self.settings)
                            self.next_clip(1)
                        if getattr(self.gst, "_camera_mode", None) != _cam_mode:
                            self.gst.set_camera_mode(_cam_mode, alpha=_eff_alpha, blend=_cam_blend, thresh=_cam_thresh)
                        else:
                            self.gst.set_camera_alpha(_eff_alpha)
                            if getattr(self.gst, "_camera_blend", "alpha") != _cam_blend:
                                self.gst.set_camera_blend(_cam_blend)
                            if abs(getattr(self.gst, "_camera_thresh", 0.35) - _cam_thresh) > 0.005:
                                self.gst.set_camera_threshold(_cam_thresh)
                    except Exception as _exc:
                        log("camera gst error:", _exc)
                else:
                    if getattr(self.gst, "_camera_mode", None) is not None:
                        try:
                            self.gst.set_camera_mode(None)
                        except Exception:
                            pass
            elif getattr(self.gst, "_camera_mode", None) is not None:
                try:
                    self.gst.set_camera_mode(None)
                except Exception:
                    pass
            if not self.paused and self.settings.get("source") != "camera" and self.cur_item:
                mode = self.effective_mode()
                elapsed = now - self.clip_started
                if mode == "timed":
                    if elapsed > float(self.settings.get("clip_seconds", 15) or 15):
                        self._wd_phase = "timed_switch"
                        if self.effect_mode() == "auto":
                            self.random_effect()
                        self.random_clip(random_start=bool(self.settings.get("random_start", True)))

            if self.paused != self.gst.paused:
                self._wd_phase = "pause"
                self.gst.pause(self.paused)

            self._wd_phase = "effect"
            fx = self._gst_effect()
            _gcol = str(self.settings.get("gradient_color", "#ff2288") or "#ff2288")
            if getattr(self.gst, "_grad_hex", None) != _gcol:
                self.gst.set_gradient_color(_gcol)
            if self.cur_item and fx != self.gst.current_effect:
                self.gst.set_effect(fx)

            if now - last_int_t >= 0.08:
                self._wd_phase = "intensity"
                last_int_t = now
                _eff_int = self.compute_effect_intensity(fx)
                self.gst.set_intensity(_eff_int)

            self._wd_phase = "fps"
            self.fps = self.gst.get_fps()
            self._wd_fps = float(self.fps)
            self.preview_jpg = None

            # Self-healing watchdog: if 0 FPS persists >15s while unpaused with media, exit for clean systemd restart
            if not self.paused and self.media and self.settings.get("source") != "camera":
                if self.fps <= 0.1:
                    if zero_fps_since is None:
                        zero_fps_since = now
                    elif now - zero_fps_since > 15.0:
                        log("[WATCHDOG] 0 FPS for >15s -> exiting for clean systemd restart")
                        os._exit(1)
                else:
                    zero_fps_since = None
            else:
                zero_fps_since = None

            if now - last_osd_t >= 0.5:
                self._wd_phase = "osd"
                last_osd_t = now
                if self.fps_overlay is not None:
                    self.fps_overlay.update(self.fps, bool(self.settings.get("show_fps", True)))

            if now - self._last_state >= 1.0:
                self._wd_phase = "write_state"
                self._last_state = now
                self.write_state()

            self._wd_phase = "sleep"
            self._loop_beat_mono = time.monotonic()
            time.sleep(0.033)

        self.shutdown()

    def camera_pip_toggle(self):
        self.settings["camera_pip"] = not bool(self.settings.get("camera_pip"))
        save_settings(self.settings)

    def shutdown(self):
        self.beat.stop()
        self.transcoder.stop()
        self.camera.stop()
        self._close_cap()
        if getattr(self, "fps_overlay", None) is not None:
            try:
                self.fps_overlay.close()
            except Exception:
                pass
            self.fps_overlay = None
        if getattr(self, "gst", None) is not None:
            try:
                self.gst.cleanup()
            except Exception:
                pass
            self.gst = None
        log("VJ stopped")


# ---------------------------------------------------------------- web UI
HTML = r"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>MX9 VJ</title>
<style>
:root{--bg:#0b0c10;--card:#14161d;--card2:#1c1f29;--line:#262a36;--txt:#eef1f6;--mut:#8b93a7;--acc:#00e5a0;--acc2:#ff8a00;--red:#e04f5f;--r:10px}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.4 system-ui,-apple-system,sans-serif;padding:10px;max-width:960px;margin-inline:auto}
header{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;padding:10px 14px;background:var(--card);border:1px solid var(--line);border-radius:var(--r);margin-bottom:10px}
.brand{display:flex;align-items:center;gap:8px;font-weight:700;letter-spacing:.4px}
.dot{width:10px;height:10px;border-radius:50%;background:#333;transition:transform .08s,background .08s}
.pills{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.pill{background:var(--card2);border:1px solid var(--line);border-radius:999px;padding:4px 10px;font-size:12px;color:var(--mut);display:inline-flex;align-items:center;gap:6px}
.pill b{color:var(--txt);font-variant-numeric:tabular-nums}
.pill.btn{cursor:pointer;user-select:none}
.pill.btn.on{border-color:var(--acc);color:var(--acc)}
.grid{display:grid;grid-template-columns:1fr;gap:10px}
@media(min-width:740px){.grid{grid-template-columns:1fr 1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:12px}
.card.full{grid-column:1/-1}
.ctitle{display:flex;align-items:center;justify-content:space-between;margin:0 0 10px;font-size:12px;text-transform:uppercase;letter-spacing:.8px;color:var(--mut);font-weight:700}
.row{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:8px 0}
.row:last-child{margin-bottom:0}
button{background:var(--card2);color:var(--txt);border:1px solid var(--line);border-radius:8px;padding:8px 12px;font:inherit;cursor:pointer;transition:background .12s,border-color .12s}
button:hover{border-color:#444b5e}
button.on{background:var(--acc);color:#06120d;border-color:var(--acc);font-weight:600}
button.warn.on{background:var(--acc2);color:#140b00;border-color:var(--acc2)}
button.red{background:#2b1518;border-color:#522229;color:#ff9aa5;padding:5px 9px}
button.sm{padding:5px 9px;font-size:12px}
.seg{display:inline-flex;background:#0e1015;border:1px solid var(--line);border-radius:8px;padding:2px;gap:2px}
.seg button{border:0;background:transparent;padding:5px 9px;font-size:12px;border-radius:6px;color:var(--mut)}
.seg button.on{background:var(--acc);color:#06120d}
select,input[type=number]{background:#0e1015;color:var(--txt);border:1px solid var(--line);border-radius:7px;padding:6px 8px;font:inherit}
input[type=range]{accent-color:var(--acc);cursor:pointer}
.sl{display:flex;align-items:center;gap:8px;flex:1;min-width:170px;font-size:12px;color:var(--mut)}
.sl input[type=range]{flex:1;min-width:60px}
.sl b{color:var(--txt);min-width:38px;text-align:right;font-variant-numeric:tabular-nums;flex-shrink:0}
.meters{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:8px 0}
.m{background:#0e1015;border:1px solid var(--line);border-radius:8px;padding:7px 8px}
.mtop{display:flex;justify-content:space-between;font-size:11px;color:var(--mut);margin-bottom:5px}
.mbar{height:7px;background:#1d212b;border-radius:4px;overflow:hidden}
.mfill{height:100%;width:0%;background:var(--acc);transition:width .08s linear}
.mfill.mid{background:#38bdf8}.mfill.high{background:#c084fc}.mfill.lvl{background:var(--acc2)}
.bstrip{display:grid;grid-template-columns:repeat(16,1fr);gap:3px;margin:8px 0}
.bcell{height:6px;border-radius:2px;background:#1d212b}
.bcell.m4{background:#293042}
.bcell.cur{background:var(--acc);box-shadow:0 0 6px var(--acc)}
.fxgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:6px;margin:8px 0}
.fxtile{display:flex;align-items:center;gap:6px;background:var(--card2);border:1px solid var(--line);border-radius:8px;padding:6px 8px;font-size:12px;text-transform:capitalize;cursor:pointer;transition:background .12s,border-color .12s}
.fxtile:hover{border-color:#444b5e}
.fxtile.on{background:var(--acc);color:#06120d;border-color:var(--acc);font-weight:600}
.fxtile input[type=checkbox]{accent-color:#06120d;width:15px;height:15px;cursor:pointer;margin:0;flex-shrink:0}
.fxtile span{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mapcard{background:#0e1015;border:1px solid var(--line);border-radius:8px;padding:10px;margin-top:8px}
.list{list-style:none;padding:0;margin:8px 0 0;max-height:240px;overflow:auto}
.list li{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 8px;border-bottom:1px solid #1b1e28;font-size:13px}
.list li.cur{background:#16241f;border-radius:6px}
.thumb{width:56px;height:32px;object-fit:cover;border-radius:5px;background:#0e1015;border:1px solid var(--line);flex-shrink:0;cursor:pointer}
.tcbox{background:#0e1015;border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin:8px 0;font-size:12px}
.clipname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;cursor:pointer}
.mut{color:var(--mut);font-size:12px}
.helper{color:var(--mut);font-size:12px;line-height:1.45;margin:4px 0 8px}
.paramgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:8px;margin-top:8px}
.param{background:#0e1015;border:1px solid var(--line);border-radius:8px;padding:8px}
.param label{display:block;color:var(--mut);font-size:12px;margin-bottom:5px}
.param .sl{min-width:0}
.param select{width:100%}
.kbd{font-size:11px;color:#b9c1d2;background:var(--card2);border:1px solid var(--line);padding:2px 6px;border-radius:6px}
details summary{cursor:pointer;list-style:none;display:flex;align-items:center;justify-content:space-between}
details summary::-webkit-details-marker{display:none}
.fold{border:1px solid var(--line);border-radius:8px;background:#0e1015;padding:9px 10px;margin-top:8px}
.fold>summary{font-size:13px;font-weight:650;color:var(--txt)}
.fold[open]>summary{padding-bottom:7px;border-bottom:1px solid var(--line)}
.foldhint{font-size:11px;color:var(--mut);font-weight:400;margin-left:auto;padding-left:8px}
.beatchoices{display:flex;flex-wrap:wrap;gap:3px;margin-top:4px}
.beatchoices button{padding:3px 6px;min-width:31px;font-size:10px;line-height:1.2;border-radius:6px}
.beatchoices button.on{background:var(--acc);color:#07120d;border-color:var(--acc);font-weight:700}
.beatparam{padding:6px!important}.beatparam label{margin:0!important;font-size:11px!important}
#toast{position:fixed;z-index:99;left:50%;bottom:18px;transform:translate(-50%,12px);opacity:0;pointer-events:none;background:#17211d;color:var(--txt);border:1px solid var(--acc);border-radius:9px;padding:10px 14px;box-shadow:0 8px 28px #0009;transition:.18s;max-width:min(90vw,520px);font-size:13px}
#toast.show{opacity:1;transform:translate(-50%,0)}#toast.err{border-color:var(--red);background:#281719}
/* --- layout minimale --- */
body{font-size:13px;line-height:1.35;padding:6px;max-width:1240px}
header{padding:7px 10px;margin-bottom:6px;position:sticky;top:6px;z-index:50}
.grid{gap:6px;align-items:start;grid-template-columns:1fr}
.card{padding:9px;border-radius:8px}
.ctitle{margin-bottom:6px}
.row{margin:5px 0;gap:5px}
button{padding:6px 10px;border-radius:7px}
button.sm{padding:4px 8px}
.seg button{padding:4px 8px}
select,input[type=number]{padding:4px 7px}
.helper{font-size:11px;margin:2px 0 6px}
.pill{padding:3px 8px}
#hclip{max-width:340px!important}
.meters{gap:5px;margin:5px 0}
.m{padding:5px 7px}
.mbar{height:5px}
.bstrip{gap:2px;margin:5px 0}
.bcell{height:4px}
.fxgrid{gap:4px;margin:5px 0}
.fxtile{padding:5px 7px;border-radius:6px}
.mapcard{padding:8px;margin-top:6px}
.paramgrid{gap:6px;margin-top:6px}
.param{padding:6px;border-radius:6px}
.fold{padding:7px 8px;margin-top:6px;border-radius:6px}
.fold[open]>summary{padding-bottom:5px}
.list{max-height:200px}
.list li{padding:4px 6px}
#toast{padding:7px 11px}
/* --- layout ottimizzato --- */
#triggergrid{margin-top:0}
#triggergrid .helper{display:none}
.beatchoices{display:grid;grid-template-columns:repeat(6,1fr);gap:3px;margin-top:4px}
.beatchoices button{min-width:0;padding:4px 2px}
.fxgrid{grid-template-columns:repeat(auto-fill,minmax(140px,1fr))}
details.card>summary.ctitle{margin-bottom:0}
details.card[open]>summary.ctitle{margin-bottom:6px}
details.card>summary.ctitle::after{content:"▾";color:var(--mut);padding-left:8px}
details.card:not([open])>summary.ctitle::after{content:"▸";color:var(--mut);padding-left:8px}
/* piatto, niente tendine: solo Effetti resta collassabile */
.fold{border:0;border-top:1px solid var(--line);background:transparent;border-radius:0;padding:8px 0 0;margin-top:8px}
.foldtitle{display:flex;align-items:center;justify-content:space-between;font-size:13px;font-weight:650;color:var(--txt);padding-bottom:6px;margin-bottom:6px}
details.card>summary.ctitle{justify-content:flex-start}
details.card>summary.ctitle .mut{margin-left:auto;text-align:right;white-space:nowrap}
details.card>summary.ctitle .mut~.mut{margin-left:8px}
details.fold>summary.foldtitle::after{content:"▾";color:var(--mut);padding-left:8px;flex-shrink:0}
details.fold:not([open])>summary.foldtitle::after{content:"▸";color:var(--mut);padding-left:8px;flex-shrink:0}
/* libreria a griglia */
#media{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px;max-height:none;overflow:visible}
#media li{position:relative;display:flex;flex-direction:column;gap:5px;padding:6px;border:1px solid var(--line);border-radius:8px;background:#0e1015}
#media li:hover{border-color:#444b5e}
#media li.cur{border-color:var(--acc);background:#16241f}
#media li.sel{border-color:#fb923c;background:#241c14}
#media .clipsel{position:absolute;top:10px;left:10px;z-index:2;width:18px;height:18px;accent-color:#fb923c;cursor:pointer;margin:0}
#media .clipmeta{font-size:10px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#media .thumb{width:100%;height:auto;aspect-ratio:16/9}
#media .clipname{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:11px;line-height:1.3;min-height:2.6em}
#media li button.red{position:absolute;top:10px;right:10px;padding:2px 7px;opacity:.9}
#media.listview{grid-template-columns:1fr;gap:4px}
#media.listview li{flex-direction:row;align-items:center}
#media.listview .clipsel{position:static;flex-shrink:0}
#media.listview .thumb{width:88px}
#media.listview .clipname{flex:1;-webkit-line-clamp:1;min-height:0}
#media.listview .clipmeta{margin-left:6px;flex-shrink:0}
#media.listview li button.red{position:static;margin-left:auto}
/* separazione chiara dei blocchi: palette elegante e coesa */
.card{border-color:#3d4457}
#card-audio{border-left:4px solid #22d3ee}
#card-audio .ctitle>span:first-child{color:#22d3ee}
#card-playback{border-left:4px solid #4ade80}
#card-playback .ctitle>span:first-child{color:#4ade80}
#card-trigger{border-left:4px solid #fbbf24}
#card-trigger .ctitle>span:first-child{color:#fbbf24}
#card-effects{border-left:4px solid #c084fc}
#card-effects .ctitle>span:first-child{color:#c084fc}
#card-library{border-left:4px solid #fb923c}
#card-library .ctitle>span:first-child{color:#fb923c}
#warpsection{border-left:4px solid #fda4af}
#warpsection .ctitle>span:first-child{color:#fda4af}
#gensettings{border-left:4px solid #818cf8}
#gensettings .ctitle>span:first-child{color:#818cf8}
</style></head><body>

<header>
  <div class="brand">
    <span id="beatled" class="dot"></span>
    <span>MX9 VJ</span>
    <span id="hclip" class="mut" style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">-</span>
  </div>
  <div class="pills">
    <span class="pill">FPS <b id="hfps">0</b></span>
    <span id="bosd" class="pill btn" onclick="toggleOsd()">OSD FPS</span>
    <span class="pill" id="hdatetime">--:--:--</span>
    <span class="pill" id="hstatus">-</span>
  </div>
</header>

<div class="grid">
  <details class="card" open id="card-audio">
    <summary class="ctitle"><span>Audio &amp; Beat Engine</span><span id="audio-hint" class="mut">-</span><span id="asrc_lbl" class="mut">-</span></summary>
    <div class="helper">Il battito alimenta gli eventi e i livelli audio guidano gli effetti. Se la confidenza è bassa, alza il Gain; se i colpi falsi sono frequenti, alza la Soglia.</div>
    <details class="fold" open id="analysissection">
      <summary class="foldtitle">Analisi audio <span class="foldhint" id="analysis-hint">-</span></summary>
    <div class="meters">
      <div class="m"><div class="mtop"><span>BASS</span><span id="vbass">0%</span></div><div class="mbar"><div id="mbass" class="mfill"></div></div></div>
      <div class="m"><div class="mtop"><span>MID</span><span id="vmid">0%</span></div><div class="mbar"><div id="mmid" class="mfill mid"></div></div></div>
      <div class="m"><div class="mtop"><span>HIGH</span><span id="vhigh">0%</span></div><div class="mbar"><div id="mhigh" class="mfill high"></div></div></div>
      <div class="m"><div class="mtop"><span>LEVEL</span><span id="vlvl">0%</span></div><div class="mbar"><div id="mlvl" class="mfill lvl"></div></div></div>
    </div>
    <div id="bstrip" class="bstrip"></div>
    <div class="row" style="justify-content:space-between">
      <span class="mut">Confidenza: <b id="aconf" style="color:var(--txt)">0%</b></span>
      <span id="afallback" class="mut" style="color:var(--acc2)"></span>
    </div>
    </details>
    <div class="row">
      <select id="audio_source" title="Scegli il microfono, il BPM di prova o disattiva l'analisi" onchange="setcfg({audio_source:this.value})">
        <option value="auto">Mic USB (auto)</option>
        <option value="demo">Demo BPM</option>
        <option value="off">Audio Off</option>
      </select>
      <span id="demowrap" style="display:none;align-items:center;gap:4px" class="mut">BPM <input id="demo_bpm" type="number" min="40" max="220" style="width:66px" onchange="setcfg({demo_bpm:+this.value})"></span>
    </div>
    <details class="fold" open id="gainsection">
      <summary class="foldtitle">Gain ingresso <span class="foldhint" id="gain-hint">-</span></summary>
      <div class="row">
      <div class="sl" title="Guadagno microfono in dB (negativo = attenua segnale alto, 0 dB = 1.0x)">Gain<input id="audio_gain" type="range" min="-18" max="24" step="1" oninput="onGainDbInput(this.value)" onchange="setGainDb(this.value)"><b id="gainVal" style="min-width:68px">+12 dB</b></div>
      </div>
    </details>
  </details>

  <details class="card" open id="card-playback">
    <summary class="ctitle"><span>Playback</span><span id="hmode" class="mut">-</span></summary>
    <div class="helper">Beat Auto segue la musica quando il BPM è affidabile; altrimenti passa temporaneamente al timer. A tempo cambia clip ogni X secondi. Video intero arriva alla fine del file e poi sceglie un altro clip. Fluido evita il crossfade; Crossfade miscela due clip.</div>
    <div class="row">
      <button onclick="cmd({action:'prev'})">⏮</button>
      <button id="bpause" class="warn" onclick="cmd({action:'toggle_pause'})">⏯ Pausa</button>
      <button onclick="cmd({action:'next'})">⏭</button>
      <button onclick="cmd({action:'seek_random'})">🎲 Seek</button>
    </div>
    <div class="row">
      <div class="seg" id="modeseg">
        <button data-mode="beat" title="Cambia clip ogni N beat; torna allo stesso punto casuale ogni M beat e lo sostituisce ogni P beat" onclick="setcfg({mode:'beat'})">Beat Auto</button>
        <button data-mode="timed" title="Nuovo clip casuale ogni X secondi; Random Start sceglie inizio o punto casuale" onclick="setcfg({mode:'timed'})">A tempo</button>
        <button data-mode="full" title="Riproduce il video dall'inizio alla fine, poi passa a un altro clip casuale" onclick="setcfg({mode:'full'})">Video intero</button>
      </div>
    </div>
    <div class="row">
      <div class="seg" id="xfmseg">
        <button data-xfm="smooth" onclick="setcfg({crossfade_mode:'smooth'})">Fluido</button>
        <button data-xfm="mix" onclick="setcfg({crossfade_mode:'mix'})">Crossfade</button>
      </div>
      <select id="fitmode" title="Contain mostra tutto il fotogramma con bande; Fill riempie il canvas ritagliando i bordi" onchange="setcfg({fit:this.value})">
        <option value="contain">Adatta tutto</option><option value="cover">Riempi, ritaglia</option>
      </select>
      <div class="sl" id="xfwrap">Fade <input id="xfade" type="range" min="0" max="40" oninput="xfadeVal.textContent=(this.value/10).toFixed(1)+'s'" onchange="setcfg({crossfade_seconds:this.value/10})"><b id="xfadeVal">1.2s</b></div>
      <button id="brand" class="sm" title="Usato da A tempo e dai nuovi clip in Beat Auto; Video intero parte sempre dall'inizio" onclick="toggleRand()">Random Start</button>
    </div>
    <div class="row" id="timedrow" style="display:none">
        <span class="mut" title="Durata di ogni clip in A tempo e nel fallback temporizzato di Beat Auto">Secondi per clip</span>
      <input id="clip_seconds" type="number" min="3" max="9999" step="1" style="width:88px" title="Durata prima del prossimo clip; alla fine del file il video riparte dall'inizio" onchange="setcfg({clip_seconds:Math.min(9999,Math.max(3,+this.value||3))})">
    </div>
    <details class="fold" id="camsection">
      <summary class="foldtitle">Camera &amp; Overlay <span id="cammsg" class="foldhint">spenta</span></summary>
      <div style="padding-top:8px">
      <div class="row" style="justify-content:space-between;margin-top:0">
        <span class="mut">Modalità e sorgente</span>
      </div>
      <div class="row">
        <div class="seg" id="cammseg">
          <button data-cm="off" onclick="setCamMode('off')">Off</button>
          <button data-cm="overlay" onclick="setCamMode('overlay')">Overlay</button>
          <button data-cm="pip" onclick="setCamMode('pip')">PiP</button>
          <button data-cm="full" onclick="setCamMode('full')">Schermo intero</button>
        </div>
      </div>
      <div class="row">
        <div class="seg" id="camiseg">
          <button data-ci="usb" onclick="setCamInput('usb')">📷 Webcam USB</button>
          <button data-ci="phone" onclick="setCamInput('phone')">📱 Telefono</button>
        </div>
        <button id="bphone" class="sm" style="display:none" onclick="togglePhone()">▶ Avvia Telefono</button>
      </div>
      <div class="row" id="camblendrow" style="display:none">
        <div class="seg" id="cambseg" style="flex-wrap:wrap">
          <button data-cb="alpha" onclick="setCamBlend('alpha')">Alpha</button>
          <button data-cb="luma" onclick="setCamBlend('luma')">Luma Key</button>
          <button data-cb="thresh" onclick="setCamBlend('thresh')">Threshold</button>
          <button data-cb="xor" onclick="setCamBlend('xor')">XOR</button>
          <button data-cb="invert" onclick="setCamBlend('invert')">Inverted</button>
          <button data-cb="diff" onclick="setCamBlend('diff')">Subtract</button>
        </div>
      </div>
      <div class="row" id="camthreshrow" style="display:none">
        <div class="sl">Soglia <input id="camthresh" type="range" min="0" max="100" oninput="onCamThresh(this.value)" onchange="onCamThresh(this.value,true)"><b id="camthreshVal">35%</b></div>
      </div>
      <div class="row" id="camalpharow" style="display:none">
        <div class="sl">Opacità <input id="camalpha" type="range" min="10" max="100" oninput="onCamAlpha(this.value)" onchange="onCamAlpha(this.value,true)"><b id="camalphaVal">50%</b></div>
        <button id="bcamreact" class="sm" onclick="toggleCamReact()">🎵 Audio</button>
      </div>
      <div id="camctrlrow" style="display:none">
        <div class="row" style="justify-content:space-between;margin-top:4px">
          <span class="mut">Impostazioni webcam <span style="opacity:.75">(luminosità/saturazione: driver · contrasto/nitidezza: software)</span></span>
          <button class="sm" onclick="resetCamCtrls()">Reset 127</button>
        </div>
        <div class="row"><div class="sl">Luminosità <input id="cambri" type="range" min="0" max="255" oninput="onCamCtrl('camera_brightness',this.value,'cambriVal')" onchange="onCamCtrl('camera_brightness',this.value,'cambriVal',true)"><b id="cambriVal">127</b></div></div>
        <div class="row"><div class="sl">Saturazione <input id="camsat" type="range" min="0" max="255" oninput="onCamCtrl('camera_saturation',this.value,'camsatVal')" onchange="onCamCtrl('camera_saturation',this.value,'camsatVal',true)"><b id="camsatVal">127</b></div></div>
        <div class="row"><div class="sl">Contrasto <input id="camcon" type="range" min="0" max="255" oninput="onCamCtrl('camera_contrast',this.value,'camconVal')" onchange="onCamCtrl('camera_contrast',this.value,'camconVal',true)"><b id="camconVal">127</b></div></div>
        <div class="row"><div class="sl">Nitidezza <input id="campshar" type="range" min="0" max="255" oninput="onCamCtrl('camera_sharpness',this.value,'campsharVal')" onchange="onCamCtrl('camera_sharpness',this.value,'campsharVal',true)"><b id="campsharVal">127</b></div></div>
      </div>
      </div>
    </details>
  </details>

  <details class="card full" open id="card-trigger">
    <summary class="ctitle"><span>Trigger beat</span><span class="mut" id="trigger-hint">-</span></summary>
      <div class="paramgrid" id="triggergrid">
      <div class="param beatparam"><label>Cambia clip dopo</label><div id="clipbeats" class="beatchoices"></div><div class="helper">0 disattiva. Priorità: clip &gt; nuovo punto &gt; ripetizione.</div></div>
      <div class="param beatparam"><label>Torna allo stesso punto ogni</label><div id="repeatbeats" class="beatchoices"></div><div class="helper">Ripete il segmento dal punto casuale già scelto. 0 disattiva.</div></div>
      <div class="param beatparam"><label>Nuovo punto casuale ogni</label><div id="seekbeats" class="beatchoices"></div><div class="helper">Sceglie un altro punto dello stesso video. 0 disattiva.</div></div>
      <div class="param beatparam"><label>Evento effetto ogni</label><div id="effectbeats" class="beatchoices"></div></div>
      <div class="param"><label for="ebact">Azione all'evento</label><select id="ebact" onchange="setcfg({effect_beat_action:this.value})"><option value="random">Casuale dal pool</option><option value="toggle">Attiva / disattiva</option><option value="cycle">Prossimo effetto</option></select><div class="helper">Il pool si seleziona con le caselle degli effetti sotto.</div></div>
      <div class="param beatparam"><label>Mantieni effetto</label><div id="effectduration" class="beatchoices"></div><div class="helper">0 = fino al prossimo evento.</div></div>
      </div>
  </details>

  <details class="card full" open id="card-effects">
    <summary class="ctitle"><span>Effetti GPU &amp; Mapping Audio</span><span class="mut" id="fx-hint">-</span></summary>
      <div class="row" style="margin-top:0">
        <button class="sm" onclick="setAllFxPool(true)">Tutti</button>
        <button class="sm" onclick="setAllFxPool(false)">Nessuno</button>
        <button id="breact" class="sm" onclick="toggleReact()">Reattivo Audio</button>
        <div class="seg" id="fxmseg">
          <button data-fxm="auto" onclick="setcfg({effect_mode:'auto'})">Auto Beat</button>
          <button data-fxm="fixed" onclick="setcfg({effect_mode:'fixed'})">Fisso</button>
          <button data-fxm="off" onclick="setcfg({effect_mode:'off'})">Off</button>
        </div>
      </div>
    <div class="fold" id="fxsection">
      <div class="foldtitle">Elenco effetti e mapping <span class="foldhint">pool auto · parametri · gradient</span></div>
    <div class="helper">Spunta gli effetti ammessi nel pool Auto. Cliccare il nome attiva l'effetto in modalità Fisso; Auto Beat torna a ruotare il pool.</div>
    <div id="fxgrid" class="fxgrid"></div>
    <div class="mapcard">
      <div id="fxdescription" class="helper"></div>
      <div id="fxparams" class="paramgrid"></div>
      <div class="row" style="justify-content:space-between;margin-top:0">
        <span class="mut">Intensità guidata da: <b id="mapfx" style="color:var(--acc);text-transform:uppercase">-</b></span>
        <select id="mapsrc" onchange="saveFxMap()">
          <option value="beat_pulse">Beat Pulse</option>
          <option value="bass">Bass (60-250Hz)</option>
          <option value="mid">Mid (300-2kHz)</option>
          <option value="high">High (2-7kHz)</option>
          <option value="energy">Energy / Level</option>
          <option value="none">Fisso (nessun audio)</option>
        </select>
      </div>
      <div class="row">
        <div class="sl" title="Intensità minima anche quando l'audio è silenzioso">Base<input id="mapbase" type="range" min="0" max="100" oninput="mapbaseVal.textContent=this.value+'%'" onchange="saveFxMap()"><b id="mapbaseVal">25%</b></div>
        <div class="sl" title="Quanto l'intensità aumenta quando la sorgente audio raggiunge il massimo">Risposta<input id="mapamt" type="range" min="0" max="120" oninput="mapamtVal.textContent=this.value+'%'" onchange="saveFxMap()"><b id="mapamtVal">75%</b></div>
      </div>
      <div class="helper">Formula: intensità = Base + Risposta × livello della sorgente, limitata a 120%. Disattiva Reattivo Audio per usare solo la Base.</div>
      <div class="row" style="align-items:center;gap:8px;margin-top:8px">
        <span class="mut">Gradient (nero → colore):</span>
        <input id="gradcol" type="color" value="#ff2288" style="width:38px;height:26px;padding:1px;border:1px solid var(--bd);border-radius:6px;background:var(--bg2);cursor:pointer" oninput="sendGradCol(this.value)" onchange="sendGradCol(this.value,true)">
        <b id="gradhex" style="font-size:12px;letter-spacing:.03em">#ff2288</b>
      </div>
    </div>
    </div>
  </details>

  <details class="card full" id="card-library">
    <summary class="ctitle"><span>Libreria Clip <span id="mcount"></span></span><span class="mut">upload · play · gestisci</span></summary>
      <div class="row" style="margin-top:10px">
        <input id="up" type="file" multiple accept="video/*">
        <button class="sm" onclick="upload()">⬆ Carica</button>
        <span id="upres" class="mut"></span>
        <select id="libsort" onchange="setLibSort(this.value)" title="Ordina libreria" style="margin-left:auto">
          <option value="name_asc">Nome (A→Z)</option>
          <option value="date_desc">Data (più recenti)</option>
          <option value="date_asc">Data (più vecchi)</option>
          <option value="size_desc">Dimensione (più grandi)</option>
          <option value="size_asc">Dimensione (più piccoli)</option>
        </select>
        <button class="sm" id="libselall" onclick="toggleSelectAll()">☐ Tutti</button>
        <button class="red sm" id="libdelmany" style="display:none" onclick="deleteSelected()">Elimina (0)</button>
        <button class="sm" id="libview" onclick="toggleLibView(this)">☰ Lista</button>
      </div>
      <div id="tcbox" class="tcbox" style="display:none">
        <div class="mtop"><span id="tctext">Preparazione...</span><b id="tcpct">0%</b></div>
        <div class="mbar"><div id="tcbar" class="mfill"></div></div>
      </div>
      <ul id="media" class="list"></ul>
  </details>

  <details class="card full" id="warpsection">
    <summary class="ctitle"><span>Calibrazione proiettore</span><span class="mut" id="warpstatus">griglia spenta</span></summary>
      <div class="helper">Attiva la griglia sull’uscita HDMI, trascina i quattro vertici per adattare l’immagine alla superficie, poi salva per tornare alla modalità VJ.</div>
      <button class="sm" id="warpstart" onclick="startProjection()">Avvia calibrazione</button>
      <svg id="warppreview" viewBox="0 0 1000 562" style="width:min(100%,520px);display:block;margin:10px auto;background:#080b0b;border:1px solid var(--line);touch-action:none" aria-label="Anteprima griglia e punti di calibrazione">
        <path d="M0 0H1000V562H0Z M100 0V562 M200 0V562 M300 0V562 M400 0V562 M500 0V562 M600 0V562 M700 0V562 M800 0V562 M900 0V562 M0 56H1000 M0 112H1000 M0 168H1000 M0 224H1000 M0 281H1000 M0 337H1000 M0 393H1000 M0 449H1000 M0 505H1000" fill="none" stroke="#32d98b" stroke-opacity=".35"/>
        <path id="warppoly" fill="none" stroke="#4effa0" stroke-width="3"/>
        <g id="warpnodes"></g>
      </svg>
      <div class="paramgrid" id="warpgrid"></div>
      <button class="sm" onclick="resetProjection()">Rettangolo</button>
      <button class="sm warn" id="warpsave" onclick="saveAndExitProjection()">Salva e torna al VJ</button>
  </details>

  <details class="card full" id="gensettings">
    <summary class="ctitle"><span>Impostazioni generali</span><span class="mut" id="gensettings-hint">-</span></summary>
    <div style="padding-top:8px">
      <div class="paramgrid" id="gengrid">
        <div class="param">
          <label>Rete Wi-Fi &amp; Hotspot</label>
          <a href="/wifi" style="display:inline-flex;align-items:center;gap:6px;background:var(--card2);color:var(--txt);border:1px solid #818cf8;border-radius:8px;padding:7px 12px;text-decoration:none;font-weight:600">Configurazione Wi-Fi / Hotspot →</a>
          <div class="helper" style="margin:6px 0 0">Apre il portale captive (<code>http://10.42.0.1/</code>) quando l'hotspot è attivo, oppure mostra stato rete e credenziali <code>MX9-VJ-Setup</code>.</div>
        </div>
        <div class="param">
          <label>Velocità aggiornamento pagina web</label>
          <div class="beatchoices" id="uirefseg" style="margin-top:6px">
            <button type="button" data-ref="120" onclick="setUiRefresh('120')" title="Veloce: audio 120 ms · stato 2,5 s (default)">120ms</button>
            <button type="button" data-ref="250" onclick="setUiRefresh('250')" title="Bilanciato: audio 250 ms · stato 3,5 s">250ms</button>
            <button type="button" data-ref="500" onclick="setUiRefresh('500')" title="Leggero: audio 500 ms · stato 5 s">500ms</button>
            <button type="button" data-ref="1000" onclick="setUiRefresh('1000')" title="Risparmio Wi-Fi: audio 1 s · stato 8 s">1s</button>
            <button type="button" data-ref="2000" onclick="setUiRefresh('2000')" title="Minimo: audio 2 s · stato 15 s">2s</button>
            <button type="button" data-ref="0" onclick="setUiRefresh('0')" title="Pausa polling (solo comandi / camera)">Pausa</button>
          </div>
          <label style="display:flex;align-items:center;gap:6px;margin-top:8px;font-weight:400;font-size:12px;color:var(--mut);cursor:pointer">
            <input id="ui_refresh_cam" type="checkbox" onchange="setUiRefreshCam(this.checked)" style="accent-color:#818cf8">
            Rallenta automaticamente (1 s / 8 s) mentre la camera telefono trasmette
          </label>
          <div class="helper" style="margin:6px 0 0">Salvato solo su questo browser (es. PC veloce e telefono lento). Con polling attivo il LED beat resta fluido a 60 FPS in locale.</div>
        </div>
      </div>
    </div>
  </details>
</div>

<div id="toast" role="status" aria-live="polite"></div>
<video id="camvid" playsinline autoplay muted style="display:none"></video>
<canvas id="camcv" width="224" height="126" style="display:none"></canvas>

<script>
let S=null, editFx=null;
// Stato aperto/chiuso delle sezioni: persistente tra reload (localStorage)
try{
  const _sec=JSON.parse(localStorage.getItem('vj-sections')||'{}');
  document.querySelectorAll('details[id]').forEach(d=>{if(d.id in _sec)d.open=!!_sec[d.id];});
  document.querySelectorAll('details[id]').forEach(d=>d.addEventListener('toggle',()=>{
    try{const m=JSON.parse(localStorage.getItem('vj-sections')||'{}');m[d.id]=d.open;localStorage.setItem('vj-sections',JSON.stringify(m));}catch(_){}
  }));
}catch(_){}
const bstrip=document.getElementById('bstrip');
for(let i=1;i<=32;i++){const d=document.createElement('div');d.className='bcell'+((i%4===0)?' m4':'');d.id='bc'+i;bstrip.appendChild(d);}

const BEAT_CHOICES=[0,1,2,4,8,16,32,64,128,256,512,1024];
const BEAT_KEYS={clipbeats:'clip_beats',effectbeats:'effect_beats',effectduration:'effect_duration_beats',seekbeats:'seek_beats',repeatbeats:'repeat_beats'};
for(const [id,key] of Object.entries(BEAT_KEYS)){const box=document.getElementById(id);if(!box)continue;for(const n of BEAT_CHOICES){const b=document.createElement('button');b.type='button';b.dataset.beat=n;b.textContent=n===0?(id==='effectduration'?'∞':'Off'):n;b.title=n===0?(id==='effectduration'?'Mantieni fino al prossimo evento':'Disattivato'):n+' beat';b.onclick=()=>setcfg({[key]:n});box.appendChild(b)}}
const WARP_NAMES=['Alto sinistra','Alto destra','Basso sinistra','Basso destra'];
function renderProjection(points){
  const box=document.getElementById('warpgrid'); if(!box)return;
  if(!box.children.length) WARP_NAMES.forEach((name,i)=>{
    const card=document.createElement('div');card.className='param';
    const title=document.createElement('label');title.textContent=name;card.appendChild(title);
    ['X','Y'].forEach((axis,j)=>{
      const row=document.createElement('div');row.className='sl';row.style.margin='4px 0';
      row.appendChild(document.createTextNode(axis));
      const input=document.createElement('input');input.type='range';input.min=0;input.max=100;input.id='warp-'+i+'-'+j;
      input.oninput=()=>{const v=document.getElementById('warpv-'+i+'-'+j);if(v)v.textContent=input.value+'%'};
      input.onchange=saveProjection;
      const value=document.createElement('b');value.id='warpv-'+i+'-'+j;value.textContent='0%';
      row.append(input,value);card.appendChild(row);
    }); box.appendChild(card);
  });
  (points||[[0,0],[1,0],[0,1],[1,1]]).forEach((p,i)=>p.forEach((v,j)=>{const el=document.getElementById('warp-'+i+'-'+j);if(el&&document.activeElement!==el){el.value=Math.round(v*100);document.getElementById('warpv-'+i+'-'+j).textContent=el.value+'%'}}));
  const pts=points||[[0,0],[1,0],[0,1],[1,1]], poly=document.getElementById('warppoly'), nodes=document.getElementById('warpnodes');
  if(poly)poly.setAttribute('d',[0,1,3,2].map((i,n)=>(n?'L':'M')+(pts[i][0]*1000)+' '+(pts[i][1]*562)).join(' ')+' Z');
  if(nodes&&!nodes.children.length)pts.forEach((p,i)=>{const c=document.createElementNS('http://www.w3.org/2000/svg','circle');c.setAttribute('r','17');c.setAttribute('fill','#39eaff');c.setAttribute('stroke','#fff');c.setAttribute('stroke-width','4');c.dataset.i=i;nodes.appendChild(c)});
  if(nodes)pts.forEach((p,i)=>{const c=nodes.children[i];if(c){c.setAttribute('cx',p[0]*1000);c.setAttribute('cy',p[1]*562)}});
}
function saveProjection(){const points=WARP_NAMES.map((_,i)=>[0,1].map(j=>Number(document.getElementById('warp-'+i+'-'+j).value)/100));setcfg({projection_points:points})}
function resetProjection(){renderProjection([[0,0],[1,0],[0,1],[1,1]]);saveProjection()}
function startProjection(){document.getElementById('warpsection').open=true;setcfg({projection_calibration:true});document.getElementById('warpstatus').textContent='griglia HDMI attiva'}
function saveAndExitProjection(){saveProjection();setcfg({projection_calibration:false});document.getElementById('warpsection').open=false;document.getElementById('warpstatus').textContent='salvata · griglia spenta';showToast('Proiezione salvata; modalità VJ ripristinata')}
let dragWarp=-1;const warpSvg=document.getElementById('warppreview');
warpSvg.addEventListener('pointerdown',e=>{const n=e.target.closest('circle[data-i]');if(!n)return;dragWarp=Number(n.dataset.i);warpSvg.setPointerCapture(e.pointerId)});
warpSvg.addEventListener('pointermove',e=>{if(dragWarp<0)return;const r=warpSvg.getBoundingClientRect(),x=Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),y=Math.max(0,Math.min(1,(e.clientY-r.top)/r.height));document.getElementById('warp-'+dragWarp+'-0').value=Math.round(x*100);document.getElementById('warp-'+dragWarp+'-1').value=Math.round(y*100);saveProjection()});
warpSvg.addEventListener('pointerup',()=>{dragWarp=-1});

const FX_INFO={
  none:'Bypass: nessuna trasformazione del clip.', mirror:'Specchio simmetrico: fonde ogni metà con la sua immagine riflessa, in modo uniforme su entrambi i lati; l’intensità controlla quanto si applica.',
  kaleido:'Crea simmetrie radiali. I settori definiscono il numero di spicchi; l’intensità aggiunge zoom.',
  posterize:'Riduce il numero di livelli colore per un look grafico. Meno livelli = palette più dura.',
  invert:'Inverte i colori; l’intensità miscela progressivamente l’immagine originale e quella invertita.',
  pixelate:'Riduce i dettagli in blocchi. Blocchi più grandi e intensità alta danno pixel più evidenti.',
  edge:'Estrae i contorni con tre campioni GPU per pixel. Soglia e guadagno regolano il dettaglio; stile e colore definiscono il tratto.',
  glitch:'Sposta bande e canali in modo discontinuo. La velocità regola il ritmo del disturbo.',
  hue:'Ruota la tinta dei colori; la mappatura audio ne regola la forza.',
  chroma:'Separa i canali rosso e blu per il classico bordo RGB.',
  saturate:'Aumenta la distanza dei colori dalla luminanza, rendendo il clip più vivido.',
  glow:'Alone luminoso sulle alte luci: sfuma le zone più brillanti e le somma al video, con intensità regolabile.',
  vignette:'Scurisce gradualmente gli angoli per concentrare lo sguardo al centro. Effetto rafforzato.',
  gradient:'Rimappa la luminanza dal nero al colore selezionato.'
};
const FX_PARAM_DEFS={
  mirror:[{key:'axis',label:'Assi',type:'select',options:[['x','Orizzontale'],['xy','Orizzontale + verticale']]}],
  kaleido:[{key:'sectors',label:'Settori',min:3,max:12,step:1,unit:'',help:'Più settori creano simmetrie più fini.'}],
  posterize:[{key:'levels',label:'Livelli colore',min:2,max:16,step:1,unit:'',help:'2 = molto grafico; 16 = più vicino all’originale.'}],
  pixelate:[{key:'blocks',label:'Blocchi orizzontali',min:8,max:100,step:1,unit:'',help:'Valore alto = pixel più piccoli; il beat può spingere verso pixel più grandi.'}],
  edge:[
    {key:'threshold',label:'Soglia contorno',min:0,max:80,step:1,unit:'%',help:'Abbassala per trovare dettagli più deboli; alzala per lasciare solo linee forti.'},
    {key:'gain',label:'Contrasto linea',min:1,max:20,step:1,unit:'×',help:'Amplifica la differenza tra un bordo e il fondo.'},
    {key:'blend',label:'Miscela contorno',min:0,max:100,step:1,unit:'%',help:'Quanto il disegno dei bordi copre l’immagine.'},
    {key:'style',label:'Stile',type:'select',options:[['classic','Bianco su video'],['tint','Colore su video'],['neon','Neon su nero']]},
    {key:'color',label:'Colore linea',type:'color',help:'Usato negli stili Colore e Neon.'}
  ],
  glitch:[{key:'speed',label:'Velocità',min:0.25,max:3,step:0.05,unit:'×',help:'Velocità di aggiornamento delle bande.'}],
  chroma:[{key:'shift',label:'Separazione canali',min:0.1,max:2,step:0.05,unit:'×',help:'Distanza tra rosso e blu.'}]
};
let fxParamTimer=null;
function saveFxParam(fx,key,value,now){
  if(fxParamTimer){clearTimeout(fxParamTimer);fxParamTimer=null;}
  const defs=FX_PARAM_DEFS[fx]||[],d=defs.find(x=>x.key===key);
  if(d&&d.type!=='select'&&d.type!=='color')value=Number(value);
  const send=()=>setcfg({effect_params:{[fx]:{[key]:value}}});
  if(now)send();else fxParamTimer=setTimeout(()=>{fxParamTimer=null;send();},90);
}
function renderFxParams(){
  if(!S)return;
  const fx=editFx||S.effect||'none';
  const info=document.getElementById('fxdescription'); if(info)info.textContent=FX_INFO[fx]||'';
  const box=document.getElementById('fxparams'); if(!box)return;
  if(box.dataset.fx!==fx){
    box.dataset.fx=fx;box.replaceChildren();
    for(const d of (FX_PARAM_DEFS[fx]||[])){
      const card=document.createElement('div');card.className='param';
      const label=document.createElement('label');label.textContent=d.label;label.htmlFor='fxp-'+d.key;card.appendChild(label);
      let input;
      if(d.type==='select'){
        input=document.createElement('select');
        for(const [v,t] of d.options){const o=document.createElement('option');o.value=v;o.textContent=t;input.appendChild(o);}
      }else{
        input=document.createElement('input');input.type=d.type==='color'?'color':'range';
        if(d.type!=='color'){input.min=d.min;input.max=d.max;input.step=d.step||1;}
        else input.style.width='54px';
      }
      input.id='fxp-'+d.key;input.dataset.param=d.key;
      if(d.type==='range'){
        const val=document.createElement('b');val.className='kbd';val.id='fxpval-'+d.key;
        input.oninput=()=>{val.textContent=input.value+d.unit;saveFxParam(fx,d.key,input.value,false);};
        input.onchange=()=>saveFxParam(fx,d.key,input.value,true);
        const row=document.createElement('div');row.className='row';row.append(input,val);card.appendChild(row);
      }else{
        input.onchange=()=>saveFxParam(fx,d.key,input.value,true);
        if(d.type==='color')input.oninput=()=>saveFxParam(fx,d.key,input.value,false);
        card.appendChild(input);
      }
      if(d.help){const help=document.createElement('div');help.className='helper';help.textContent=d.help;card.appendChild(help);}
      box.appendChild(card);
    }
  }
  const p=((S.settings||{}).effect_params||{})[fx]||{};
  for(const d of (FX_PARAM_DEFS[fx]||[])){
    const input=document.getElementById('fxp-'+d.key);if(!input||document.activeElement===input)continue;
    const fallback=d.type==='select'?d.options[0][0]:(d.type==='color'?'#39eaff':d.min);
    input.value=p[d.key]??fallback;
    const val=document.getElementById('fxpval-'+d.key);if(val)val.textContent=input.value+d.unit;
  }
}

let toastT=0;
function showToast(message,error=false){const t=document.getElementById('toast');t.textContent=message;t.classList.toggle('err',error);t.classList.add('show');clearTimeout(toastT);toastT=setTimeout(()=>t.classList.remove('show'),2800)}
async function cmd(c){
  try{
    const r=await fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(c)});
    const out=await r.json().catch(()=>({}));
    if(!r.ok||out.ok===false)throw new Error(out.error||('Richiesta non riuscita ('+r.status+')'));
    if(c.action==='delete')showToast('File eliminato');
    if(c.action==='delete_many')showToast('Eliminati '+(out.deleted||0)+' file');
  }catch(e){showToast(((c.action==='delete'||c.action==='delete_many')?'Eliminazione non riuscita: ':'Azione non riuscita: ')+(e.message||'errore di rete'),true)}
  finally{refreshState()}
}
function setcfg(v){fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(v)}).then(r=>{if(!r.ok)throw Error('HTTP '+r.status);refreshState()}).catch(e=>showToast('Impostazione non salvata: '+e.message,true))}
function toggleOsd(){if(!S)return;setcfg({show_fps:!S.settings.show_fps})}
function toggleRand(){if(!S)return;setcfg({random_start:!S.settings.random_start})}
function toggleReact(){if(!S)return;setcfg({reactive:!S.settings.reactive})}

function selectFx(fx){
  editFx=fx;
  cmd({action:'effect',value:fx});
  renderFxMap();
  renderFxParams();
}
function toggleFxPool(fx,on){
  if(!S)return;
  const cur=new Set((S.settings&&S.settings.enabled_effects)||[]);
  if(on) cur.add(fx); else cur.delete(fx);
  setcfg({enabled_effects:[...cur]});
}
function setAllFxPool(all){
  if(!S)return;
  const list=all?(S.effects||[]).filter(e=>e!=='none'):[];
  setcfg({enabled_effects:list});
}
function renderFxMap(){
  if(!S)return;
  const fx=editFx||S.effect||'none';
  document.getElementById('mapfx').textContent=fx;
  const m=(S.effect_maps&&S.effect_maps[fx])||{source:'beat_pulse',base:0.25,amount:0.75};
  const ms=document.getElementById('mapsrc'); if(document.activeElement!==ms)ms.value=m.source||'beat_pulse';
  const mb=document.getElementById('mapbase'); if(document.activeElement!==mb){mb.value=Math.round((m.base??0)*100);mapbaseVal.textContent=mb.value+'%';}
  const ma=document.getElementById('mapamt'); if(document.activeElement!==ma){ma.value=Math.round((m.amount??0)*100);mapamtVal.textContent=ma.value+'%';}
}
function saveFxMap(){
  if(!S)return;
  const fx=editFx||S.effect||'none';
  const payload={effect_audio_map:{[fx]:{
    source:document.getElementById('mapsrc').value,
    base:document.getElementById('mapbase').value/100,
    amount:document.getElementById('mapamt').value/100
  }}};
  setcfg(payload);
}
let _gcolT=null;
function sendGradCol(v,now){
  const gh=document.getElementById('gradhex'); if(gh)gh.textContent=v;
  if(_gcolT){clearTimeout(_gcolT);_gcolT=null;}
  if(now){setcfg({gradient_color:v});return;}
  _gcolT=setTimeout(()=>{_gcolT=null;setcfg({gradient_color:v});},70);
}

let libSort=(function(){try{return localStorage.getItem('vj-lib-sort')||'name_asc';}catch(e){return 'name_asc';}})();
const selectedPaths=new Set();
function fmtBytes(b){
  b=Number(b)||0;
  if(b>=1073741824)return (b/1073741824).toFixed(2)+' GB';
  if(b>=1048576)return (b/1048576).toFixed(1)+' MB';
  if(b>=1024)return Math.round(b/1024)+' KB';
  return b+' B';
}
function fmtDate(ts){
  if(!ts)return '-';
  const d=new Date(ts*1000);
  const p=n=>String(n).padStart(2,'0');
  return p(d.getDate())+'/'+p(d.getMonth()+1)+' '+p(d.getHours())+':'+p(d.getMinutes());
}
function sortMedia(list){
  const arr=list.map((m,i)=>Object.assign({_origIdx:i},m));
  if(libSort==='date_desc')arr.sort((a,b)=>(b.mtime||0)-(a.mtime||0)||a.name.localeCompare(b.name));
  else if(libSort==='date_asc')arr.sort((a,b)=>(a.mtime||0)-(b.mtime||0)||a.name.localeCompare(b.name));
  else if(libSort==='size_desc')arr.sort((a,b)=>(b.size||0)-(a.size||0)||a.name.localeCompare(b.name));
  else if(libSort==='size_asc')arr.sort((a,b)=>(a.size||0)-(b.size||0)||a.name.localeCompare(b.name));
  else arr.sort((a,b)=>a.name.localeCompare(b.name));
  return arr;
}
function setLibSort(v){
  libSort=v||'name_asc';
  try{localStorage.setItem('vj-lib-sort',libSort);}catch(e){}
  const ul=document.getElementById('media'); if(ul)ul.dataset.key='';
  refreshState();
}
function updateSelUI(){
  const list=(S&&S.media)||[];
  const btnDel=document.getElementById('libdelmany');
  const btnAll=document.getElementById('libselall');
  const n=selectedPaths.size;
  if(btnDel){btnDel.style.display=n>0?'inline-flex':'none';btnDel.textContent='Elimina ('+n+')';}
  if(btnAll){const allOn=list.length>0&&n>=list.length;btnAll.textContent=allOn?'☑ Nessuno':'☐ Tutti';}
  document.querySelectorAll('#media li').forEach(li=>{
    const on=selectedPaths.has(li.dataset.path);
    li.classList.toggle('sel',on);
    const cb=li.querySelector('.clipsel'); if(cb)cb.checked=on;
  });
}
function toggleSelectAll(){
  const list=(S&&S.media)||[];
  if(!list.length)return;
  if(selectedPaths.size>=list.length)selectedPaths.clear();
  else list.forEach(m=>selectedPaths.add(m.path));
  updateSelUI();
}
function deleteSelected(){
  const paths=[...selectedPaths];
  if(!paths.length)return;
  const names=paths.slice(0,5).map(p=>p.split('/').pop()).join(', ')+(paths.length>5?'…':'');
  if(!confirm('Eliminare '+paths.length+' file?\n'+names))return;
  const btn=document.getElementById('libdelmany');
  if(btn){btn.disabled=true;btn.textContent='…';}
  cmd({action:'delete_many',value:paths}).finally(()=>{
    selectedPaths.clear();
    if(btn)btn.disabled=false;
    updateSelUI();
  });
}
function toggleLibView(btn){const ul=document.getElementById('media');const v=ul.classList.toggle('listview');btn.textContent=v?'▦ Griglia':'☰ Lista';}
function upload(){
  const f=document.getElementById('up'); if(!f.files.length)return;
  const fd=new FormData(); for(const x of f.files)fd.append('file',x);
  const res=document.getElementById('upres');
  const box=document.getElementById('tcbox'), txt=document.getElementById('tctext'), pct=document.getElementById('tcpct'), bar=document.getElementById('tcbar');
  res.textContent='caricamento 0%...';
  box.style.display='block'; txt.textContent='Caricamento file...'; pct.textContent='0%'; bar.style.width='0%';
  const xhr=new XMLHttpRequest();
  xhr.open('POST','/api/upload');
  xhr.upload.onprogress=e=>{
    if(e.lengthComputable){
      const p=Math.round((e.loaded/e.total)*100);
      res.textContent='caricamento '+p+'%...';
      pct.textContent=p+'%'; bar.style.width=p+'%';
    }
  };
  xhr.onload=()=>{
    try{
      const r=JSON.parse(xhr.responseText||'{}');
      const n=r.saved?r.saved.length:0;
      res.textContent=r.ok?('Caricati: '+n+' (preparazione in corso...)'):('errore: '+(r.error||'upload'));
      f.value='';
      refreshState();
    }catch(_){res.textContent='errore upload';}
  };
  xhr.onerror=()=>{res.textContent='errore di rete';};
  xhr.send(fd);
}

function gainToDb(g){g=Math.max(0.05,Number(g)||1);return Math.round(20*Math.log10(g));}
function dbToGain(db){return Math.round(Math.pow(10,(Number(db)||0)/20)*1000)/1000;}
function fmtDb(db){db=Math.round(Number(db)||0);return (db>0?'+':'')+db+' dB';}
function onGainDbInput(db){
  const gv=document.getElementById('gainVal');
  if(gv)gv.textContent=fmtDb(db);
}
function setGainDb(db){
  onGainDbInput(db);
  setcfg({audio_gain:dbToGain(db)});
}
let audioBusy=false;
let _btBpm=0,_btPhase=0,_btTs=0,_btConf=0,_btLock=false,_btActive=false,_btIn32=0,_btErr=0;
function pollAudio(){
  if(audioBusy)return;
  audioBusy=true;
  const tReq=performance.now();
  fetch('/api/audio').then(r=>r.json()).then(a=>{
    const tNow=performance.now();
    // Compensate ~half RTT so UI phase matches the box clock tightly
    const rttS=Math.min(0.2,Math.max(0,(tNow-tReq)/1000));
    _btBpm=Number(a.bpm)||0;
    _btConf=Number(a.confidence)||0;
    _btLock=!!a.beat_locked;
    _btActive=(_btBpm>0&&_btConf>=0.25&&(a.level>=0.045||_btLock));
    _btPhase=(Number(a.beat_phase)||0)+(_btBpm>0?(rttS*0.5*_btBpm/60):0);
    if(_btPhase>=1)_btPhase%=1;
    _btTs=tNow;
    _btIn32=Number(a.beat_in_32)||0;
    _btErr=Number(a.beat_err_ms)||0;

    document.getElementById('hfps').textContent=(a.fps||0).toFixed(1);
    document.getElementById('hclip').textContent=a.clip||'-';
    document.getElementById('asrc_lbl').textContent=a.source||'-';
    document.getElementById('aconf').textContent=Math.round(_btConf*100)+'%'+( _btLock?' · LOCK':'');
    const ah=document.getElementById('audio-hint'); if(ah)ah.textContent='BPM '+(_btBpm>0?Math.round(_btBpm):'-')+' · conf '+Math.round(_btConf*100)+'%'+(_btLock?' · LOCK':'');
    const anh=document.getElementById('analysis-hint'); if(anh)anh.textContent='BPM '+(_btBpm>0?Math.round(_btBpm):'-')+' · conf '+Math.round(_btConf*100)+'% · lvl '+Math.round((a.level||0)*100)+'%'+(_btLock?' · ±'+Math.round(_btErr)+'ms':'');
    document.getElementById('afallback').textContent=a.fallback_reason?('fallback: '+a.fallback_reason):'';
    const setM=(id,vid,v)=>{const pct=Math.min(100,Math.round((v||0)*100));document.getElementById(id).style.width=pct+'%';document.getElementById(vid).textContent=pct+'%';};
    setM('mbass','vbass',a.bass); setM('mmid','vmid',a.mid); setM('mhigh','vhigh',a.high); setM('mlvl','vlvl',a.level);
    for(let i=1;i<=32;i++){const c=document.getElementById('bc'+i);if(c)c.classList.toggle('cur',i===_btIn32);}
    document.querySelectorAll('#fxgrid .fxtile').forEach(b=>b.classList.toggle('on',b.dataset.fx===a.effect));
  }).catch(()=>{}).finally(()=>{audioBusy=false;});
  // Date/time
  const now=new Date();
  document.getElementById('hdatetime').textContent=now.toLocaleTimeString('it-IT',{hour:'2-digit',minute:'2-digit',second:'2-digit'});
}
// Predict beat LED & phase smoothly at 60 FPS between /api/audio polls (zero load on RK3229)
function animateBeat(){
  const led=document.getElementById('beatled');
  if(led){
    let p=0;
    if(_btActive&&_btBpm>0&&_btTs>0){
      const dtS=Math.max(0,Math.min(0.6,(performance.now()-_btTs)/1000));
      const ph=(_btPhase+dtS*(_btBpm/60))%1;
      p=Math.exp(-3.4*ph);
    }
    led.style.background=p>0.35?'var(--acc)':'#2a303f';
    led.style.transform='scale('+(1+p*0.48).toFixed(3)+')';
  }
  requestAnimationFrame(animateBeat);
}
requestAnimationFrame(animateBeat);

function refreshState(){
  fetch('/api/state').then(r=>r.json()).then(s=>{
    S=s;
    if(!editFx) editFx=s.effect||'none';
    document.getElementById('hmode').textContent=s.mode_effective+' · '+(s.settings.crossfade_mode==='mix'?'Crossfade':'Fluido')+(s.mode_effective==='timed'?' · '+s.settings.clip_seconds+'s/clip':'');
    document.getElementById('bosd').classList.toggle('on',!!s.settings.show_fps);
    document.getElementById('bpause').classList.toggle('on',!!s.paused);
    document.getElementById('brand').classList.toggle('on',!!s.settings.random_start);
    document.getElementById('breact').classList.toggle('on',!!s.settings.reactive);
    document.querySelectorAll('#modeseg button').forEach(b=>b.classList.toggle('on',b.dataset.mode===s.mode_setting));
    const cm=(s.settings&&s.settings.camera_mode)||'off';
    const ci=(s.settings&&s.settings.camera_input)||'usb';
    const cb=(s.settings&&s.settings.camera_blend)||'alpha';
    document.querySelectorAll('#cammseg button').forEach(b=>b.classList.toggle('on',b.dataset.cm===cm));
    document.querySelectorAll('#camiseg button').forEach(b=>b.classList.toggle('on',b.dataset.ci===ci));
    document.querySelectorAll('#cambseg button').forEach(b=>b.classList.toggle('on',b.dataset.cb===cb));
    document.getElementById('camblendrow').style.display=(cm!=='off')?'flex':'none';
    document.getElementById('camthreshrow').style.display=(cm!=='off'&&cb!=='alpha')?'flex':'none';
    document.getElementById('camalpharow').style.display=(cm==='overlay')?'flex':'none';
    document.getElementById('camctrlrow').style.display=(cm!=='off'&&ci==='usb')?'block':'none';
    [['camera_brightness','cambri','cambriVal'],['camera_saturation','camsat','camsatVal'],['camera_contrast','camcon','camconVal'],['camera_sharpness','campshar','campsharVal']].forEach(p=>{const el=document.getElementById(p[1]);if(el&&document.activeElement!==el){const vv=(s.settings&&s.settings[p[0]]!=null)?s.settings[p[0]]:127;el.value=vv;document.getElementById(p[2]).textContent=vv;}});
    const ct=document.getElementById('camthresh'); if(ct&&document.activeElement!==ct){ct.value=Math.round(((s.settings&&s.settings.camera_threshold!=null)?s.settings.camera_threshold:0.35)*100);camthreshVal.textContent=ct.value+'%';}
    const bcr=document.getElementById('bcamreact'); if(bcr)bcr.classList.toggle('on',!!(s.settings&&s.settings.camera_reactive));
    const ca=document.getElementById('camalpha'); if(ca&&document.activeElement!==ca){ca.value=Math.max(10,Math.round((s.settings.camera_alpha||0.5)*100));camalphaVal.textContent=ca.value+'%';}
    const bp=document.getElementById('bphone');
    if(bp){bp.style.display=(ci==='phone')?'inline-block':'none';bp.classList.toggle('on',phoneOn);bp.textContent=phoneOn?'⏹ Ferma Telefono':'▶ Avvia Telefono';}
    const cmsg=document.getElementById('cammsg');
    if(cmsg&&!cmsg.dataset.err){
      if(cm==='off') cmsg.textContent='spenta';
      else if(ci==='phone') cmsg.textContent=phoneOn?'telefono live':(s.phone_fresh?'telefono connesso':'avvia telefono');
      else cmsg.textContent=s.usb_camera?'webcam attiva':'apertura webcam...';
    }
    document.getElementById('timedrow').style.display=(s.mode_setting==='timed')?'flex':'none';
    const cs=document.getElementById('clip_seconds'); if(document.activeElement!==cs)cs.value=s.settings.clip_seconds||15;
    const xfm=s.settings.crossfade_mode||'smooth';
    document.querySelectorAll('#xfmseg button').forEach(b=>b.classList.toggle('on',b.dataset.xfm===xfm));
    document.getElementById('xfwrap').style.display=(xfm==='mix')?'flex':'none';
    const fitmode=document.getElementById('fitmode'); if(fitmode&&document.activeElement!==fitmode)fitmode.value=s.settings.fit||'contain';
    renderProjection(s.settings.projection_points);
    const xf=document.getElementById('xfade'); if(document.activeElement!==xf){xf.value=Math.round((s.settings.crossfade_seconds||0)*10);xfadeVal.textContent=(xf.value/10).toFixed(1)+'s';}

    // Audio source dropdown (+ detected ALSA devices)
    const asel=document.getElementById('audio_source');
    if(s.audio_devices&&s.audio_devices.length){
      s.audio_devices.forEach(d=>{
        if(![...asel.options].some(o=>o.value===d.id)){
          const o=document.createElement('option');o.value=d.id;o.textContent=d.id+' ('+d.label+')';asel.appendChild(o);
        }
      });
    }
    if(document.activeElement!==asel)asel.value=s.settings.audio_source||'auto';
    document.getElementById('demowrap').style.display=(s.settings.audio_source==='demo')?'inline-flex':'none';
    const db=document.getElementById('demo_bpm'); if(document.activeElement!==db)db.value=s.settings.demo_bpm||120;
    const ag=document.getElementById('audio_gain'); if(document.activeElement!==ag){const db=Math.max(-18,Math.min(24,gainToDb(s.settings.audio_gain??4)));ag.value=db;gainVal.textContent=fmtDb(db);}
    const gh=document.getElementById('gain-hint'); if(gh)gh.textContent=fmtDb(gainToDb(s.settings.audio_gain??4))+' ('+(Number(s.settings.audio_gain??4)).toFixed(1)+'×)';
    const th=document.getElementById('trigger-hint'); if(th){const z=v=>v>0?v:'Off';th.textContent='clip '+z(s.settings.clip_beats||0)+' · ripeti '+z(s.settings.repeat_beats||0)+' · nuovo punto '+z(s.settings.seek_beats||0)+' · evento '+z(s.settings.effect_beats||0);}
    const fxh=document.getElementById('fx-hint'); if(fxh)fxh.textContent=s.effect_mode+' · '+s.effect+' · pool '+(((s.settings||{}).enabled_effects||[]).length);
    updateGenHint();
    // Header status
    const hst=document.getElementById('hstatus'); if(hst)hst.textContent=s.mode_effective||'-';

    for(const [id,key] of Object.entries(BEAT_KEYS)){const box=document.getElementById(id);if(box)box.querySelectorAll('button').forEach(b=>b.classList.toggle('on',Number(b.dataset.beat)===Number(s.settings[key]??0)))}
    const eba=document.getElementById('ebact'); if(document.activeElement!==eba)eba.value=s.settings.effect_beat_action||'random';
    document.querySelectorAll('#fxmseg button').forEach(b=>b.classList.toggle('on',b.dataset.fxm===s.effect_mode));

    // Effects grid with checkboxes (pool for Beat/Auto) + click label to activate/edit
    const fg=document.getElementById('fxgrid');
    if(!fg.children.length&&s.effects){
      s.effects.forEach(e=>{
        const d=document.createElement('div'); d.className='fxtile'; d.dataset.fx=e;
        if(e!=='none'){
          const cb=document.createElement('input'); cb.type='checkbox'; cb.title='Includi nel pool Beat/Auto';
          cb.onclick=ev=>{ev.stopPropagation();toggleFxPool(e,cb.checked);};
          d.appendChild(cb);
        }
        const sp=document.createElement('span'); sp.textContent=e;
        d.appendChild(sp);
        d.onclick=()=>selectFx(e);
        fg.appendChild(d);
      });
    }
    const enSet=new Set((s.settings&&s.settings.enabled_effects)||[]);
    document.querySelectorAll('#fxgrid .fxtile').forEach(d=>{
      d.classList.toggle('on',d.dataset.fx===s.effect);
      const cb=d.querySelector('input[type=checkbox]');
      if(cb&&document.activeElement!==cb) cb.checked=enSet.has(d.dataset.fx);
    });
    renderFxMap();
    renderFxParams();
    const gcol=document.getElementById('gradcol'),ghex=document.getElementById('gradhex');
    const gv=(s.settings&&s.settings.gradient_color)||'#ff2288';
    if(gcol&&document.activeElement!==gcol){gcol.value=gv;if(ghex)ghex.textContent=gv;}

    // Transcode / preparation status
    const tc=s.transcode||{};
    const tcbox=document.getElementById('tcbox');
    if(tc.current||tc.queue>0||tc.error){
      tcbox.style.display='block';
      const p=Math.max(0,Math.min(100,tc.progress||0));
      document.getElementById('tctext').textContent=tc.error?('Errore preparazione: '+tc.error):('Preparazione: '+(tc.current||'in coda')+(tc.queue>1?' (+'+(tc.queue-1)+' in coda)':''));
      document.getElementById('tcpct').textContent=p+'%';
      document.getElementById('tcbar').style.width=p+'%';
    }else if(!document.getElementById('upres').textContent.includes('caricamento')){
      tcbox.style.display='none';
    }

    // Media list (only rebuild DOM when list/sort changes so thumbnails stay cached & smooth)
    document.getElementById('mcount').textContent='('+s.count+')';
    const lsSel=document.getElementById('libsort');
    if(lsSel&&lsSel.value!==libSort)lsSel.value=libSort;
    const rawMedia=s.media||[];
    const validPaths=new Set(rawMedia.map(m=>m.path));
    for(const p of [...selectedPaths]){if(!validPaths.has(p))selectedPaths.delete(p);}
    const sortedMedia=sortMedia(rawMedia);
    const ul=document.getElementById('media');
    const mkey=libSort+'|'+sortedMedia.map(m=>m.path+':'+(m.size||0)+':'+(m.mtime||0)).join('|');
    if(ul.dataset.key!==mkey){
      ul.dataset.key=mkey;
      ul.innerHTML='';
      sortedMedia.forEach(m=>{
        const li=document.createElement('li'); li.dataset.name=m.name; li.dataset.path=m.path;
        const cb=document.createElement('input'); cb.type='checkbox'; cb.className='clipsel'; cb.checked=selectedPaths.has(m.path);
        cb.onclick=(ev)=>{ev.stopPropagation(); if(cb.checked)selectedPaths.add(m.path); else selectedPaths.delete(m.path); updateSelUI();};
        const img=document.createElement('img'); img.className='thumb'; img.loading='lazy'; img.src='/api/thumb?p='+encodeURIComponent(m.path); img.alt='';
        img.onerror=()=>{img.onerror=null;img.removeAttribute('src');img.classList.add('thumb-missing');img.title='Anteprima non disponibile';};
        img.onclick=()=>cmd({action:'play',value:m._origIdx});
        const sp=document.createElement('span'); sp.className='clipname'; sp.textContent=m.name;
        sp.onclick=()=>cmd({action:'play',value:m._origIdx});
        const meta=document.createElement('span'); meta.className='clipmeta'; meta.textContent=fmtBytes(m.size)+' · '+fmtDate(m.mtime);
        const del=document.createElement('button'); del.className='red'; del.textContent='✕';
        del.onclick=(ev)=>{ev.stopPropagation(); if(confirm('Eliminare '+m.name+'?')){del.disabled=true;del.textContent='…';cmd({action:'delete',value:m.path}).finally(()=>{selectedPaths.delete(m.path);del.disabled=false;del.textContent='✕';updateSelUI();});}};
        li.appendChild(cb); li.appendChild(img); li.appendChild(sp); li.appendChild(meta); li.appendChild(del); ul.appendChild(li);
      });
    }
    updateSelUI();
    ul.querySelectorAll('li').forEach(li=>{
      const isCur=li.dataset.name===s.clip;
      li.classList.toggle('cur',isCur);
      const sp=li.querySelector('.clipname');
      if(sp) sp.textContent=(isCur?'▶ ':'')+li.dataset.name;
    });
  }).catch(()=>{});
}

let phoneOn=false,phoneInt=null,phoneStream=null,phoneBusy=false,camAlphaT=0,camThreshT=0;
function setCamMode(m){
  document.querySelectorAll('#cammseg button').forEach(b=>b.classList.toggle('on',b.dataset.cm===m));
  const cb=(S&&S.settings&&S.settings.camera_blend)||'alpha';
  document.getElementById('camblendrow').style.display=(m!=='off')?'flex':'none';
  document.getElementById('camthreshrow').style.display=(m!=='off'&&cb!=='alpha')?'flex':'none';
  document.getElementById('camalpharow').style.display=(m==='overlay')?'flex':'none';
  if(m==='off'&&phoneOn) stopPhone(false);
  setcfg({camera_mode:m});
}
function setCamBlend(cb){
  document.querySelectorAll('#cambseg button').forEach(b=>b.classList.toggle('on',b.dataset.cb===cb));
  const cm=(S&&S.settings&&S.settings.camera_mode)||'off';
  document.getElementById('camthreshrow').style.display=(cm!=='off'&&cb!=='alpha')?'flex':'none';
  setcfg({camera_blend:cb});
}
function onCamThresh(v,force){
  camthreshVal.textContent=v+'%';
  const now=Date.now();
  if(!force&&now-camThreshT<80)return;
  camThreshT=now;
  fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({camera_threshold:v/100})}).catch(()=>{});
}
function toggleCamReact(){
  if(!S)return;
  setcfg({camera_reactive:!S.settings.camera_reactive});
}
function setCamInput(ci){
  const cmsg=document.getElementById('cammsg'); if(cmsg){delete cmsg.dataset.err;}
  document.querySelectorAll('#camiseg button').forEach(b=>b.classList.toggle('on',b.dataset.ci===ci));
  const bp=document.getElementById('bphone'); if(bp)bp.style.display=(ci==='phone')?'inline-block':'none';
  if(ci==='usb'&&phoneOn) stopPhone(false);
  const curMode=(S&&S.settings&&S.settings.camera_mode)||'off';
  const payload={camera_input:ci};
  if(ci==='phone'&&curMode==='off') payload.camera_mode='overlay';
  setcfg(payload);
  if(ci==='phone'&&!phoneOn) startPhone();
}
function onCamAlpha(v,force){
  camalphaVal.textContent=v+'%';
  const now=Date.now();
  if(!force&&now-camAlphaT<100)return;
  camAlphaT=now;
  fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({camera_alpha:v/100})}).catch(()=>{});
}
let camCtrlT={};
function onCamCtrl(key,v,labelId,force){
  const el=document.getElementById(labelId); if(el)el.textContent=v;
  const now=Date.now();
  if(!force&&now-(camCtrlT[key]||0)<80)return;
  camCtrlT[key]=now;
  const body={}; body[key]=Number(v);
  fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).catch(()=>{});
}
function resetCamCtrls(){
  const body={camera_brightness:127,camera_saturation:127,camera_contrast:127,camera_sharpness:127};
  fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).catch(()=>{});
}
function phoneSnap(){
  if(phoneBusy||!phoneOn)return;
  const v=document.getElementById('camvid'),c=document.getElementById('camcv');
  if(v.readyState<2||!v.videoWidth)return;
  const ctx=c.getContext('2d');const vw=v.videoWidth,vh=v.videoHeight,vr=vw/vh,tr=224/126;
  let sw=vw,sh=vh,sx=0,sy=0; if(vr>tr){sw=vh*tr;sx=(vw-sw)/2}else{sh=vw/tr;sy=(vh-sh)/2}
  ctx.drawImage(v,sx,sy,sw,sh,0,0,224,126);
  if(!c.toBlob)return;
  phoneBusy=true;
  c.toBlob(b=>{
    if(!b){phoneBusy=false;return;}
    fetch('/api/phoneframe',{method:'POST',headers:{'Content-Type':'image/jpeg'},body:b})
      .catch(()=>{}).finally(()=>{phoneBusy=false;});
  },'image/jpeg',0.55);
}
function stopPhone(updateUi=true){
  if(phoneInt){clearInterval(phoneInt);phoneInt=null;}
  if(phoneStream){phoneStream.getTracks().forEach(t=>t.stop());phoneStream=null;}
  phoneOn=false; phoneBusy=false;
  applyUiTimers();
  fetch('/api/phoneframe/stop',{method:'POST'}).catch(()=>{});
  if(updateUi){
    const btn=document.getElementById('bphone'),msg=document.getElementById('cammsg');
    if(btn){btn.classList.remove('on');btn.textContent='▶ Avvia Telefono';}
    if(msg){delete msg.dataset.err;msg.textContent='telefono fermo';}
  }
}
async function startPhone(){
  const btn=document.getElementById('bphone'),msg=document.getElementById('cammsg');
  if(!navigator.mediaDevices||!navigator.mediaDevices.getUserMedia){
    const httpsUrl='https://'+location.hostname+':8443/';
    msg.dataset.err='1';
    msg.innerHTML='serve HTTPS: <a href="'+httpsUrl+'" style="color:var(--acc)">apri :8443</a>';
    return;
  }
  try{
    phoneStream=await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment',width:{ideal:240},height:{ideal:135}},audio:false});
    const v=document.getElementById('camvid');v.srcObject=phoneStream;await v.play();
    phoneOn=true;
    applyUiTimers();
    if(btn){btn.classList.add('on');btn.textContent='⏹ Ferma Telefono';}
    delete msg.dataset.err; msg.textContent='telefono live (~12 fps)';
    const curMode=(S&&S.settings&&S.settings.camera_mode)||'off';
    if(curMode==='off') setcfg({camera_input:'phone',camera_mode:'overlay'});
    phoneSnap();
    phoneInt=setInterval(phoneSnap,75);
  }catch(e){
    msg.dataset.err='1';
    msg.textContent='camera negata: '+e.message;
  }
}
function togglePhone(){
  if(phoneOn) stopPhone(true);
  else startPhone();
}

const UI_REFRESH_MAP={
  '120':{audio:120,state:2500,lbl:'120 ms'},
  '250':{audio:250,state:3500,lbl:'250 ms'},
  '500':{audio:500,state:5000,lbl:'500 ms'},
  '1000':{audio:1000,state:8000,lbl:'1 s'},
  '2000':{audio:2000,state:15000,lbl:'2 s'},
  '0':{audio:0,state:0,lbl:'pausa'}
};
let uiAudioInt=null,uiStateInt=null;
function getUiRefreshKey(){
  try{
    const v=localStorage.getItem('vj-ui-refresh');
    if(v!==null&&v in UI_REFRESH_MAP)return v;
  }catch(_){}
  return '120';
}
function getUiRefreshCam(){
  try{return localStorage.getItem('vj-ui-refresh-cam')==='1';}catch(_){return false;}
}
function updateGenHint(){
  const gsh=document.getElementById('gensettings-hint'); if(!gsh)return;
  const k=getUiRefreshKey(), auto=getUiRefreshCam();
  const eff=(auto&&phoneOn&&k!=='0'&&Number(k)<1000)?'1000':k;
  const lbl=(UI_REFRESH_MAP[eff]||UI_REFRESH_MAP['120']).lbl;
  gsh.textContent='Wi-Fi · UI '+lbl+(eff!==k?' (cam)':'');
}
function applyUiTimers(){
  if(uiAudioInt){clearInterval(uiAudioInt);uiAudioInt=null;}
  if(uiStateInt){clearInterval(uiStateInt);uiStateInt=null;}
  const k=getUiRefreshKey();
  const auto=getUiRefreshCam();
  const eff=(auto&&phoneOn&&k!=='0'&&Number(k)<1000)?'1000':k;
  const cfg=UI_REFRESH_MAP[eff]||UI_REFRESH_MAP['120'];
  const seg=document.getElementById('uirefseg'); if(seg)seg.querySelectorAll('button').forEach(b=>b.classList.toggle('on',b.dataset.ref===k));
  const cb=document.getElementById('ui_refresh_cam'); if(cb)cb.checked=auto;
  if(cfg.audio>0) uiAudioInt=setInterval(pollAudio,cfg.audio);
  if(cfg.state>0) uiStateInt=setInterval(refreshState,cfg.state);
  updateGenHint();
}
function setUiRefresh(v){
  const k=(String(v) in UI_REFRESH_MAP)?String(v):'120';
  try{localStorage.setItem('vj-ui-refresh',k);}catch(_){}
  applyUiTimers();
  if(k!=='0'){pollAudio();refreshState();}
}
function setUiRefreshCam(on){
  try{localStorage.setItem('vj-ui-refresh-cam',on?'1':'0');}catch(_){}
  applyUiTimers();
}

applyUiTimers();
refreshState();
pollAudio();
</script></body></html>
"""


def make_handler(vj):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype="application/json"):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass

        def _json_body(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b"{}"
                return json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                return {}

        def do_GET(self):
            p = urllib.parse.urlparse(self.path).path
            if p in ("/", "/index.html"):
                self._send(200, HTML, "text/html; charset=utf-8")
            elif p == "/wifi":
                host = (self.headers.get("Host") or "").split(":", 1)[0].strip()
                if host == "10.42.0.1" or _wifi_portal_active():
                    self.send_response(302)
                    self.send_header("Location", "http://10.42.0.1/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self._send(200, _render_wifi_page(), "text/html; charset=utf-8")
            elif p == "/api/state":
                self._send(200, json.dumps(vj.snapshot()))
            elif p == "/api/audio":
                self._send(200, json.dumps(vj.audio_snapshot()))
            elif p == "/cert.crt":
                try:
                    with open(CERT_PATH, "rb") as fh:
                        self._send(200, fh.read(), "application/x-x509-ca-cert")
                except OSError:
                    self._send(404, "no cert", "text/plain")
            elif p == "/api/thumb":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                requested = (qs.get("p") or [None])[0]
                try:
                    idx = int((qs.get("i") or ["-1"])[0])
                except Exception:
                    idx = -1
                with vj.lock:
                    item = next((m for m in vj.media if requested and m.get("path") == requested), None) if requested else (vj.media[idx] if 0 <= idx < len(vj.media) else None)
                if not item:
                    self._send(404, "no media", "text/plain")
                    return
                jpg = get_or_make_thumb(item["path"])
                if not jpg:
                    self._send(404, "no thumb", "text/plain")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("Content-Length", str(len(jpg)))
                self.end_headers()
                try:
                    self.wfile.write(jpg)
                except Exception:
                    pass
            elif p == "/api/preview.jpg":
                jpg = vj.preview_jpg
                if jpg:
                    self._send(200, jpg, "image/jpeg")
                else:
                    self._send(404, "no preview yet", "text/plain")
            else:
                self._send(404, "not found", "text/plain")

        def do_POST(self):
            p = urllib.parse.urlparse(self.path).path
            if p == "/api/cmd":
                r = vj.apply_cmd(self._json_body())
                self._send(200 if r.get("ok") else 400, json.dumps(r))
            elif p == "/api/settings":
                vj.update_settings(self._json_body())
                self._send(200, json.dumps({"ok": True}))
            elif p == "/api/phoneframe":
                self._phoneframe()
            elif p == "/api/phoneframe/stop":
                vj.camera.clear_phone_frame()
                self._send(200, json.dumps({"ok": True}))
            elif p == "/api/upload":
                self._upload()
            else:
                self._send(404, "not found", "text/plain")

        def _phoneframe(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 2000000:
                    self._send(400, json.dumps({"ok": False, "error": "bad size"}))
                    return
                data = self.rfile.read(n)
                if len(data) < 256 or data[:2] != b"\xff\xd8":
                    self._send(400, json.dumps({"ok": False, "error": "not jpeg"}))
                    return
                ok = vj.camera.set_phone_frame(data)
                if not ok:
                    self._send(400, json.dumps({"ok": False, "error": "decode failed"}))
                    return
                self._send(200, json.dumps({"ok": True, "bytes": len(data)}))
            except Exception as exc:
                self._send(500, json.dumps({"ok": False, "error": str(exc)}))

        def _upload(self):
            # Parser multipart in streaming (chunk a chunk, memoria costante):
            # niente modulo "cgi" (rimosso in Python 3.13), niente body/mmap in RAM
            # (con file da centinaia di MB l'OOM killer uccideva il processo).
            try:
                os.makedirs(MEDIA_DIR, exist_ok=True)
                ctype = self.headers.get("Content-Type", "")
                m = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', ctype)
                length = int(self.headers.get("Content-Length", "0") or 0)
                if not m or length <= 0 or length > 2147483648:
                    self._send(400, json.dumps({"ok": False, "error": "bad upload: no boundary or invalid size"}))
                    return
                boundary = (m.group(1) or m.group(2)).strip().encode("utf-8", "ignore")
                delim = b"--" + boundary
                endmark = b"\r\n" + delim
                remaining = length
                buf = bytearray()
                saved = []
                queued_tc = []
                state = "pre"          # pre -> next -> headers -> data -> next ...
                out = None
                out_fn = None
                out_tmp = None
                out_final = None
                written = 0
                finished = False

                def _close_part():
                    nonlocal out, out_fn, out_tmp, out_final, written
                    if out is not None:
                        out.close()
                        # Check heavy/incompatible MP4s BEFORE exposing them in MEDIA_DIR
                        # so TranscodeThread converts them cleanly (640x360, SAR 1:1, <=30fps,
                        # width multiple of 64) without ever stalling playback.
                        if (
                            out_tmp
                            and out_fn
                            and out_fn.lower().endswith(".mp4")
                            and _mp4_needs_transcode(out_tmp)
                        ):
                            try:
                                os.makedirs(IMPORT_DIR, exist_ok=True)
                                dst = os.path.join(IMPORT_DIR, out_fn)
                                os.replace(out_tmp, dst)
                                queued_tc.append(out_fn)
                                log("upload queued for transcode:", out_fn, written, "bytes")
                            except Exception as exc:
                                log("upload queue transcode failed:", out_fn, exc)
                                if out_final and os.path.isfile(out_tmp):
                                    os.replace(out_tmp, out_final)
                        else:
                            if out_tmp and out_final:
                                os.replace(out_tmp, out_final)
                            log("uploaded:", out_fn, written, "bytes")
                        saved.append(out_fn)
                        out = None
                        out_fn = None
                        out_tmp = None
                        out_final = None
                        written = 0

                while remaining > 0 and not finished:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    buf.extend(chunk)
                    # processa il buffer finche' serve altrove
                    while not finished:
                        if state == "pre":
                            idx = buf.find(delim)
                            if idx == -1:
                                keep = len(delim) - 1
                                if len(buf) > keep:
                                    del buf[:len(buf) - keep]
                                break
                            del buf[:idx + len(delim)]
                            state = "next"
                        elif state == "next":
                            if len(buf) < 2:
                                break
                            if bytes(buf[:2]) == b"--":
                                finished = True
                                break
                            if bytes(buf[:2]) == b"\r\n":
                                del buf[:2]
                            state = "headers"
                        elif state == "headers":
                            idx = buf.find(b"\r\n\r\n")
                            if idx == -1:
                                if len(buf) > 65536:
                                    raise ValueError("headers too large")
                                break
                            head_txt = bytes(buf[:idx]).decode("utf-8", "ignore")
                            del buf[:idx + 4]
                            fm = re.search(r'filename="([^"]*)"', head_txt)
                            out = None
                            out_fn = None
                            out_tmp = None
                            out_final = None
                            written = 0
                            if fm:
                                fn = os.path.basename(fm.group(1).replace("\\", "/"))
                                ext = os.path.splitext(fn)[1].lower()
                                if fn and ext in ALL_EXTS:
                                    out_fn = fn
                                    # MP4 leggeri/compatibili -> media/; altri formati o MP4 pesanti -> incoming/
                                    # Scrive prima su .uploading e rinomina atomicamente a fine upload
                                    # cosi' TranscodeThread non legge mai file a meta'.
                                    dest_dir = MEDIA_DIR if ext == ".mp4" else IMPORT_DIR
                                    os.makedirs(dest_dir, exist_ok=True)
                                    out_tmp = os.path.join(dest_dir, "." + fn + ".uploading")
                                    out_final = os.path.join(dest_dir, fn)
                                    out = open(out_tmp, "wb")
                            state = "data"
                        elif state == "data":
                            idx = buf.find(endmark)
                            if idx == -1:
                                keep = len(endmark) - 1
                                if len(buf) > keep:
                                    if out is not None:
                                        out.write(bytes(buf[:len(buf) - keep]))
                                        written += len(buf) - keep
                                    del buf[:len(buf) - keep]
                                break
                            if out is not None and idx > 0:
                                out.write(bytes(buf[:idx]))
                                written += idx
                            del buf[:idx + len(endmark)]
                            _close_part()
                            state = "next"
                        else:
                            finished = True
                _close_part()
                # drena eventuali byte residui (epilogo) per tenere pulita la connessione
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                vj.rescan(force=True)
                self._send(200, json.dumps({"ok": True, "saved": saved, "queued_transcode": queued_tc}))
            except Exception as exc:
                self._send(500, json.dumps({"ok": False, "error": str(exc)}))

    return H


def main():
    os.makedirs(MEDIA_DIR, exist_ok=True)
    vj = VJ()
    port = int(vj.settings.get("web_port", 8080) or 8080)
    handler = make_handler(vj)
    server = ThreadingHTTPServer(("0.0.0.0", port), handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    log("web UI: http://<box-ip>:%d/" % port)
    https_server = None
    if vj.settings.get("https_enabled", True) and os.path.isfile(CERT_PATH) and os.path.isfile(KEY_PATH):
        try:
            import ssl
            hport = int(vj.settings.get("web_port_https", 8443) or 8443)
            https_server = ThreadingHTTPServer(("0.0.0.0", hport), handler)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(CERT_PATH, KEY_PATH)
            https_server.socket = ctx.wrap_socket(https_server.socket, server_side=True)
            th = threading.Thread(target=https_server.serve_forever, daemon=True)
            th.start()
            log("web UI HTTPS (phone camera): https://<box-ip>:%d/" % hport)
        except Exception as exc:
            log("HTTPS disabled (cert error):", exc)
            https_server = None

    def _sig(_signum, _frame):
        vj.running = False
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    try:
        vj.run()
    except Exception:
        traceback.print_exc()
    finally:
        for srv in (server, https_server):
            try:
                if srv is not None:
                    srv.shutdown()
            except Exception:
                pass


if __name__ == "__main__":
    main()
